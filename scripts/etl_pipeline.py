"""Repeatable Marketing ETL, Attribution, Reconciliation, and QA Pipeline.

Processes Google Ads, Meta Ads, and Shopify/CRM Leads exports into a reconciled
daily campaign-level output, a full row-level cleaning log, automated QA checks,
and a Before-vs-After data quality comparison table.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs

import numpy as np
import pandas as pd

# Allow running both as a script (`python scripts/etl_pipeline.py`) and as a module.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from qa_checks import QAResult, run_all_qa_checks  # noqa: E402

LOGGER = logging.getLogger("marketing_etl")
PKT_TZ = timezone(timedelta(hours=5))

GOOGLE_CAMPAIGN_NAME_TO_UTM: Dict[str, str] = {
    "Search | Brand": "search_brand",
    "Search | Non-Brand | Lawn": "search_non_brand_lawn",
    "Search | Competitor": "search_competitor",
    "PMax | All Products": "pmax_all_products",
    "PMax | All Products | Ramadan": "pmax_all_products",
    "Shopping | Bestsellers": "shopping_bestsellers",
    "Shopping | International (USD)": "shopping_international_usd",
    "Display | Remarketing": "display_remarketing",
    "YouTube | Awareness": "youtube_awareness",
}

META_CAMPAIGN_NAME_TO_UTM: Dict[str, str] = {
    "NA_PROSPECT_LAL1_Q1": "na_prospect_lal1_q1",
    "NA_PROSPECT_BROAD_Q1": "na_prospect_broad_q1",
    "NA_PROSPECT_BROAD_Q1_V2": "na_prospect_broad_q1",
    "NA_RETARGET_ATC_30D": "na_retarget_atc_30d",
    "NA_CATALOG_DPA_ALWAYS_ON": "na_catalog_dpa_always_on",
    "NA_VALENTINE_PROMO_LOVE15": "na_valentine_promo_love15",
    "NA_RAMADAN_COLLECTION_PKR": "na_ramadan_collection_pkr",
}

TEST_KEYWORDS_RE = re.compile(
    r"(?:^|[._\-+\s@])(test|dummy|fake|sandbox|internal)(?:$|[._\-+\s@])|nooratelier\.com|example\.com",
    re.IGNORECASE,
)


def setup_logging(verbose: bool = False) -> None:
    """Configure structured logging for pipeline steps."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        force=True,
    )


def normalize_col_name(col: str) -> str:
    """Normalize a column name to trimmed lowercase snake_case."""
    cleaned = col.strip().lower()
    cleaned = cleaned.replace("%", "pct")
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned)
    return cleaned.strip("_")


def parse_currency_float(val: Any) -> float:
    """Parse formatted currency/numeric strings into floats; return NaN for nulls.

    Supports formats such as ``"$1,234.50"``, ``"PKR 5,000"``, ``"1.234,50"``,
    ``"-120.50"``, and ``"(120.50)"``. Never fills missing values with zero.
    """
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return float("nan")
    s = str(val).strip()
    if s == "" or s.lower() in {"nan", "none", "null", "na", "n/a", "-", "--"}:
        return float("nan")

    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1].strip()

    s = re.sub(r"^(?:pkr|usd|eur|gbp|rs\.?|aed)\s*", "", s, flags=re.IGNORECASE)
    s = s.replace("$", "").replace("€", "").replace("£", "").replace("₨", "").strip()
    if s.startswith("-"):
        negative = True
        s = s[1:].strip()
    elif s.startswith("+"):
        s = s[1:].strip()

    s = s.replace(" ", "")
    if not s:
        return float("nan")

    # European vs US decimal separator detection
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # e.g. 1.234,50 -> 1234.50
            s = s.replace(".", "").replace(",", ".")
        else:
            # e.g. 1,234.50 -> 1234.50
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) in {1, 2} and len(parts) == 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")

    try:
        num = float(s)
        return -num if negative else num
    except ValueError:
        return float("nan")


def _try_parse_slash_dt(text: str, dayfirst: bool) -> Optional[datetime]:
    """Attempt parsing slash-separated date/datetime with explicit dayfirst flag."""
    fmts = (
        ["%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"]
        if dayfirst
        else ["%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y"]
    )
    for fmt in fmts:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _infer_slash_dayfirst(values: pd.Series, default: bool = False) -> bool:
    """Infer initial DD/MM vs MM/DD preference for a slash-date series.

    First checks unambiguous entries (part > 12). If all parts are <= 12,
    compares chronological step sizes under MM/DD vs DD/MM to prefer daily
    sequences over multi-month jumps.
    """
    slash_vals = [str(v).strip() for v in values if re.match(r"^\d{1,2}/\d{1,2}/\d{4}", str(v).strip())]
    for raw in slash_vals:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", raw)
        if m:
            p1, p2 = int(m.group(1)), int(m.group(2))
            if p1 > 12:
                return True
            if p2 > 12:
                return False

    if len(slash_vals) >= 2:
        dmy_dates = [d.date() for raw in slash_vals if (d := _try_parse_slash_dt(raw, True)) is not None]
        mdy_dates = [d.date() for raw in slash_vals if (d := _try_parse_slash_dt(raw, False)) is not None]
        if len(dmy_dates) >= 2 and len(mdy_dates) >= 2:
            dmy_span = (max(dmy_dates) - min(dmy_dates)).days
            mdy_span = (max(mdy_dates) - min(mdy_dates)).days
            if mdy_span < dmy_span:
                return False
            if dmy_span < mdy_span:
                return True

    return default


def parse_mixed_dates(
    values: pd.Series,
    group_keys: Optional[pd.Series] = None,
    shopify_utc_mmdd_mode: bool = False,
) -> Tuple[pd.Series, pd.Series]:
    """Parse mixed ISO, timezone-aware, and US/UK slash dates into timezone-naive ``date``.

    Uses unambiguous day/month markers (``part > 12``) plus per-group chronological
    continuity so exports that switch between ``MM/DD/YYYY`` and ``DD/MM/YYYY``
    (e.g., before and after Feb 15) resolve deterministically without collisions.

    Returns:
        Tuple of ``(parsed_dates, parse_notes)`` aligned to ``values.index``.
    """
    parsed = pd.Series(index=values.index, dtype="object")
    notes = pd.Series(index=values.index, dtype="object")
    file_default_dayfirst = _infer_slash_dayfirst(values, default=False)

    if group_keys is None:
        groups = [(None, values.index)]
    else:
        groups = list(values.groupby(group_keys, sort=False).groups.items())

    for _, idx in groups:
        active_dayfirst = _infer_slash_dayfirst(values.loc[idx], default=file_default_dayfirst)

        prev_dt: Optional[date] = None
        for i in idx:
            raw = str(values.loc[i]).strip()
            if not raw or raw.lower() in {"nan", "none", "null", "nat"}:
                parsed.loc[i] = None
                notes.loc[i] = "empty_date"
                continue

            # 1. ISO with timezone offset (e.g. 2025-01-01T01:30:14+05:00 or 2024-12-31 19:42:27 +0000)
            iso_tz_match = re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}.*(?:[+-]\d{2}:?\d{2}|Z)$", raw)
            if iso_tz_match:
                try:
                    ts = pd.to_datetime(raw, utc=True)
                    dt_pkt = ts.tz_convert(PKT_TZ).date()
                    parsed.loc[i] = dt_pkt
                    notes.loc[i] = "iso_tz_to_pkt"
                    prev_dt = dt_pkt
                    continue
                except Exception:
                    pass

            # 2. ISO naive YYYY-MM-DD (optional time)
            if re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?$", raw):
                try:
                    dt_val = pd.to_datetime(raw).date()
                    parsed.loc[i] = dt_val
                    notes.loc[i] = "iso_naive"
                    prev_dt = dt_val
                    continue
                except Exception:
                    pass

            # 3. Slash date DD/MM/YYYY or MM/DD/YYYY (with optional HH:MM)
            slash_m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?$", raw)
            if slash_m:
                p1, p2 = int(slash_m.group(1)), int(slash_m.group(2))
                has_time = slash_m.group(4) is not None

                # Unambiguous checks update active_dayfirst
                used_dayfirst = active_dayfirst
                if p1 > 12 and p2 <= 12:
                    used_dayfirst = True
                    active_dayfirst = True
                elif p2 > 12 and p1 <= 12:
                    used_dayfirst = False
                    active_dayfirst = False
                elif prev_dt is not None:
                    # Both <= 12: pick the format that stays chronologically consistent
                    cand_dmy = _try_parse_slash_dt(raw, dayfirst=True)
                    cand_mdy = _try_parse_slash_dt(raw, dayfirst=False)
                    if cand_dmy and cand_mdy:
                        d_dmy = cand_dmy.date()
                        d_mdy = cand_mdy.date()
                        gap_dmy = (d_dmy - prev_dt).days
                        gap_mdy = (d_mdy - prev_dt).days
                        if 0 <= gap_dmy <= 5 and not (0 <= gap_mdy <= 5):
                            used_dayfirst = True
                        elif 0 <= gap_mdy <= 5 and not (0 <= gap_dmy <= 5):
                            used_dayfirst = False

                dt_obj = _try_parse_slash_dt(raw, dayfirst=used_dayfirst)
                if dt_obj is None:
                    # Fallback to opposite order before giving up
                    dt_obj = _try_parse_slash_dt(raw, dayfirst=not used_dayfirst)
                    used_dayfirst = not used_dayfirst

                if dt_obj is not None:
                    if shopify_utc_mmdd_mode and has_time and not used_dayfirst:
                        # Early CRM lead slash timestamps (MM/DD/YYYY HH:MM) are UTC; shift to PKT (+05:00)
                        dt_pkt = (dt_obj.replace(tzinfo=timezone.utc).astimezone(PKT_TZ)).date()
                        notes.loc[i] = "slash_mmdd_utc_to_pkt"
                    else:
                        dt_pkt = dt_obj.date()
                        notes.loc[i] = "slash_dmy" if used_dayfirst else "slash_mdy"
                    parsed.loc[i] = dt_pkt
                    prev_dt = dt_pkt
                    continue

            # 4. Generic fallback
            try:
                ts = pd.to_datetime(raw, errors="raise")
                dt_val = ts.date()
                parsed.loc[i] = dt_val
                notes.loc[i] = "generic_parse"
                prev_dt = dt_val
            except Exception:
                parsed.loc[i] = None
                notes.loc[i] = "unparseable_date"

    return parsed, notes


def inspect_raw_file(path: Path, name: str, date_col: str) -> pd.DataFrame:
    """Load raw CSV as strings and inferred types, then log inspection summary."""
    df_raw = pd.read_csv(path, dtype=str, keep_default_na=False)
    df_typed = pd.read_csv(path)
    LOGGER.info("=== INSPECT RAW SOURCE: %s ===", name)
    LOGGER.info("Shape: %s", df_typed.shape)
    LOGGER.info("Columns & dtypes: %s", {c: str(df_typed[c].dtype) for c in df_typed.columns})
    LOGGER.info("Null counts: %s", {c: int(df_typed[c].isna().sum()) for c in df_typed.columns})
    if date_col in df_raw.columns and not df_raw.empty:
        LOGGER.info(
            "Raw %s sample range: first=%s, last=%s",
            date_col,
            df_raw[date_col].iloc[0],
            df_raw[date_col].iloc[-1],
        )
    LOGGER.debug("First 5 rows of %s:\n%s", name, df_typed.head(5).to_string())
    return df_raw


def extract_utm_campaign_from_suffix(suffix: str) -> str:
    """Extract normalized utm_campaign value from a Google/Meta URL query tag string."""
    s = str(suffix).strip()
    if not s:
        return ""
    parsed = parse_qs(s.lstrip("?"))
    vals = parsed.get("utm_campaign", [])
    if not vals:
        return ""
    val = vals[0].strip().lower()
    if val.startswith("{") and val.endswith("}"):
        return ""
    return val


def clean_google_ads(
    df_raw: pd.DataFrame,
    log_entries: List[Dict[str, Any]],
) -> Tuple[pd.DataFrame, Dict[str, Any], int]:
    """Clean and normalize Google Ads daily campaign export."""
    df = df_raw.copy()
    df.columns = [normalize_col_name(c) for c in df.columns]
    raw_count = len(df)
    removal_reasons: Dict[str, int] = {}

    def add_removal(reason: str, n: int = 1) -> None:
        removal_reasons[reason] = removal_reasons.get(reason, 0) + n

    # Parse currency/float columns
    df["currency"] = df["currency_code"].str.strip().str.upper()
    df["campaign_id"] = df["campaign_id"].astype(str).str.strip()
    df["campaign_name"] = df["campaign"].astype(str).str.strip()
    df["platform"] = "google_ads"
    df["spend"] = df["cost"].map(parse_currency_float)
    df["impressions"] = df["impr"].map(parse_currency_float)
    df["clicks"] = df["clicks"].map(parse_currency_float)
    df["platform_conversions"] = df["conversions"].map(parse_currency_float)
    df["platform_conv_value"] = df["conv_value"].map(parse_currency_float)

    # Parse dates chronologically within each campaign block
    parsed_dates, date_notes = parse_mixed_dates(df["day"], group_keys=df["campaign"])
    df["date"] = parsed_dates
    for idx, note in date_notes.items():
        if note in {"slash_dmy", "slash_mdy"}:
            log_entries.append(
                {
                    "source_file": "google_ads_export.csv",
                    "record_key": f"{df.loc[idx, 'campaign_id']}|{df.loc[idx, 'day']}",
                    "action": "normalized",
                    "reason": f"date_format_normalized_{note}",
                    "column": "day",
                    "old_value": df.loc[idx, "day"],
                    "new_value": str(df.loc[idx, "date"]),
                    "impact_amount": 0.0,
                    "currency": df.loc[idx, "currency"],
                }
            )

    # Raw spend by currency before any cleaning
    raw_spend_by_curr = df.groupby("currency")["spend"].sum(min_count=1).fillna(0.0).to_dict()

    # Track exclusions: unparseable dates, null spend, negative spend
    keep_mask = pd.Series(True, index=df.index)
    null_spend_count = 0
    neg_spend_count = 0
    excluded_spend_by_curr: Dict[str, Dict[str, float]] = {"null": {}, "negative": {}, "unparseable_date": {}}

    for idx, row in df.iterrows():
        key = f"{row['date'] or row['day']}|{row['campaign_id']}|{row['campaign_name']}"
        curr = row["currency"]
        if pd.isna(row["date"]) or row["date"] is None:
            keep_mask.loc[idx] = False
            add_removal("unparseable_date")
            if pd.notna(row["spend"]):
                excluded_spend_by_curr["unparseable_date"][curr] = (
                    excluded_spend_by_curr["unparseable_date"].get(curr, 0.0) + float(row["spend"])
                )
            log_entries.append(
                {
                    "source_file": "google_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "unparseable_date",
                    "column": "day",
                    "old_value": row["day"],
                    "new_value": "",
                    "impact_amount": float(row["spend"]) if pd.notna(row["spend"]) else 0.0,
                    "currency": curr,
                }
            )
            continue
        if pd.isna(row["spend"]):
            keep_mask.loc[idx] = False
            null_spend_count += 1
            add_removal("null_spend")
            log_entries.append(
                {
                    "source_file": "google_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "null_spend_excluded",
                    "column": "cost",
                    "old_value": row["cost"],
                    "new_value": "",
                    "impact_amount": 0.0,
                    "currency": curr,
                }
            )
            continue
        if float(row["spend"]) < 0:
            keep_mask.loc[idx] = False
            neg_spend_count += 1
            add_removal("negative_spend_error")
            excluded_spend_by_curr["negative"][curr] = (
                excluded_spend_by_curr["negative"].get(curr, 0.0) + float(row["spend"])
            )
            log_entries.append(
                {
                    "source_file": "google_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "negative_spend_error",
                    "column": "cost",
                    "old_value": row["cost"],
                    "new_value": "",
                    "impact_amount": float(row["spend"]),
                    "currency": curr,
                }
            )

    df = df[keep_mask].copy()

    # Map utm_campaign slug from URL suffix or campaign name
    df["campaign_key"] = df["final_url_suffix"].map(extract_utm_campaign_from_suffix)
    missing_utm_mask = df["campaign_key"] == ""
    df.loc[missing_utm_mask, "campaign_key"] = (
        df.loc[missing_utm_mask, "campaign_name"]
        .map(GOOGLE_CAMPAIGN_NAME_TO_UTM)
        .fillna(df.loc[missing_utm_mask, "campaign_name"].str.lower().str.replace(r"[^a-z0-9]+", "_", regex=True).str.strip("_"))
    )

    # Check (date, platform, campaign_id) duplicates vs campaign_id collisions
    dup_mask = df.duplicated(subset=["date", "platform", "campaign_id"], keep=False)
    collision_rows = 0
    df["campaign_id_resolved"] = df["campaign_id"]

    if dup_mask.any():
        # Separate true duplicates (same campaign_name) from distinct-campaign ID collisions
        true_dup_indices: List[Any] = []
        for (d_val, plat, cid), grp in df[dup_mask].groupby(["date", "platform", "campaign_id"]):
            unique_names = grp["campaign_name"].unique()
            if len(unique_names) == 1:
                # True duplicate -> keep latest-loaded row
                for drop_i in grp.index[:-1]:
                    true_dup_indices.append(drop_i)
            else:
                # Distinct campaigns collided onto the same campaign_id (e.g., 17845120302)
                collision_rows += len(grp)
                for idx, row in grp.iterrows():
                    if row["campaign_key"] != GOOGLE_CAMPAIGN_NAME_TO_UTM.get(unique_names[0], ""):
                        resolved = f"{cid}#{row['campaign_key']}"
                        df.loc[idx, "campaign_id_resolved"] = resolved
                        log_entries.append(
                            {
                                "source_file": "google_ads_export.csv",
                                "record_key": f"{d_val}|{cid}|{row['campaign_name']}",
                                "action": "flagged_disambiguated",
                                "reason": "campaign_id_collision_distinct_campaigns",
                                "column": "campaign_id",
                                "old_value": cid,
                                "new_value": resolved,
                                "impact_amount": 0.0,
                                "currency": row["currency"],
                            }
                        )
        # Also deduplicate any true duplicates within (date, platform, campaign_id_resolved)
        exact_key_dups = df.duplicated(subset=["date", "platform", "campaign_id_resolved"], keep="last")
        dup_drop_mask = df.index.isin(true_dup_indices) | exact_key_dups
        for idx, row in df[dup_drop_mask].iterrows():
            add_removal("duplicate_ad_row")
            log_entries.append(
                {
                    "source_file": "google_ads_export.csv",
                    "record_key": f"{row['date']}|{row['campaign_id']}|{row['campaign_name']}",
                    "action": "removed",
                    "reason": "duplicate_ad_row_kept_latest",
                    "column": "campaign_id",
                    "old_value": str(row["spend"]),
                    "new_value": "",
                    "impact_amount": float(row["spend"]),
                    "currency": row["currency"],
                }
            )
        dup_spend_by_curr = df[dup_drop_mask].groupby("currency")["spend"].sum().to_dict()
        df = df[~dup_drop_mask].copy()
    else:
        dup_spend_by_curr = {}

    if collision_rows > 0:
        LOGGER.warning(
            "Google Ads: detected %d rows across colliding campaign_id (e.g. 17845120302 shared by two distinct campaigns). Disambiguated via campaign_key so real spend is not lost.",
            collision_rows,
        )

    clean_cols = [
        "date",
        "platform",
        "campaign_id",
        "campaign_id_resolved",
        "campaign_name",
        "campaign_key",
        "currency",
        "impressions",
        "clicks",
        "spend",
        "platform_conversions",
        "platform_conv_value",
    ]
    df_clean = df[clean_cols].reset_index(drop=True)

    stats = {
        "file": "google_ads_export.csv",
        "raw_rows": raw_count,
        "clean_rows": len(df_clean),
        "removed_rows": raw_count - len(df_clean),
        "removal_reasons": removal_reasons,
        "raw_spend_by_curr": raw_spend_by_curr,
        "dup_spend_by_curr": dup_spend_by_curr,
        "excluded_spend_by_curr": excluded_spend_by_curr,
        "null_spend_count": null_spend_count,
        "neg_spend_count": neg_spend_count,
    }
    LOGGER.info(
        "Cleaned Google Ads: raw=%d -> clean=%d (removed=%d, id_collisions=%d)",
        raw_count,
        len(df_clean),
        stats["removed_rows"],
        collision_rows,
    )
    return df_clean, stats, collision_rows


def clean_meta_ads(
    df_raw: pd.DataFrame,
    log_entries: List[Dict[str, Any]],
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """Clean Meta Ads daily ad-set export, deduplicate, and aggregate to campaign grain."""
    df = df_raw.copy()
    df.columns = [normalize_col_name(c) for c in df.columns]
    raw_count = len(df)
    removal_reasons: Dict[str, int] = {}

    def add_removal(reason: str, n: int = 1) -> None:
        removal_reasons[reason] = removal_reasons.get(reason, 0) + n

    df["currency"] = df["account_currency"].str.strip().str.upper()
    df["campaign_id_raw"] = df["campaign_id"].astype(str).str.strip()
    df["ad_set_id_raw"] = df["ad_set_id"].astype(str).str.strip()
    df["campaign_name"] = df["campaign_name"].astype(str).str.strip()
    df["ad_set_name"] = df["ad_set_name"].astype(str).str.strip()
    df["platform"] = "meta_ads"
    df["spend"] = df["amount_spent"].map(parse_currency_float)
    df["impressions"] = df["impressions"].map(parse_currency_float)
    df["clicks"] = df["link_clicks"].map(parse_currency_float)
    df["platform_conversions"] = df["purchases"].map(parse_currency_float)
    df["platform_conv_value"] = df["purchases_conversion_value"].map(parse_currency_float)

    # Recover Excel scientific-notation IDs (e.g., 1.20211E+17) using non-corrupted rows
    valid_camp_map = (
        df[~df["campaign_id_raw"].str.contains("E", case=False, na=False)]
        .groupby("campaign_name")["campaign_id_raw"]
        .first()
        .to_dict()
    )
    valid_adset_map = (
        df[~df["ad_set_id_raw"].str.contains("E", case=False, na=False)]
        .groupby(["campaign_name", "ad_set_name"])["ad_set_id_raw"]
        .first()
        .to_dict()
    )

    df["campaign_id"] = df["campaign_id_raw"]
    df["ad_set_id"] = df["ad_set_id_raw"]
    for idx, row in df.iterrows():
        if "e" in row["campaign_id_raw"].lower():
            recovered = valid_camp_map.get(row["campaign_name"], row["campaign_id_raw"])
            df.loc[idx, "campaign_id"] = recovered
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": f"{row['reporting_starts']}|{row['campaign_name']}|{row['ad_set_name']}",
                    "action": "normalized",
                    "reason": "recovered_scientific_notation_campaign_id",
                    "column": "campaign_id",
                    "old_value": row["campaign_id_raw"],
                    "new_value": recovered,
                    "impact_amount": 0.0,
                    "currency": row["currency"],
                }
            )
        if "e" in row["ad_set_id_raw"].lower():
            recovered_as = valid_adset_map.get((row["campaign_name"], row["ad_set_name"]), row["ad_set_id_raw"])
            df.loc[idx, "ad_set_id"] = recovered_as
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": f"{row['reporting_starts']}|{row['campaign_name']}|{row['ad_set_name']}",
                    "action": "normalized",
                    "reason": "recovered_scientific_notation_ad_set_id",
                    "column": "ad_set_id",
                    "old_value": row["ad_set_id_raw"],
                    "new_value": recovered_as,
                    "impact_amount": 0.0,
                    "currency": row["currency"],
                }
            )

    # Parse mixed dates (YYYY-MM-DD and DD/MM/YYYY)
    parsed_dates, date_notes = parse_mixed_dates(df["reporting_starts"])
    df["date"] = parsed_dates
    for idx, note in date_notes.items():
        if note in {"slash_dmy", "slash_mdy"}:
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": f"{df.loc[idx, 'campaign_id']}|{df.loc[idx, 'ad_set_id']}|{df.loc[idx, 'reporting_starts']}",
                    "action": "normalized",
                    "reason": f"date_format_normalized_{note}",
                    "column": "reporting_starts",
                    "old_value": df.loc[idx, "reporting_starts"],
                    "new_value": str(df.loc[idx, "date"]),
                    "impact_amount": 0.0,
                    "currency": df.loc[idx, "currency"],
                }
            )

    raw_spend_by_curr = df.groupby("currency")["spend"].sum(min_count=1).fillna(0.0).to_dict()

    # Validate dates, null spend, negative spend
    keep_mask = pd.Series(True, index=df.index)
    null_spend_count = 0
    neg_spend_count = 0
    excluded_spend_by_curr: Dict[str, Dict[str, float]] = {"null": {}, "negative": {}, "unparseable_date": {}}

    for idx, row in df.iterrows():
        key = f"{row['date'] or row['reporting_starts']}|{row['campaign_id']}|{row['ad_set_id']}"
        curr = row["currency"]
        if pd.isna(row["date"]) or row["date"] is None:
            keep_mask.loc[idx] = False
            add_removal("unparseable_date")
            if pd.notna(row["spend"]):
                excluded_spend_by_curr["unparseable_date"][curr] = (
                    excluded_spend_by_curr["unparseable_date"].get(curr, 0.0) + float(row["spend"])
                )
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "unparseable_date",
                    "column": "reporting_starts",
                    "old_value": row["reporting_starts"],
                    "new_value": "",
                    "impact_amount": float(row["spend"]) if pd.notna(row["spend"]) else 0.0,
                    "currency": curr,
                }
            )
            continue
        if pd.isna(row["spend"]):
            keep_mask.loc[idx] = False
            null_spend_count += 1
            add_removal("null_spend")
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "null_spend_excluded",
                    "column": "amount_spent",
                    "old_value": row["amount_spent"],
                    "new_value": "",
                    "impact_amount": 0.0,
                    "currency": curr,
                }
            )
            continue
        if float(row["spend"]) < 0:
            keep_mask.loc[idx] = False
            neg_spend_count += 1
            add_removal("negative_spend_error")
            excluded_spend_by_curr["negative"][curr] = (
                excluded_spend_by_curr["negative"].get(curr, 0.0) + float(row["spend"])
            )
            log_entries.append(
                {
                    "source_file": "meta_ads_export.csv",
                    "record_key": key,
                    "action": "removed",
                    "reason": "negative_spend_error",
                    "column": "amount_spent",
                    "old_value": row["amount_spent"],
                    "new_value": "",
                    "impact_amount": float(row["spend"]),
                    "currency": curr,
                }
            )

    df = df[keep_mask].copy()

    # Deduplicate at native ad-set grain (date, platform, campaign_id, ad_set_id), keeping latest-loaded row
    exact_dup_flags = df.duplicated(keep="last")
    key_dup_flags = df.duplicated(subset=["date", "platform", "campaign_id", "ad_set_id"], keep="last")

    dup_spend_by_curr = df[key_dup_flags].groupby("currency")["spend"].sum().to_dict()
    for idx, row in df[key_dup_flags].iterrows():
        reason = "exact_duplicate_ad_row" if exact_dup_flags.loc[idx] else "superseded_ad_row_kept_latest"
        add_removal(reason)
        log_entries.append(
            {
                "source_file": "meta_ads_export.csv",
                "record_key": f"{row['date']}|{row['campaign_id']}|{row['ad_set_id']}",
                "action": "removed",
                "reason": reason,
                "column": "ad_set_id",
                "old_value": f"spend={row['spend']},purchases={row['platform_conversions']}",
                "new_value": "",
                "impact_amount": float(row["spend"]),
                "currency": row["currency"],
            }
        )

    df_adset_clean = df[~key_dup_flags].copy().reset_index(drop=True)

    # Map campaign_key for attribution join
    df_adset_clean["campaign_key"] = (
        df_adset_clean["campaign_name"]
        .map(META_CAMPAIGN_NAME_TO_UTM)
        .fillna(df_adset_clean["campaign_name"].str.strip().str.lower())
    )
    df_adset_clean["campaign_id_resolved"] = df_adset_clean["campaign_id"]

    # Aggregate ad-set grain up to campaign-day grain so campaign-level join matches Google Ads grain
    df_campaign_clean = (
        df_adset_clean.groupby(
            ["date", "platform", "campaign_id", "campaign_id_resolved", "campaign_name", "campaign_key", "currency"],
            as_index=False,
        )[["impressions", "clicks", "spend", "platform_conversions", "platform_conv_value"]]
        .sum()
    )

    stats = {
        "file": "meta_ads_export.csv",
        "raw_rows": raw_count,
        "clean_rows": len(df_adset_clean),
        "removed_rows": raw_count - len(df_adset_clean),
        "removal_reasons": removal_reasons,
        "raw_spend_by_curr": raw_spend_by_curr,
        "dup_spend_by_curr": dup_spend_by_curr,
        "excluded_spend_by_curr": excluded_spend_by_curr,
        "null_spend_count": null_spend_count,
        "neg_spend_count": neg_spend_count,
    }
    LOGGER.info(
        "Cleaned Meta Ads: raw=%d -> clean_adset=%d -> clean_campaign=%d (removed=%d)",
        raw_count,
        len(df_adset_clean),
        len(df_campaign_clean),
        stats["removed_rows"],
    )
    return df_adset_clean, df_campaign_clean, stats


def attribute_record(utm_source: str, utm_medium: str, utm_campaign: str, gclid: str, fbclid: str) -> Tuple[str, str, str]:
    """Assign standardized (platform, channel_group, campaign_key) using explicit attribution rules."""
    src = utm_source.strip().lower()
    med = utm_medium.strip().lower()
    camp = utm_campaign.strip().lower()
    has_gclid = bool(gclid.strip())
    has_fbclid = bool(fbclid.strip())

    # Normalize campaign aliases (e.g. Meta numeric campaign ID -> campaign slug)
    if camp == "120211450000010003":
        camp = "na_retarget_atc_30d"

    if (src in {"google", "adwords"} and med in {"cpc", "paid_search"}) or (src == "" and has_gclid):
        return "google_ads", "paid_search_shopping", (camp if camp else "unattributed_campaign")

    if (src in {"facebook", "fb", "instagram", "ig", "meta"} and med in {"paid_social", "paid-social", "paid social", "cpc"}) or (
        src == "" and has_fbclid
    ):
        return "meta_ads", "paid_social", (camp if camp else "unattributed_campaign")

    if src == "google" and med == "organic":
        return "non_ad_organic", "organic_search", "organic_search"

    if src == "instagram" and med == "social":
        return "non_ad_organic", "organic_social", (camp if camp else "organic_social")

    if src == "klaviyo" or med == "email":
        return "non_ad_email", "email", (camp if camp else "email")

    if src == "whatsapp":
        return "non_ad_whatsapp", "whatsapp", (camp if camp else "wa_catalog")

    if med == "referral" or src in {"fashionblog.pk", "influencer_zoya"}:
        return "non_ad_referral", "referral", (src if src else "referral")

    return "unattributed", "direct_or_unknown", "unattributed"


def clean_shopify_crm(
    df_raw: pd.DataFrame,
    valid_ad_campaigns: set[Tuple[str, str]],
    log_entries: List[Dict[str, Any]],
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """Clean Shopify orders and CRM leads, separate exact vs conflicting duplicates, net refunds."""
    df = df_raw.copy()
    df.columns = [normalize_col_name(c) for c in df.columns]
    raw_count = len(df)
    removal_reasons: Dict[str, int] = {}

    def add_removal(reason: str, n: int = 1) -> None:
        removal_reasons[reason] = removal_reasons.get(reason, 0) + n

    # Normalize string fields & log email/city casing fixes
    df["record_id"] = df["record_id"].astype(str).str.strip()
    df["record_type"] = df["record_type"].astype(str).str.strip().str.lower()
    df["currency"] = df["currency"].astype(str).str.strip().str.upper().replace({"": np.nan})
    df["financial_status"] = df["financial_status"].astype(str).str.strip().str.lower()
    df["lead_status"] = df["lead_status"].astype(str).str.strip().str.lower()

    raw_email = df["customer_email"].astype(str)
    clean_email = raw_email.str.strip().str.lower()
    email_changed = (raw_email != clean_email) & (raw_email != "")
    for idx in df[email_changed].index:
        log_entries.append(
            {
                "source_file": "shopify_or_crm_leads.csv",
                "record_key": df.loc[idx, "record_id"],
                "action": "normalized",
                "reason": "email_trimmed_lowercased",
                "column": "customer_email",
                "old_value": raw_email.loc[idx],
                "new_value": clean_email.loc[idx],
                "impact_amount": 0.0,
                "currency": "" if pd.isna(df.loc[idx, "currency"]) else str(df.loc[idx, "currency"]),
            }
        )
    df["customer_email"] = clean_email

    raw_city = df["city"].astype(str)
    clean_city = raw_city.str.strip().str.title()
    city_changed = (raw_city != clean_city) & (raw_city != "")
    for idx in df[city_changed].index:
        log_entries.append(
            {
                "source_file": "shopify_or_crm_leads.csv",
                "record_key": df.loc[idx, "record_id"],
                "action": "normalized",
                "reason": "city_standardized_titlecase",
                "column": "city",
                "old_value": raw_city.loc[idx],
                "new_value": clean_city.loc[idx],
                "impact_amount": 0.0,
                "currency": "" if pd.isna(df.loc[idx, "currency"]) else str(df.loc[idx, "currency"]),
            }
        )
    df["city"] = clean_city

    for col in ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "fbclid", "gclid"]:
        df[col] = df[col].astype(str).str.strip()

    # Parse numeric revenue and refund fields
    df["total_price_num"] = df["total_price"].map(parse_currency_float)
    df["refund_amount_num"] = df["refund_amount"].map(parse_currency_float)

    # Parse mixed timestamps into PKT (UTC+5) naive date
    parsed_dates, date_notes = parse_mixed_dates(df["created_at"], shopify_utc_mmdd_mode=True)
    df["date"] = parsed_dates
    for idx, note in date_notes.items():
        if note in {"iso_tz_to_pkt", "slash_mmdd_utc_to_pkt"} and str(df.loc[idx, "created_at"]).strip()[:10] != str(df.loc[idx, "date"]):
            log_entries.append(
                {
                    "source_file": "shopify_or_crm_leads.csv",
                    "record_key": df.loc[idx, "record_id"],
                    "action": "normalized",
                    "reason": f"timezone_boundary_shifted_{note}",
                    "column": "created_at",
                    "old_value": df.loc[idx, "created_at"],
                    "new_value": str(df.loc[idx, "date"]),
                    "impact_amount": 0.0,
                    "currency": "" if pd.isna(df.loc[idx, "currency"]) else str(df.loc[idx, "currency"]),
                }
            )

    # Raw gross order revenue before cleaning (for bridge)
    raw_orders_mask = df["record_type"] == "order"
    raw_order_rev_by_curr = (
        df[raw_orders_mask].groupby("currency")["total_price_num"].sum(min_count=1).fillna(0.0).to_dict()
    )
    raw_order_count = int(raw_orders_mask.sum())
    raw_lead_count = int((df["record_type"] == "lead").sum())

    # 1. Deduplicate on record_id: separate exact duplicates vs conflicting duplicates
    keep_mask = pd.Series(True, index=df.index)
    dup_id_mask = df.duplicated(subset=["record_id"], keep=False)
    conflicting_dup_ids = 0
    exact_dup_rev_by_curr: Dict[str, float] = {}
    conflicting_dup_rev_by_curr: Dict[str, float] = {}

    if dup_id_mask.any():
        compare_cols = [c for c in df.columns if c not in {"total_price_num", "refund_amount_num", "date"}]
        for rid, grp in df[dup_id_mask].groupby("record_id"):
            if len(grp[compare_cols].drop_duplicates()) == 1:
                # Exact duplicate: keep first, drop rest
                for drop_i in grp.index[1:]:
                    keep_mask.loc[drop_i] = False
                    add_removal("exact_duplicate_record_id")
                    curr = "" if pd.isna(df.loc[drop_i, "currency"]) else str(df.loc[drop_i, "currency"])
                    amt = float(df.loc[drop_i, "total_price_num"]) if pd.notna(df.loc[drop_i, "total_price_num"]) else 0.0
                    if curr:
                        exact_dup_rev_by_curr[curr] = exact_dup_rev_by_curr.get(curr, 0.0) + amt
                    log_entries.append(
                        {
                            "source_file": "shopify_or_crm_leads.csv",
                            "record_key": rid,
                            "action": "removed",
                            "reason": "exact_duplicate_record_id",
                            "column": "record_id",
                            "old_value": rid,
                            "new_value": "",
                            "impact_amount": amt,
                            "currency": curr,
                        }
                    )
            else:
                # Conflicting duplicate: same ID with different values -> flag & quarantine all conflicting rows
                conflicting_dup_ids += 1
                for drop_i in grp.index:
                    keep_mask.loc[drop_i] = False
                    add_removal("conflicting_duplicate_record_id")
                    curr = "" if pd.isna(df.loc[drop_i, "currency"]) else str(df.loc[drop_i, "currency"])
                    amt = float(df.loc[drop_i, "total_price_num"]) if pd.notna(df.loc[drop_i, "total_price_num"]) else 0.0
                    if curr:
                        conflicting_dup_rev_by_curr[curr] = conflicting_dup_rev_by_curr.get(curr, 0.0) + amt
                    log_entries.append(
                        {
                            "source_file": "shopify_or_crm_leads.csv",
                            "record_key": rid,
                            "action": "quarantined",
                            "reason": "conflicting_duplicate_record_id",
                            "column": "record_id",
                            "old_value": f"price={df.loc[drop_i, 'total_price']},status={df.loc[drop_i, 'financial_status']}",
                            "new_value": "",
                            "impact_amount": amt,
                            "currency": curr,
                        }
                    )

    # 2. Check dates, test/internal records, zero-amount orders, null/negative values
    test_excluded_count = 0
    test_rev_by_curr: Dict[str, float] = {}
    null_rev_order_count = 0
    lead_no_rev_count = 0
    neg_rev_order_count = 0
    neg_rev_by_curr: Dict[str, float] = {}
    unparseable_rev_by_curr: Dict[str, float] = {}

    for idx, row in df[keep_mask].iterrows():
        rid = row["record_id"]
        curr = "" if pd.isna(row["currency"]) else str(row["currency"])
        tp = row["total_price_num"]

        if pd.isna(row["date"]) or row["date"] is None:
            keep_mask.loc[idx] = False
            add_removal("unparseable_date")
            if curr and pd.notna(tp):
                unparseable_rev_by_curr[curr] = unparseable_rev_by_curr.get(curr, 0.0) + float(tp)
            log_entries.append(
                {
                    "source_file": "shopify_or_crm_leads.csv",
                    "record_key": rid,
                    "action": "removed",
                    "reason": "unparseable_date",
                    "column": "created_at",
                    "old_value": row["created_at"],
                    "new_value": "",
                    "impact_amount": float(tp) if pd.notna(tp) else 0.0,
                    "currency": curr,
                }
            )
            continue

        # Test / internal / zero-amount check
        is_test_email = bool(TEST_KEYWORDS_RE.search(row["customer_email"])) if row["customer_email"] else False
        is_zero_order = row["record_type"] == "order" and pd.notna(tp) and float(tp) == 0.0
        if is_test_email or is_zero_order:
            keep_mask.loc[idx] = False
            test_excluded_count += 1
            reason = "test_or_internal_record" if is_test_email else "zero_amount_order"
            add_removal(reason)
            amt = float(tp) if pd.notna(tp) else 0.0
            if curr:
                test_rev_by_curr[curr] = test_rev_by_curr.get(curr, 0.0) + amt
            log_entries.append(
                {
                    "source_file": "shopify_or_crm_leads.csv",
                    "record_key": rid,
                    "action": "removed",
                    "reason": reason,
                    "column": "customer_email" if is_test_email else "total_price",
                    "old_value": row["customer_email"] if is_test_email else row["total_price"],
                    "new_value": "",
                    "impact_amount": amt,
                    "currency": curr,
                }
            )
            continue

        if row["record_type"] == "order":
            if pd.isna(tp):
                keep_mask.loc[idx] = False
                null_rev_order_count += 1
                add_removal("null_order_revenue")
                log_entries.append(
                    {
                        "source_file": "shopify_or_crm_leads.csv",
                        "record_key": rid,
                        "action": "removed",
                        "reason": "null_revenue_excluded",
                        "column": "total_price",
                        "old_value": row["total_price"],
                        "new_value": "",
                        "impact_amount": 0.0,
                        "currency": curr,
                    }
                )
                continue
            if float(tp) < 0:
                keep_mask.loc[idx] = False
                neg_rev_order_count += 1
                add_removal("negative_order_revenue_error")
                if curr:
                    neg_rev_by_curr[curr] = neg_rev_by_curr.get(curr, 0.0) + float(tp)
                log_entries.append(
                    {
                        "source_file": "shopify_or_crm_leads.csv",
                        "record_key": rid,
                        "action": "removed",
                        "reason": "negative_revenue_error",
                        "column": "total_price",
                        "old_value": row["total_price"],
                        "new_value": "",
                        "impact_amount": float(tp),
                        "currency": curr,
                    }
                )
                continue

    df_valid = df[keep_mask].copy()

    # Attribution mapping on valid orders & leads
    attr_tuples = [
        attribute_record(r["utm_source"], r["utm_medium"], r["utm_campaign"], r["gclid"], r["fbclid"])
        for _, r in df_valid.iterrows()
    ]
    df_valid["platform"] = [t[0] for t in attr_tuples]
    df_valid["channel_group"] = [t[1] for t in attr_tuples]
    df_valid["campaign_key"] = [t[2] for t in attr_tuples]
    df_valid["campaign_matched_to_ad"] = [
        (t[0], t[2]) in valid_ad_campaigns for t in attr_tuples
    ]

    # Split into clean orders and clean leads
    orders_clean = df_valid[df_valid["record_type"] == "order"].copy()
    leads_clean = df_valid[df_valid["record_type"] == "lead"].copy()

    # Log CRM leads excluded from revenue aggregation (tracked separately as leads)
    lead_no_rev_count = len(leads_clean)
    for _, row in leads_clean.iterrows():
        log_entries.append(
            {
                "source_file": "shopify_or_crm_leads.csv",
                "record_key": row["record_id"],
                "action": "excluded_from_revenue",
                "reason": "crm_lead_no_revenue_tracked_separately",
                "column": "total_price",
                "old_value": "",
                "new_value": "",
                "impact_amount": 0.0,
                "currency": "",
            }
        )

    # Refund netting on clean orders (never fill total_price with 0; refund_amount defaults to 0 only when not refunded)
    orders_clean["total_price"] = orders_clean["total_price_num"].astype(float)
    orders_clean["refund_amount"] = orders_clean["refund_amount_num"].fillna(0.0).astype(float)
    orders_clean["is_fully_refunded"] = (orders_clean["financial_status"] == "refunded") | (
        orders_clean["refund_amount"] >= orders_clean["total_price"]
    )
    # If financial_status=='refunded' and refund_amount was missing, use total_price as refund_amount
    full_ref_missing_amt = (orders_clean["financial_status"] == "refunded") & (orders_clean["refund_amount_num"].isna())
    orders_clean.loc[full_ref_missing_amt, "refund_amount"] = orders_clean.loc[full_ref_missing_amt, "total_price"]
    orders_clean["net_revenue"] = (orders_clean["total_price"] - orders_clean["refund_amount"]).clip(lower=0.0)
    orders_clean["clean_conversion_flag"] = (~orders_clean["is_fully_refunded"]).astype(int)

    for _, row in orders_clean[orders_clean["refund_amount"] > 0].iterrows():
        log_entries.append(
            {
                "source_file": "shopify_or_crm_leads.csv",
                "record_key": row["record_id"],
                "action": "refund_netted",
                "reason": f"refund_netted_{row['financial_status']}",
                "column": "refund_amount",
                "old_value": f"gross={row['total_price']:.2f}",
                "new_value": f"net={row['net_revenue']:.2f}",
                "impact_amount": float(row["refund_amount"]),
                "currency": row["currency"],
            }
        )

    refund_by_curr = orders_clean.groupby("currency")["refund_amount"].sum().to_dict()

    stats = {
        "file": "shopify_or_crm_leads.csv",
        "raw_rows": raw_count,
        "clean_rows": len(orders_clean) + len(leads_clean),
        "removed_rows": raw_count - (len(orders_clean) + len(leads_clean)),
        "removal_reasons": removal_reasons,
        "raw_order_count": raw_order_count,
        "raw_lead_count": raw_lead_count,
        "raw_order_rev_by_curr": raw_order_rev_by_curr,
        "exact_dup_rev_by_curr": exact_dup_rev_by_curr,
        "conflicting_dup_ids": conflicting_dup_ids,
        "conflicting_dup_rev_by_curr": conflicting_dup_rev_by_curr,
        "test_excluded_count": test_excluded_count,
        "test_rev_by_curr": test_rev_by_curr,
        "null_rev_order_count": null_rev_order_count,
        "lead_no_rev_count": lead_no_rev_count,
        "neg_rev_order_count": neg_rev_order_count,
        "neg_rev_by_curr": neg_rev_by_curr,
        "unparseable_rev_by_curr": unparseable_rev_by_curr,
        "refund_by_curr": refund_by_curr,
    }
    LOGGER.info(
        "Cleaned Shopify/CRM: raw=%d (orders=%d, leads=%d) -> clean_orders=%d, clean_leads=%d, removed=%d",
        raw_count,
        raw_order_count,
        raw_lead_count,
        len(orders_clean),
        len(leads_clean),
        stats["removed_rows"],
    )
    return orders_clean, leads_clean, stats


def build_reconciled_table(
    google_clean: pd.DataFrame,
    meta_campaign_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    leads_clean: pd.DataFrame,
    usd_to_pkr: float,
) -> pd.DataFrame:
    """Join daily campaign ad metrics with daily attributed orders & leads without silent currency mixing."""
    ads_all = pd.concat([google_clean, meta_campaign_clean], ignore_index=True)

    # Pivot native currencies into explicit PKR and USD columns per (date, platform, campaign_key)
    ads_all["spend_pkr"] = np.where(ads_all["currency"] == "PKR", ads_all["spend"], 0.0)
    ads_all["spend_usd"] = np.where(ads_all["currency"] == "USD", ads_all["spend"], 0.0)
    ads_all["platform_conv_value_pkr"] = np.where(ads_all["currency"] == "PKR", ads_all["platform_conv_value"], 0.0)
    ads_all["platform_conv_value_usd"] = np.where(ads_all["currency"] == "USD", ads_all["platform_conv_value"], 0.0)

    ads_agg = (
        ads_all.groupby(["date", "platform", "campaign_key"], as_index=False)
        .agg(
            campaign_id=("campaign_id", lambda x: "|".join(sorted(set(x)))),
            campaign_name=("campaign_name", lambda x: " | ".join(sorted(set(x)))),
            ad_currencies=("currency", lambda x: ",".join(sorted(set(x)))),
            impressions=("impressions", "sum"),
            clicks=("clicks", "sum"),
            spend_pkr=("spend_pkr", "sum"),
            spend_usd=("spend_usd", "sum"),
            platform_conversions=("platform_conversions", "sum"),
            platform_conv_value_pkr=("platform_conv_value_pkr", "sum"),
            platform_conv_value_usd=("platform_conv_value_usd", "sum"),
        )
    )

    # Aggregate orders to (date, platform, campaign_key)
    ord_df = orders_clean.copy()
    ord_df["gross_revenue_pkr"] = np.where(ord_df["currency"] == "PKR", ord_df["total_price"], 0.0)
    ord_df["gross_revenue_usd"] = np.where(ord_df["currency"] == "USD", ord_df["total_price"], 0.0)
    ord_df["refund_amount_pkr"] = np.where(ord_df["currency"] == "PKR", ord_df["refund_amount"], 0.0)
    ord_df["refund_amount_usd"] = np.where(ord_df["currency"] == "USD", ord_df["refund_amount"], 0.0)
    ord_df["net_revenue_pkr"] = np.where(ord_df["currency"] == "PKR", ord_df["net_revenue"], 0.0)
    ord_df["net_revenue_usd"] = np.where(ord_df["currency"] == "USD", ord_df["net_revenue"], 0.0)
    ord_df["refunded_order_flag"] = ord_df["is_fully_refunded"].astype(int)

    orders_agg = (
        ord_df.groupby(["date", "platform", "campaign_key"], as_index=False)
        .agg(
            channel_group=("channel_group", "first"),
            orders_placed=("record_id", "count"),
            orders_fully_refunded=("refunded_order_flag", "sum"),
            clean_conversions=("clean_conversion_flag", "sum"),
            gross_revenue_pkr=("gross_revenue_pkr", "sum"),
            gross_revenue_usd=("gross_revenue_usd", "sum"),
            refund_amount_pkr=("refund_amount_pkr", "sum"),
            refund_amount_usd=("refund_amount_usd", "sum"),
            net_revenue_pkr=("net_revenue_pkr", "sum"),
            net_revenue_usd=("net_revenue_usd", "sum"),
        )
    )

    # Aggregate leads to (date, platform, campaign_key)
    if not leads_clean.empty:
        leads_df = leads_clean.copy()
        leads_df["converted_lead_flag"] = (leads_df["lead_status"] == "converted").astype(int)
        leads_agg = (
            leads_df.groupby(["date", "platform", "campaign_key"], as_index=False)
            .agg(
                leads_count=("record_id", "count"),
                converted_leads_count=("converted_lead_flag", "sum"),
            )
        )
    else:
        leads_agg = pd.DataFrame(columns=["date", "platform", "campaign_key", "leads_count", "converted_leads_count"])

    merged = ads_agg.merge(orders_agg, on=["date", "platform", "campaign_key"], how="outer", indicator="_ord_merge")
    merged = merged.merge(leads_agg, on=["date", "platform", "campaign_key"], how="outer")

    # Classify join status
    def classify_join(row: pd.Series) -> str:
        has_ad = pd.notna(row.get("campaign_name"))
        has_ord = pd.notna(row.get("orders_placed")) and float(row.get("orders_placed") or 0) > 0
        plat = str(row.get("platform", ""))
        if has_ad and has_ord:
            return "matched_ad_and_orders"
        if has_ad and not has_ord:
            return "ad_only_no_orders"
        if plat in {"google_ads", "meta_ads"}:
            return "paid_platform_unmatched_campaign"
        if plat.startswith("non_ad_"):
            return "non_ad_channel"
        return "unattributed"

    merged["join_status"] = merged.apply(classify_join, axis=1)
    merged["campaign_id"] = merged["campaign_id"].fillna("")
    merged["campaign_name"] = merged["campaign_name"].fillna("")
    merged["ad_currencies"] = merged["ad_currencies"].fillna("")
    default_channel = merged["platform"].map(
        {
            "google_ads": "paid_search_shopping",
            "meta_ads": "paid_social",
            "non_ad_organic": "organic",
            "non_ad_email": "email",
            "non_ad_whatsapp": "whatsapp",
            "non_ad_referral": "referral",
            "unattributed": "direct_or_unknown",
        }
    ).fillna("other")
    merged["channel_group"] = merged["channel_group"].fillna(default_channel)

    num_cols = [
        "impressions",
        "clicks",
        "spend_pkr",
        "spend_usd",
        "platform_conversions",
        "platform_conv_value_pkr",
        "platform_conv_value_usd",
        "orders_placed",
        "orders_fully_refunded",
        "clean_conversions",
        "gross_revenue_pkr",
        "gross_revenue_usd",
        "refund_amount_pkr",
        "refund_amount_usd",
        "net_revenue_pkr",
        "net_revenue_usd",
        "leads_count",
        "converted_leads_count",
    ]
    for col in num_cols:
        merged[col] = merged[col].fillna(0.0)

    for int_col in ["impressions", "clicks", "orders_placed", "orders_fully_refunded", "clean_conversions", "leads_count", "converted_leads_count"]:
        merged[int_col] = merged[int_col].astype(int)

    # Explicit FX-normalized columns (labeled *_pkr_equiv so native PKR/USD are never mixed silently)
    merged["fx_usd_to_pkr"] = float(usd_to_pkr)
    merged["spend_pkr_equiv"] = (merged["spend_pkr"] + merged["spend_usd"] * usd_to_pkr).round(2)
    merged["net_revenue_pkr_equiv"] = (merged["net_revenue_pkr"] + merged["net_revenue_usd"] * usd_to_pkr).round(2)

    merged = merged.drop(columns=["_ord_merge"]).sort_values(["date", "platform", "campaign_key"]).reset_index(drop=True)
    return merged


def build_bridges(
    google_stats: Dict[str, Any],
    meta_stats: Dict[str, Any],
    shopify_stats: Dict[str, Any],
    google_clean: pd.DataFrame,
    meta_campaign_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compute exact per-currency reconciliation bridges for Spend and Revenue."""
    currencies = sorted(
        set(google_stats["raw_spend_by_curr"].keys())
        | set(meta_stats["raw_spend_by_curr"].keys())
        | set(shopify_stats["raw_order_rev_by_curr"].keys())
    )

    spend_bridge: List[Dict[str, Any]] = []
    for curr in currencies:
        raw_g = float(google_stats["raw_spend_by_curr"].get(curr, 0.0))
        raw_m = float(meta_stats["raw_spend_by_curr"].get(curr, 0.0))
        raw_total = raw_g + raw_m

        dup_g = float(google_stats["dup_spend_by_curr"].get(curr, 0.0))
        dup_m = float(meta_stats["dup_spend_by_curr"].get(curr, 0.0))
        dup_total = dup_g + dup_m

        excl_g = sum(float(d.get(curr, 0.0)) for d in google_stats["excluded_spend_by_curr"].values())
        excl_m = sum(float(d.get(curr, 0.0)) for d in meta_stats["excluded_spend_by_curr"].values())
        excl_total = excl_g + excl_m

        expected_clean = raw_total - dup_total - excl_total
        actual_clean = float(google_clean[google_clean["currency"] == curr]["spend"].sum()) + float(
            meta_campaign_clean[meta_campaign_clean["currency"] == curr]["spend"].sum()
        )
        spend_bridge.append(
            {
                "currency": curr,
                "raw_spend": round(raw_total, 2),
                "minus_duplicates": round(dup_total, 2),
                "minus_invalid_or_negative": round(excl_total, 2),
                "clean_spend": round(actual_clean, 2),
                "bridge_check_diff": round(expected_clean - actual_clean, 4),
            }
        )

    revenue_bridge: List[Dict[str, Any]] = []
    for curr in currencies:
        raw_rev = float(shopify_stats["raw_order_rev_by_curr"].get(curr, 0.0))
        dup_rev = float(shopify_stats["exact_dup_rev_by_curr"].get(curr, 0.0)) + float(
            shopify_stats["conflicting_dup_rev_by_curr"].get(curr, 0.0)
        )
        test_rev = float(shopify_stats["test_rev_by_curr"].get(curr, 0.0))
        invalid_rev = float(shopify_stats["neg_rev_by_curr"].get(curr, 0.0)) + float(
            shopify_stats["unparseable_rev_by_curr"].get(curr, 0.0)
        )
        refunds = float(shopify_stats["refund_by_curr"].get(curr, 0.0))
        expected_clean = raw_rev - dup_rev - test_rev - invalid_rev - refunds
        actual_clean = float(orders_clean[orders_clean["currency"] == curr]["net_revenue"].sum())
        revenue_bridge.append(
            {
                "currency": curr,
                "raw_revenue": round(raw_rev, 2),
                "minus_duplicates": round(dup_rev, 2),
                "minus_test_zero": round(test_rev, 2),
                "minus_invalid_or_negative": round(invalid_rev, 2),
                "minus_refunds": round(refunds, 2),
                "clean_net_revenue": round(actual_clean, 2),
                "bridge_check_diff": round(expected_clean - actual_clean, 4),
            }
        )

    return spend_bridge, revenue_bridge


def build_before_after_table(
    google_raw: pd.DataFrame,
    meta_raw: pd.DataFrame,
    shopify_raw: pd.DataFrame,
    reconciled_df: pd.DataFrame,
    usd_to_pkr: float,
) -> pd.DataFrame:
    """Build Before (naive raw) vs After (clean reconciled) metrics per platform and blended total."""
    # Naive Google Ads spend (uncleaned)
    g_tmp = google_raw.copy()
    g_tmp.columns = [normalize_col_name(c) for c in g_tmp.columns]
    g_tmp["curr"] = g_tmp["currency_code"].str.strip().str.upper()
    g_tmp["sp"] = g_tmp["cost"].map(parse_currency_float).fillna(0.0)
    g_spend_pkr = float(g_tmp[g_tmp["curr"] == "PKR"]["sp"].sum())
    g_spend_usd = float(g_tmp[g_tmp["curr"] == "USD"]["sp"].sum())

    # Naive Meta Ads spend (uncleaned, includes 136 duplicate rows)
    m_tmp = meta_raw.copy()
    m_tmp.columns = [normalize_col_name(c) for c in m_tmp.columns]
    m_tmp["curr"] = m_tmp["account_currency"].str.strip().str.upper()
    m_tmp["sp"] = m_tmp["amount_spent"].map(parse_currency_float).fillna(0.0)
    m_spend_pkr = float(m_tmp[m_tmp["curr"] == "PKR"]["sp"].sum())
    m_spend_usd = float(m_tmp[m_tmp["curr"] == "USD"]["sp"].sum())

    # Naive Shopify orders (no dedupe, no test removal, no refund netting)
    s_tmp = shopify_raw.copy()
    s_tmp.columns = [normalize_col_name(c) for c in s_tmp.columns]
    s_ord = s_tmp[s_tmp["record_type"].str.strip().str.lower() == "order"].copy()
    s_ord["curr"] = s_ord["currency"].str.strip().str.upper()
    s_ord["rev"] = s_ord["total_price"].map(parse_currency_float).fillna(0.0)
    s_ord["platform"] = [
        attribute_record(r["utm_source"], r["utm_medium"], r["utm_campaign"], r["gclid"], r["fbclid"])[0]
        for _, r in s_ord.iterrows()
    ]
    s_ord["rev_pkr"] = np.where(s_ord["curr"] == "PKR", s_ord["rev"], 0.0)
    s_ord["rev_usd"] = np.where(s_ord["curr"] == "USD", s_ord["rev"], 0.0)

    def naive_ord_stats(mask: pd.Series) -> Tuple[int, float, float]:
        sub = s_ord[mask]
        return len(sub), float(sub["rev_pkr"].sum()), float(sub["rev_usd"].sum())

    def clean_stats(mask: pd.Series) -> Tuple[float, float, int, float, float]:
        sub = reconciled_df[mask]
        return (
            float(sub["spend_pkr"].sum()),
            float(sub["spend_usd"].sum()),
            int(sub["clean_conversions"].sum()),
            float(sub["net_revenue_pkr"].sum()),
            float(sub["net_revenue_usd"].sum()),
        )

    rows: List[Dict[str, Any]] = []

    platform_specs = [
        (
            "google_ads",
            (g_spend_pkr, g_spend_usd),
            s_ord["platform"] == "google_ads",
            reconciled_df["platform"] == "google_ads",
            "Refund netting + UTM/gclid alignment",
        ),
        (
            "meta_ads",
            (m_spend_pkr, m_spend_usd),
            s_ord["platform"] == "meta_ads",
            reconciled_df["platform"] == "meta_ads",
            "136 duplicate ad rows removed + refund netting",
        ),
        (
            "non_ad_and_unattributed",
            (0.0, 0.0),
            ~s_ord["platform"].isin(["google_ads", "meta_ads"]),
            ~reconciled_df["platform"].isin(["google_ads", "meta_ads"]),
            "Refund netting on organic/email/whatsapp/direct orders",
        ),
        (
            "blended_total",
            (g_spend_pkr + m_spend_pkr, g_spend_usd + m_spend_usd),
            pd.Series(True, index=s_ord.index),
            pd.Series(True, index=reconciled_df.index),
            "Meta ad dedupe + order refund netting + dup/test removal",
        ),
    ]

    for plat_label, (raw_sp_pkr, raw_sp_usd), raw_ord_mask, clean_mask, reason in platform_specs:
        raw_conv, raw_rev_pkr, raw_rev_usd = naive_ord_stats(raw_ord_mask)
        cln_sp_pkr, cln_sp_usd, cln_conv, cln_rev_pkr, cln_rev_usd = clean_stats(clean_mask)

        raw_sp_eq = raw_sp_pkr + raw_sp_usd * usd_to_pkr
        cln_sp_eq = cln_sp_pkr + cln_sp_usd * usd_to_pkr
        raw_rev_eq = raw_rev_pkr + raw_rev_usd * usd_to_pkr
        cln_rev_eq = cln_rev_pkr + cln_rev_usd * usd_to_pkr

        def _r2(val: float) -> float:
            return round(float(val) + 1e-9, 2)

        def add_metric(metric_name: str, before_val: float, after_val: float, note: str) -> None:
            diff = after_val - before_val
            pct = (100.0 * diff / before_val) if abs(before_val) > 1e-9 else float("nan")
            rows.append(
                {
                    "Metric": metric_name,
                    "Platform": plat_label,
                    "Before (Raw)": _r2(before_val),
                    "After (Clean)": _r2(after_val),
                    "Difference": _r2(diff),
                    "% Change": _r2(pct) if pd.notna(pct) else np.nan,
                    "Main Reason for Change": note,
                }
            )

        # Native currencies (explicitly labeled so currencies are never mixed silently)
        if raw_sp_pkr > 0 or cln_sp_pkr > 0:
            add_metric("Spend (PKR)", raw_sp_pkr, cln_sp_pkr, reason)
        if raw_sp_usd > 0 or cln_sp_usd > 0:
            add_metric("Spend (USD)", raw_sp_usd, cln_sp_usd, reason)
        if raw_sp_eq > 0 or cln_sp_eq > 0:
            add_metric(f"Spend (PKR Equiv @ {usd_to_pkr:.2f})", raw_sp_eq, cln_sp_eq, reason)

        add_metric("Conversions (Orders)", float(raw_conv), float(cln_conv), "Full refunds excluded from clean conversions")
        add_metric("Revenue (PKR)", raw_rev_pkr, cln_rev_pkr, reason)
        add_metric("Revenue (USD)", raw_rev_usd, cln_rev_usd, reason)
        add_metric(f"Revenue (PKR Equiv @ {usd_to_pkr:.2f})", raw_rev_eq, cln_rev_eq, reason)

        if raw_sp_eq > 0 and cln_sp_eq > 0:
            raw_roas = raw_rev_eq / raw_sp_eq
            cln_roas = cln_rev_eq / cln_sp_eq
            add_metric(f"ROAS (PKR Equiv @ {usd_to_pkr:.2f})", raw_roas, cln_roas, reason)

            raw_cpa = (raw_sp_eq / raw_conv) if raw_conv > 0 else float("nan")
            cln_cpa = (cln_sp_eq / cln_conv) if cln_conv > 0 else float("nan")
            if pd.notna(raw_cpa) and pd.notna(cln_cpa):
                add_metric(f"CPA (PKR Equiv @ {usd_to_pkr:.2f})", raw_cpa, cln_cpa, reason)

    return pd.DataFrame(rows)


def format_markdown_table(df: pd.DataFrame) -> str:
    """Render a DataFrame as a GitHub-flavored Markdown table without external dependencies."""
    headers = [str(c) for c in df.columns]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for _, row in df.iterrows():
        vals = []
        for c in df.columns:
            v = row[c]
            if pd.isna(v):
                vals.append("N/A")
            elif isinstance(v, float):
                vals.append(f"{v:,.2f}")
            else:
                vals.append(str(v))
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines) + "\n"


def run_pipeline(
    google_ads_path: Path,
    meta_ads_path: Path,
    shopify_crm_path: Path,
    output_dir: Path,
    usd_to_pkr: float = 278.50,
    expected_start: date = date(2025, 1, 1),
    expected_end: date = date(2025, 3, 31),
) -> Dict[str, Any]:
    """Execute the end-to-end ETL, reconciliation, QA, and reporting pipeline."""
    output_dir.mkdir(parents=True, exist_ok=True)
    log_entries: List[Dict[str, Any]] = []

    # Inspect raw source files
    g_raw = inspect_raw_file(google_ads_path, "google_ads_export.csv", "Day")
    m_raw = inspect_raw_file(meta_ads_path, "meta_ads_export.csv", "Reporting starts")
    s_raw = inspect_raw_file(shopify_crm_path, "shopify_or_crm_leads.csv", "created_at")

    # Clean and standardize each source
    g_clean, g_stats, g_id_collisions = clean_google_ads(g_raw, log_entries)
    m_adset_clean, m_camp_clean, m_stats = clean_meta_ads(m_raw, log_entries)

    valid_ad_campaigns = set(zip(g_clean["platform"], g_clean["campaign_key"])) | set(
        zip(m_camp_clean["platform"], m_camp_clean["campaign_key"])
    )
    orders_clean, leads_clean, s_stats = clean_shopify_crm(s_raw, valid_ad_campaigns, log_entries)

    # Attribute, join, and build reconciliation bridges
    reconciled_df = build_reconciled_table(
        google_clean=g_clean,
        meta_campaign_clean=m_camp_clean,
        orders_clean=orders_clean,
        leads_clean=leads_clean,
        usd_to_pkr=usd_to_pkr,
    )
    spend_bridge, revenue_bridge = build_bridges(
        google_stats=g_stats,
        meta_stats=m_stats,
        shopify_stats=s_stats,
        google_clean=g_clean,
        meta_campaign_clean=m_camp_clean,
        orders_clean=orders_clean,
    )

    # Run automated QA assertions
    excluded_null_summary = {
        "google_null_spend": g_stats["null_spend_count"],
        "meta_null_spend": m_stats["null_spend_count"],
        "shopify_null_order_rev": s_stats["null_rev_order_count"],
        "crm_leads_no_rev_tracked_separately": s_stats["lead_no_rev_count"],
    }
    raw_negative_counts = {
        "google_neg_spend": g_stats["neg_spend_count"],
        "meta_neg_spend": m_stats["neg_spend_count"],
        "shopify_neg_order_rev": s_stats["neg_rev_order_count"],
    }

    qa_results: List[QAResult] = run_all_qa_checks(
        file_stats=[g_stats, m_stats, s_stats],
        ads_clean=pd.concat([g_clean, m_camp_clean], ignore_index=True),
        orders_clean=orders_clean,
        leads_clean=leads_clean,
        reconciled_df=reconciled_df,
        spend_bridge=spend_bridge,
        revenue_bridge=revenue_bridge,
        excluded_null_summary=excluded_null_summary,
        raw_negative_counts=raw_negative_counts,
        ad_id_collisions=g_id_collisions,
        conflicting_order_dups=s_stats["conflicting_dup_ids"],
        expected_start=expected_start,
        expected_end=expected_end,
        tolerance=0.01,
    )

    # Compute raw vs. clean comparison table
    ba_df = build_before_after_table(
        google_raw=g_raw,
        meta_raw=m_raw,
        shopify_raw=s_raw,
        reconciled_df=reconciled_df,
        usd_to_pkr=usd_to_pkr,
    )

    # Write output artifacts deterministically (idempotent)
    reconciled_path = output_dir / "cleaned_reconciled_output.csv"
    ba_csv_path = output_dir / "before_after_quality_table.csv"
    ba_md_path = output_dir / "before_after_quality_table.md"
    cleaning_log_path = output_dir / "cleaning_log.csv"
    qa_csv_path = output_dir / "qa_results.csv"

    reconciled_df.to_csv(reconciled_path, index=False)
    ba_df.to_csv(ba_csv_path, index=False)
    ba_md_path.write_text(format_markdown_table(ba_df), encoding="utf-8")

    log_df = pd.DataFrame(
        log_entries,
        columns=[
            "source_file",
            "record_key",
            "action",
            "reason",
            "column",
            "old_value",
            "new_value",
            "impact_amount",
            "currency",
        ],
    )
    log_df.to_csv(cleaning_log_path, index=False)

    qa_df = pd.DataFrame([r.to_dict() for r in qa_results])
    qa_df.to_csv(qa_csv_path, index=False)

    LOGGER.info("=== QA RESULTS SUMMARY ===")
    for r in qa_results:
        LOGGER.info("[%s] %s | actual=%s | expected=%s", r.status, r.check_name, r.actual, r.expected)

    LOGGER.info("=== SPEND BRIDGE ===")
    for b in spend_bridge:
        LOGGER.info("%s", b)

    LOGGER.info("=== REVENUE BRIDGE ===")
    for b in revenue_bridge:
        LOGGER.info("%s", b)

    LOGGER.info("Saved all deliverables to %s", output_dir)
    return {
        "reconciled_df": reconciled_df,
        "before_after_df": ba_df,
        "qa_results": qa_results,
        "spend_bridge": spend_bridge,
        "revenue_bridge": revenue_bridge,
        "cleaning_log_df": log_df,
        "stats": {"google": g_stats, "meta": m_stats, "shopify": s_stats},
    }


def run_sample_verification_test() -> None:
    """Run the pipeline on a small synthetic dataset with known ground-truth answers."""
    LOGGER.info("=== RUNNING SYNTHETIC SAMPLE VERIFICATION TEST ===")
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        g_path = tmp / "google_ads_export.csv"
        m_path = tmp / "meta_ads_export.csv"
        s_path = tmp / "shopify_or_crm_leads.csv"
        out_dir = tmp / "out"

        # Google Ads: 2 valid rows (1 with $1,234.50 format), 1 duplicate row, 1 negative spend error
        pd.DataFrame(
            [
                {
                    "Day": "01/05/2025",
                    "Campaign ID": "101",
                    "Campaign": "Search | Brand",
                    "Campaign type": "Search",
                    "Currency code": "PKR",
                    "Impr.": "1000",
                    "Clicks": "100",
                    "Cost": "PKR 5,000",
                    "Conversions": "5",
                    "Conv. value": "20000",
                    "Search impr. share": "50%",
                    "Final URL suffix": "utm_source=google&utm_medium=cpc&utm_campaign=search_brand",
                },
                {
                    "Day": "01/05/2025",
                    "Campaign ID": "101",
                    "Campaign": "Search | Brand",
                    "Campaign type": "Search",
                    "Currency code": "PKR",
                    "Impr.": "1000",
                    "Clicks": "100",
                    "Cost": "PKR 5,500",
                    "Conversions": "6",
                    "Conv. value": "22000",
                    "Search impr. share": "50%",
                    "Final URL suffix": "utm_source=google&utm_medium=cpc&utm_campaign=search_brand",
                },
                {
                    "Day": "01/06/2025",
                    "Campaign ID": "102",
                    "Campaign": "Shopping | International (USD)",
                    "Campaign type": "Shopping",
                    "Currency code": "USD",
                    "Impr.": "500",
                    "Clicks": "50",
                    "Cost": "$1,234.50",
                    "Conversions": "10",
                    "Conv. value": "4000",
                    "Search impr. share": "--",
                    "Final URL suffix": "utm_source=google&utm_medium=cpc&utm_campaign=shopping_international_usd",
                },
                {
                    "Day": "01/07/2025",
                    "Campaign ID": "101",
                    "Campaign": "Search | Brand",
                    "Campaign type": "Search",
                    "Currency code": "PKR",
                    "Impr.": "100",
                    "Clicks": "10",
                    "Cost": "-50.00",
                    "Conversions": "0",
                    "Conv. value": "0",
                    "Search impr. share": "--",
                    "Final URL suffix": "utm_source=google&utm_medium=cpc&utm_campaign=search_brand",
                },
            ]
        ).to_csv(g_path, index=False)

        # Meta Ads: 1 valid row, 2 duplicate rows (keeping latest = 200.00)
        pd.DataFrame(
            [
                {
                    "Reporting starts": "2025-01-05",
                    "Account ID": "act_1",
                    "Account currency": "USD",
                    "Campaign ID": "201",
                    "Campaign name": "NA_PROSPECT_LAL1_Q1",
                    "Ad set ID": "301",
                    "Ad set name": "LAL 1%",
                    "Impressions": "2000",
                    "Reach": "1500",
                    "Link clicks": "40",
                    "Amount spent": "200.00",
                    "Purchases": "2",
                    "Purchases conversion value": "400.00",
                    "URL tags": "",
                },
                {
                    "Reporting starts": "2025-01-05",
                    "Account ID": "act_1",
                    "Account currency": "USD",
                    "Campaign ID": "201",
                    "Campaign name": "NA_PROSPECT_LAL1_Q1",
                    "Ad set ID": "301",
                    "Ad set name": "LAL 1%",
                    "Impressions": "2000",
                    "Reach": "1500",
                    "Link clicks": "40",
                    "Amount spent": "200.00",
                    "Purchases": "2",
                    "Purchases conversion value": "400.00",
                    "URL tags": "",
                },
                {
                    "Reporting starts": "2025-01-05",
                    "Account ID": "act_1",
                    "Account currency": "USD",
                    "Campaign ID": "201",
                    "Campaign name": "NA_PROSPECT_LAL1_Q1",
                    "Ad set ID": "301",
                    "Ad set name": "LAL 1%",
                    "Impressions": "2000",
                    "Reach": "1500",
                    "Link clicks": "40",
                    "Amount spent": "200.00",
                    "Purchases": "3",
                    "Purchases conversion value": "600.00",
                    "URL tags": "",
                },
            ]
        ).to_csv(m_path, index=False)

        # Shopify/CRM: 1 paid PKR order (European 1.234,50), 1 exact dup, 1 full refund, 1 partial refund, 1 test, 1 zero order
        base_order = {
            "country": "PK",
            "city": "lahore",
            "payment_gateway": "Card",
            "utm_source": "google",
            "utm_medium": "cpc",
            "utm_campaign": "search_brand",
            "utm_content": "",
            "utm_term": "",
            "fbclid": "",
            "gclid": "",
            "landing_page": "/",
            "discount_code": "",
            "lead_status": "",
        }
        pd.DataFrame(
            [
                {
                    **base_order,
                    "record_id": "#T1",
                    "record_type": "order",
                    "created_at": "2025-01-05T10:00:00+05:00",
                    "customer_email": "buyer1@gmail.com",
                    "financial_status": "paid",
                    "currency": "PKR",
                    "total_price": "1.234,50",
                    "refund_amount": "",
                    "refunded_at": "",
                },
                {
                    **base_order,
                    "record_id": "#T1",
                    "record_type": "order",
                    "created_at": "2025-01-05T10:00:00+05:00",
                    "customer_email": "buyer1@gmail.com",
                    "financial_status": "paid",
                    "currency": "PKR",
                    "total_price": "1.234,50",
                    "refund_amount": "",
                    "refunded_at": "",
                },
                {
                    **base_order,
                    "record_id": "#T2",
                    "record_type": "order",
                    "created_at": "2025-01-05T11:00:00+05:00",
                    "customer_email": "buyer2@gmail.com",
                    "financial_status": "refunded",
                    "currency": "PKR",
                    "total_price": "2000.00",
                    "refund_amount": "2000.00",
                    "refunded_at": "2025-01-06T11:00:00+05:00",
                },
                {
                    **base_order,
                    "record_id": "#T3",
                    "record_type": "order",
                    "created_at": "2025-01-05T12:00:00+05:00",
                    "customer_email": "buyer3@gmail.com",
                    "financial_status": "partially_refunded",
                    "currency": "PKR",
                    "total_price": "3000.00",
                    "refund_amount": "500.00",
                    "refunded_at": "2025-01-06T12:00:00+05:00",
                },
                {
                    **base_order,
                    "record_id": "#T4",
                    "record_type": "order",
                    "created_at": "2025-01-05T13:00:00+05:00",
                    "customer_email": "test.user@nooratelier.com",
                    "financial_status": "paid",
                    "currency": "PKR",
                    "total_price": "9999.00",
                    "refund_amount": "",
                    "refunded_at": "",
                },
                {
                    **base_order,
                    "record_id": "#T5",
                    "record_type": "order",
                    "created_at": "2025-01-05T14:00:00+05:00",
                    "customer_email": "buyer5@gmail.com",
                    "financial_status": "paid",
                    "currency": "PKR",
                    "total_price": "0.00",
                    "refund_amount": "",
                    "refunded_at": "",
                },
            ]
        ).to_csv(s_path, index=False)

        res = run_pipeline(
            google_ads_path=g_path,
            meta_ads_path=m_path,
            shopify_crm_path=s_path,
            output_dir=out_dir,
            usd_to_pkr=278.50,
            expected_start=date(2025, 1, 1),
            expected_end=date(2025, 1, 31),
        )

        rec = res["reconciled_df"]
        # Expected clean spend: Google PKR=5500 (kept latest), Google USD=1234.50, Meta USD=200.00 -> PKR=5500, USD=1434.50
        assert abs(float(rec["spend_pkr"].sum()) - 5500.00) < 0.01, f"Unexpected PKR spend: {rec['spend_pkr'].sum()}"
        assert abs(float(rec["spend_usd"].sum()) - 1434.50) < 0.01, f"Unexpected USD spend: {rec['spend_usd'].sum()}"
        # Expected clean net revenue PKR: 1234.50 (#T1) + 0 (#T2 refunded) + 2500.00 (#T3 partial) = 3734.50
        assert abs(float(rec["net_revenue_pkr"].sum()) - 3734.50) < 0.01, f"Unexpected PKR rev: {rec['net_revenue_pkr'].sum()}"
        # Expected clean conversions: #T1 and #T3 => 2
        assert int(rec["clean_conversions"].sum()) == 2, f"Unexpected clean conversions: {rec['clean_conversions'].sum()}"
        # All QA checks must PASS or WARN (no FAIL)
        failed = [r for r in res["qa_results"] if r.status == "FAIL"]
        assert not failed, f"QA failed on sample test: {failed}"
        LOGGER.info("SAMPLE VERIFICATION TEST PASSED: spend_pkr=5500.00, spend_usd=1434.50, net_rev_pkr=3734.50, clean_conv=2")


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    repo_root = SCRIPT_DIR.parent
    parser = argparse.ArgumentParser(description="Marketing ETL and Reconciliation Pipeline")
    parser.add_argument("--google-ads", type=Path, default=repo_root / "data" / "google_ads_export.csv", help="Path to Google Ads CSV")
    parser.add_argument("--meta-ads", type=Path, default=repo_root / "data" / "meta_ads_export.csv", help="Path to Meta Ads CSV")
    parser.add_argument("--shopify-crm", type=Path, default=repo_root / "data" / "shopify_or_crm_leads.csv", help="Path to Shopify/CRM CSV")
    parser.add_argument("--output-dir", type=Path, default=repo_root / "outputs", help="Directory for output artifacts")
    parser.add_argument("--usd-to-pkr", type=float, default=278.50, help="FX rate used for PKR-equivalent blended view")
    parser.add_argument("--start-date", type=str, default="2025-01-01", help="Expected reporting window start (YYYY-MM-DD)")
    parser.add_argument("--end-date", type=str, default="2025-03-31", help="Expected reporting window end (YYYY-MM-DD)")
    parser.add_argument("--run-sample-test", action="store_true", help="Run synthetic sample test before/with pipeline")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser.parse_args()


def main() -> None:
    """CLI entrypoint."""
    args = parse_args()
    setup_logging(verbose=args.verbose)

    if args.run_sample_test:
        run_sample_verification_test()

    run_pipeline(
        google_ads_path=args.google_ads,
        meta_ads_path=args.meta_ads,
        shopify_crm_path=args.shopify_crm,
        output_dir=args.output_dir,
        usd_to_pkr=args.usd_to_pkr,
        expected_start=date.fromisoformat(args.start_date),
        expected_end=date.fromisoformat(args.end_date),
    )


if __name__ == "__main__":
    main()
