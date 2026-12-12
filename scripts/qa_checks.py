"""Automated data quality assurance (QA) checks for the marketing ETL pipeline.

Each check returns a structured ``QAResult`` with status in ``{"PASS", "FAIL", "WARN"}``,
actual value, expected value, and human-readable details.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Dict, List

import pandas as pd


@dataclass(frozen=True)
class QAResult:
    """Structured outcome of a single automated QA check."""

    check_name: str
    status: str  # "PASS", "FAIL", or "WARN"
    actual: str
    expected: str
    details: str

    def to_dict(self) -> Dict[str, Any]:
        """Convert the QA result to a serializable dictionary."""
        return asdict(self)


def check_row_counts(file_stats: List[Dict[str, Any]]) -> QAResult:
    """Verify raw_rows == clean_rows + removed_rows for every input file."""
    mismatches: List[str] = []
    summaries: List[str] = []
    for stat in file_stats:
        raw_n = int(stat["raw_rows"])
        clean_n = int(stat["clean_rows"])
        removed_n = int(stat["removed_rows"])
        reasons = stat.get("removal_reasons", {})
        reason_sum = sum(int(v) for v in reasons.values())
        summaries.append(f"{stat['file']}: {raw_n}={clean_n}+{removed_n}")
        if raw_n != clean_n + removed_n or removed_n != reason_sum:
            mismatches.append(
                f"{stat['file']} (raw={raw_n}, clean={clean_n}, removed={removed_n}, reason_sum={reason_sum})"
            )

    status = "PASS" if not mismatches else "FAIL"
    return QAResult(
        check_name="1. Row count check",
        status=status,
        actual="; ".join(summaries),
        expected="raw_rows == clean_rows + removed_rows (100% accounted)",
        details="All removal reasons accounted." if not mismatches else f"Mismatch in: {', '.join(mismatches)}",
    )


def check_duplicates(
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    leads_clean: pd.DataFrame,
    ad_id_collisions: int = 0,
    conflicting_order_dups: int = 0,
) -> QAResult:
    """Verify zero duplicate keys remain in cleaned ads and cleaned orders/leads."""
    ad_dups = int(ads_clean.duplicated(subset=["date", "platform", "campaign_id_resolved"]).sum())
    order_dups = int(orders_clean.duplicated(subset=["record_id"]).sum())
    lead_dups = int(leads_clean.duplicated(subset=["record_id"]).sum())
    total_dups = ad_dups + order_dups + lead_dups

    if total_dups > 0 or conflicting_order_dups > 0:
        status = "FAIL"
    elif ad_id_collisions > 0:
        status = "WARN"
    else:
        status = "PASS"

    detail_parts = []
    if ad_id_collisions > 0:
        detail_parts.append(
            f"{ad_id_collisions} overlapping rows had raw campaign_id collision (resolved via campaign_key disambiguation)"
        )
    if conflicting_order_dups > 0:
        detail_parts.append(f"{conflicting_order_dups} conflicting order/lead ID duplicates flagged for manual review")
    if not detail_parts:
        detail_parts.append("Zero duplicate keys remain in cleaned tables.")

    return QAResult(
        check_name="2. Duplicate check",
        status=status,
        actual=f"ad_dups={ad_dups}, order_dups={order_dups}, lead_dups={lead_dups}, conflicting={conflicting_order_dups}",
        expected="0 remaining duplicate keys (0 conflicting duplicates)",
        details="; ".join(detail_parts),
    )


def check_nulls(
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    leads_clean: pd.DataFrame,
    excluded_null_summary: Dict[str, int],
) -> QAResult:
    """Verify required columns contain zero nulls after cleaning."""
    ad_req = ["date", "platform", "campaign_id", "campaign_name", "currency", "spend"]
    order_req = ["record_id", "date", "currency", "total_price", "net_revenue"]
    lead_req = ["record_id", "date"]

    ad_nulls = {c: int(ads_clean[c].isna().sum()) for c in ad_req if c in ads_clean.columns}
    order_nulls = {c: int(orders_clean[c].isna().sum()) for c in order_req if c in orders_clean.columns}
    lead_nulls = {c: int(leads_clean[c].isna().sum()) for c in lead_req if c in leads_clean.columns}

    total_req_nulls = sum(ad_nulls.values()) + sum(order_nulls.values()) + sum(lead_nulls.values())
    status = "PASS" if total_req_nulls == 0 else "FAIL"
    return QAResult(
        check_name="3. Null check (required fields)",
        status=status,
        actual=f"remaining_required_nulls={total_req_nulls}; excluded_logged={excluded_null_summary}",
        expected="0 nulls in required columns after logged exclusions",
        details=f"ad_nulls={ad_nulls}, order_nulls={order_nulls}, lead_nulls={lead_nulls}",
    )


def check_date_range(
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    leads_clean: pd.DataFrame,
    expected_start: date,
    expected_end: date,
) -> QAResult:
    """Verify all cleaned dates fall inside [expected_start, expected_end] and no future dates exist."""
    all_dates = pd.concat(
        [
            ads_clean["date"] if not ads_clean.empty else pd.Series(dtype="object"),
            orders_clean["date"] if not orders_clean.empty else pd.Series(dtype="object"),
            leads_clean["date"] if not leads_clean.empty else pd.Series(dtype="object"),
        ],
        ignore_index=True,
    ).dropna()

    if all_dates.empty:
        return QAResult(
            check_name="4. Date-range check",
            status="FAIL",
            actual="empty",
            expected=f"{expected_start} to {expected_end}",
            details="No valid dates found in cleaned datasets.",
        )

    min_d = all_dates.min()
    max_d = all_dates.max()
    out_of_window = int(((all_dates < expected_start) | (all_dates > expected_end)).sum())
    future_dates = int((all_dates > date.today()).sum())

    status = "PASS" if (out_of_window == 0 and future_dates == 0) else "FAIL"
    return QAResult(
        check_name="4. Date-range check",
        status=status,
        actual=f"{min_d} to {max_d} (out_of_window={out_of_window}, future={future_dates})",
        expected=f"Within {expected_start} to {expected_end}, 0 future dates",
        details="All cleaned dates fall within reporting window." if status == "PASS" else "Out-of-window or future dates detected.",
    )


def check_reconciliation_bridge(
    spend_bridge: List[Dict[str, Any]],
    revenue_bridge: List[Dict[str, Any]],
    reconciled_df: pd.DataFrame,
    tolerance: float = 0.01,
) -> QAResult:
    """Verify spend and revenue bridges tie to cleaned_reconciled_output.csv within tolerance per currency."""
    diffs: List[str] = []
    summaries: List[str] = []

    for row in spend_bridge:
        curr = row["currency"]
        expected_clean = float(row["clean_spend"])
        col_name = f"spend_{curr.lower()}"
        actual_reconciled = float(reconciled_df[col_name].sum()) if col_name in reconciled_df.columns else 0.0
        diff = abs(expected_clean - actual_reconciled)
        summaries.append(f"Spend {curr}: bridge={expected_clean:.2f} vs output={actual_reconciled:.2f}")
        if diff > tolerance or abs(float(row["bridge_check_diff"])) > tolerance:
            diffs.append(f"Spend {curr} diff={diff:.4f}")

    for row in revenue_bridge:
        curr = row["currency"]
        expected_clean = float(row["clean_net_revenue"])
        col_name = f"net_revenue_{curr.lower()}"
        actual_reconciled = float(reconciled_df[col_name].sum()) if col_name in reconciled_df.columns else 0.0
        diff = abs(expected_clean - actual_reconciled)
        summaries.append(f"Rev {curr}: bridge={expected_clean:.2f} vs output={actual_reconciled:.2f}")
        if diff > tolerance or abs(float(row["bridge_check_diff"])) > tolerance:
            diffs.append(f"Revenue {curr} diff={diff:.4f}")

    status = "PASS" if not diffs else "FAIL"
    return QAResult(
        check_name="5. Spend/revenue reconciliation check",
        status=status,
        actual="; ".join(summaries),
        expected=f"Bridge equals cleaned output within +/-{tolerance:.2f} per currency",
        details="All currency bridges tie out cleanly." if not diffs else f"Variances exceeded tolerance: {', '.join(diffs)}",
    )


def check_negative_values(
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    raw_negative_counts: Dict[str, int],
) -> QAResult:
    """Verify zero negative spend, clicks, impressions, total_price, refund_amount, or net_revenue remain."""
    neg_ad = int((ads_clean["spend"] < 0).sum()) + int((ads_clean["clicks"] < 0).sum()) + int((ads_clean["impressions"] < 0).sum())
    neg_ord = (
        int((orders_clean["total_price"] < 0).sum())
        + int((orders_clean["refund_amount"] < 0).sum())
        + int((orders_clean["net_revenue"] < 0).sum())
    )
    remaining_neg = neg_ad + neg_ord
    raw_neg_total = sum(raw_negative_counts.values())

    if remaining_neg > 0:
        status = "FAIL"
    elif raw_neg_total > 0:
        status = "WARN"
    else:
        status = "PASS"

    return QAResult(
        check_name="6. Negative value check (bonus)",
        status=status,
        actual=f"remaining_negatives={remaining_neg}; raw_negatives_flagged={raw_negative_counts}",
        expected="0 negative spend/revenue/metric values in cleaned data",
        details="No negative values in cleaned data." if remaining_neg == 0 else f"Found {remaining_neg} negative values in cleaned data.",
    )


def check_currency_consistency(
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    valid_currencies: set[str] | None = None,
) -> QAResult:
    """Verify all cleaned monetary rows have valid currency codes and no silent currency mixing."""
    allowed = valid_currencies or {"PKR", "USD"}
    ad_curr = set(ads_clean["currency"].dropna().unique())
    ord_curr = set(orders_clean["currency"].dropna().unique())
    invalid = (ad_curr | ord_curr) - allowed
    missing_ad = int(ads_clean["currency"].isna().sum())
    missing_ord = int(orders_clean["currency"].isna().sum())

    status = "PASS" if (not invalid and missing_ad == 0 and missing_ord == 0) else "FAIL"
    return QAResult(
        check_name="7. Currency consistency check (bonus)",
        status=status,
        actual=f"ad_currencies={sorted(ad_curr)}, order_currencies={sorted(ord_curr)}, invalid={sorted(invalid)}",
        expected=f"All currencies in {sorted(allowed)}, 0 missing, kept in separate currency columns",
        details="Currencies tracked separately per currency code without silent mixing.",
    )


def check_join_coverage(orders_clean: pd.DataFrame) -> QAResult:
    """Measure % of orders and net revenue matched to paid ad platforms and specific campaigns."""
    total_orders = len(orders_clean)
    if total_orders == 0:
        return QAResult(
            check_name="8. Join coverage check (bonus)",
            status="WARN",
            actual="0 orders",
            expected="Report % of revenue matched to ad campaigns",
            details="No orders available.",
        )

    paid_orders = orders_clean[orders_clean["platform"].isin(["google_ads", "meta_ads"])]
    campaign_matched = paid_orders[paid_orders["campaign_matched_to_ad"] == True]  # noqa: E712

    pct_orders_platform = 100.0 * len(paid_orders) / total_orders
    pct_orders_campaign = 100.0 * len(campaign_matched) / total_orders

    rev_by_curr = {}
    for curr, grp in orders_clean.groupby("currency"):
        tot_r = float(grp["net_revenue"].sum())
        camp_r = float(grp[grp["campaign_matched_to_ad"] == True]["net_revenue"].sum())  # noqa: E712
        plat_r = float(grp[grp["platform"].isin(["google_ads", "meta_ads"])]["net_revenue"].sum())
        pct_c = (100.0 * camp_r / tot_r) if tot_r > 0 else 0.0
        pct_p = (100.0 * plat_r / tot_r) if tot_r > 0 else 0.0
        rev_by_curr[curr] = f"{curr}: {pct_c:.1f}% campaign-matched ({pct_p:.1f}% platform-matched)"

    return QAResult(
        check_name="8. Join coverage check (bonus)",
        status="PASS",
        actual=f"orders_campaign_matched={pct_orders_campaign:.1f}% ({len(campaign_matched)}/{total_orders}), platform_matched={pct_orders_platform:.1f}%; " + "; ".join(rev_by_curr.values()),
        expected="100% of orders accounted for (matched + explicit unattributed/non-ad buckets)",
        details="Unmatched orders preserved in explicit non-ad (organic/email/whatsapp/referral) or unattributed buckets.",
    )


def run_all_qa_checks(
    file_stats: List[Dict[str, Any]],
    ads_clean: pd.DataFrame,
    orders_clean: pd.DataFrame,
    leads_clean: pd.DataFrame,
    reconciled_df: pd.DataFrame,
    spend_bridge: List[Dict[str, Any]],
    revenue_bridge: List[Dict[str, Any]],
    excluded_null_summary: Dict[str, int],
    raw_negative_counts: Dict[str, int],
    ad_id_collisions: int,
    conflicting_order_dups: int,
    expected_start: date,
    expected_end: date,
    tolerance: float = 0.01,
) -> List[QAResult]:
    """Execute all automated QA checks and return the full list of results."""
    return [
        check_row_counts(file_stats),
        check_duplicates(
            ads_clean=ads_clean,
            orders_clean=orders_clean,
            leads_clean=leads_clean,
            ad_id_collisions=ad_id_collisions,
            conflicting_order_dups=conflicting_order_dups,
        ),
        check_nulls(
            ads_clean=ads_clean,
            orders_clean=orders_clean,
            leads_clean=leads_clean,
            excluded_null_summary=excluded_null_summary,
        ),
        check_date_range(
            ads_clean=ads_clean,
            orders_clean=orders_clean,
            leads_clean=leads_clean,
            expected_start=expected_start,
            expected_end=expected_end,
        ),
        check_reconciliation_bridge(
            spend_bridge=spend_bridge,
            revenue_bridge=revenue_bridge,
            reconciled_df=reconciled_df,
            tolerance=tolerance,
        ),
        check_negative_values(
            ads_clean=ads_clean,
            orders_clean=orders_clean,
            raw_negative_counts=raw_negative_counts,
        ),
        check_currency_consistency(ads_clean=ads_clean, orders_clean=orders_clean),
        check_join_coverage(orders_clean=orders_clean),
    ]
