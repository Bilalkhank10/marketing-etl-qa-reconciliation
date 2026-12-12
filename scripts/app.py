"""Single-page Executive Marketing KPI Dashboard (Liquid Glass Streamlit Edition).

Reads verified reconciliation outputs from ../outputs/ and renders a responsive
Apple Liquid Glass one-page executive summary for non-technical stakeholders.

Run with:
    streamlit run scripts/app.py
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

DATA_DIR = Path(__file__).resolve().parent.parent / "outputs"

CHANNEL_LABELS: Dict[str, str] = {
    "google_ads": "Google Ads",
    "meta_ads": "Meta Ads",
    "non_ad_organic": "Organic (Search & Social)",
    "non_ad_email": "Email (Klaviyo)",
    "non_ad_whatsapp": "WhatsApp",
    "non_ad_referral": "Referral & Influencers",
    "unattributed": "Unattributed (Direct / Unknown)",
}

PAID_PLATFORMS = {"google_ads", "meta_ads"}


@st.cache_data
def load_verified_data(base_dir: Path) -> Dict[str, Any]:
    """Load reconciled data, QA gate results, and before/after summary."""
    qa_path = base_dir / "qa_results.csv"
    rec_path = base_dir / "cleaned_reconciled_output.csv"
    ba_path = base_dir / "before_after_quality_table.csv"

    qa_df = pd.read_csv(qa_path)
    rec_df = pd.read_csv(rec_path)
    ba_df = pd.read_csv(ba_path)
    last_refresh = datetime.fromtimestamp(rec_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")

    return {
        "qa": qa_df,
        "rec": rec_df,
        "ba": ba_df,
        "last_refresh": last_refresh,
    }


def compute_dashboard_kpis(rec: pd.DataFrame) -> Dict[str, Any]:
    """Compute all 7 executive KPIs strictly from cleaned_reconciled_output.csv."""
    fx = float(rec["fx_usd_to_pkr"].iloc[0])

    spend_pkr = float(rec["spend_pkr"].sum())
    spend_usd = float(rec["spend_usd"].sum())
    total_spend_eq = spend_pkr + spend_usd * fx

    gross_pkr = float(rec["gross_revenue_pkr"].sum())
    gross_usd = float(rec["gross_revenue_usd"].sum())
    refund_pkr = float(rec["refund_amount_pkr"].sum())
    refund_usd = float(rec["refund_amount_usd"].sum())

    net_pkr = float(rec["net_revenue_pkr"].sum())
    net_usd = float(rec["net_revenue_usd"].sum())
    total_net_eq = net_pkr + net_usd * fx
    total_refund_eq = refund_pkr + refund_usd * fx

    clean_conversions = int(rec["clean_conversions"].sum())
    orders_placed = int(rec["orders_placed"].sum())
    orders_refunded = int(rec["orders_fully_refunded"].sum())

    blended_roas = total_net_eq / total_spend_eq if total_spend_eq > 0 else 0.0
    true_cpa = total_spend_eq / clean_conversions if clean_conversions > 0 else 0.0

    # Channel breakdown
    ch = rec.groupby("platform", as_index=False).agg(
        spend_pkr=("spend_pkr", "sum"),
        spend_usd=("spend_usd", "sum"),
        net_rev_pkr=("net_revenue_pkr", "sum"),
        net_rev_usd=("net_revenue_usd", "sum"),
        clean_conversions=("clean_conversions", "sum"),
    )
    ch["Spend (PKR)"] = ch["spend_pkr"] + ch["spend_usd"] * fx
    ch["Net Revenue (PKR)"] = ch["net_rev_pkr"] + ch["net_rev_usd"] * fx
    ch["Channel"] = ch["platform"].map(CHANNEL_LABELS).fillna(ch["platform"])
    ch["Channel Type"] = ch["platform"].map(lambda p: "paid" if p in PAID_PLATFORMS else "owned")
    ch["ROAS_num"] = ch.apply(
        lambda r: (r["Net Revenue (PKR)"] / r["Spend (PKR)"]) if r["Spend (PKR)"] > 0 else None,
        axis=1,
    )
    ch["CPA_num"] = ch.apply(
        lambda r: (r["Spend (PKR)"] / r["clean_conversions"])
        if (r["Spend (PKR)"] > 0 and r["clean_conversions"] > 0)
        else None,
        axis=1,
    )
    ch["ROAS"] = ch["ROAS_num"].map(lambda v: f"{v:.1f}x" if pd.notna(v) else "N/A")
    ch["CPA"] = ch["CPA_num"].map(lambda v: f"PKR {v:,.0f}" if pd.notna(v) else "N/A")
    ch = ch.sort_values("Net Revenue (PKR)", ascending=False).reset_index(drop=True)

    # Weekly trend (Monday-start weeks)
    tmp = rec.copy()
    tmp["date_dt"] = pd.to_datetime(tmp["date"])
    tmp["week_start"] = (tmp["date_dt"] - pd.to_timedelta(tmp["date_dt"].dt.weekday, unit="D")).dt.date
    wk = tmp.groupby("week_start", as_index=False).agg(
        spend_pkr=("spend_pkr", "sum"),
        spend_usd=("spend_usd", "sum"),
        net_rev_pkr=("net_revenue_pkr", "sum"),
        net_rev_usd=("net_revenue_usd", "sum"),
        clean_conversions=("clean_conversions", "sum"),
    )
    wk["Spend"] = wk["spend_pkr"] + wk["spend_usd"] * fx
    wk["Net Revenue"] = wk["net_rev_pkr"] + wk["net_rev_usd"] * fx
    wk["ROAS"] = wk["Net Revenue"] / wk["Spend"]
    wk = wk.sort_values("week_start").reset_index(drop=True)

    return {
        "fx": fx,
        "date_min": str(rec["date"].min()),
        "date_max": str(rec["date"].max()),
        "spend_pkr": spend_pkr,
        "spend_usd": spend_usd,
        "total_spend_eq": total_spend_eq,
        "gross_pkr": gross_pkr,
        "gross_usd": gross_usd,
        "refund_pkr": refund_pkr,
        "refund_usd": refund_usd,
        "total_refund_eq": total_refund_eq,
        "net_pkr": net_pkr,
        "net_usd": net_usd,
        "total_net_eq": total_net_eq,
        "clean_conversions": clean_conversions,
        "orders_placed": orders_placed,
        "orders_refunded": orders_refunded,
        "blended_roas": blended_roas,
        "true_cpa": true_cpa,
        "channel_df": ch,
        "weekly_df": wk,
    }


def _fmt_money(pkr_val: float, currency_mode: str, fx: float, usd_decimals: int = 0) -> str:
    """Format monetary values cleanly in PKR or USD equivalent."""
    if currency_mode == "USD":
        usd = pkr_val / fx
        return f"${usd:,.{usd_decimals}f}"
    return f"PKR {pkr_val:,.0f}"


def _inject_liquid_glass_css(dark_mode: bool) -> None:
    """Inject Apple Liquid Glass styling into the Streamlit page."""
    if dark_mode:
        bg_css = """
            radial-gradient(620px circle at 6% 4%, rgba(13, 148, 136, 0.24), transparent 58%),
            radial-gradient(680px circle at 96% 24%, rgba(30, 58, 138, 0.28), transparent 60%),
            radial-gradient(500px circle at 40% 98%, rgba(217, 119, 6, 0.14), transparent 58%),
            #060911
        """
        text_primary = "#F8FAFC"
        text_secondary = "#CBD5E1"
        text_muted = "#94A3B8"
        glass_bg = "rgba(255, 255, 255, 0.055)"
        glass_border = "rgba(255, 255, 255, 0.13)"
        glass_rim = "inset 0 1px 0 0 rgba(255,255,255,0.24), inset 1px 0 0 0 rgba(255,255,255,0.10)"
        glass_shadow = "0 20px 44px -16px rgba(0,0,0,0.62), 0 4px 14px -4px rgba(0,0,0,0.36)"
        pill_bg = "rgba(255, 255, 255, 0.07)"
        badge_teal_bg = "rgba(20, 184, 166, 0.16)"
        badge_teal_fg = "#2DD4BF"
        badge_indigo_bg = "rgba(99, 102, 241, 0.18)"
        badge_indigo_fg = "#A5B4FC"
        teal_accent = "#2DD4BF"
    else:
        bg_css = """
            radial-gradient(620px circle at 6% 4%, rgba(20, 184, 166, 0.15), transparent 58%),
            radial-gradient(680px circle at 96% 24%, rgba(59, 130, 246, 0.16), transparent 60%),
            radial-gradient(500px circle at 40% 98%, rgba(245, 158, 11, 0.10), transparent 58%),
            #EEF2F6
        """
        text_primary = "#0F172A"
        text_secondary = "#334155"
        text_muted = "#475569"
        glass_bg = "rgba(255, 255, 255, 0.65)"
        glass_border = "rgba(15, 23, 42, 0.10)"
        glass_rim = "inset 0 1px 0 0 rgba(255,255,255,0.92), inset 1px 0 0 0 rgba(255,255,255,0.65)"
        glass_shadow = "0 18px 40px -16px rgba(15,23,42,0.12), 0 4px 12px -4px rgba(15,23,42,0.06)"
        pill_bg = "rgba(15, 23, 42, 0.06)"
        badge_teal_bg = "rgba(13, 148, 136, 0.12)"
        badge_teal_fg = "#0F766E"
        badge_indigo_bg = "rgba(79, 70, 229, 0.10)"
        badge_indigo_fg = "#4338CA"
        teal_accent = "#0D9488"

    st.markdown(
        f"""
        <style>
        .stApp {{
            background: {bg_css};
            color: {text_primary};
            font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", "Segoe UI", Roboto, sans-serif;
        }}
        [data-testid="stHeader"] {{ background: transparent; }}
        .block-container {{
            padding-top: 1.1rem;
            padding-bottom: 1.2rem;
            max-width: 1320px;
        }}
        .glass-panel {{
            background: {glass_bg};
            backdrop-filter: blur(28px) saturate(190%);
            -webkit-backdrop-filter: blur(28px) saturate(190%);
            border: 1px solid {glass_border};
            box-shadow: {glass_rim}, {glass_shadow};
            border-radius: 20px;
            padding: 16px 20px;
            margin-bottom: 14px;
        }}
        .header-wrap {{
            display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px;
        }}
        .brand-row {{ display: flex; align-items: center; gap: 12px; }}
        .brand-icon {{
            width: 42px; height: 42px; border-radius: 13px;
            background: linear-gradient(135deg, rgba(20,184,166,0.25), rgba(99,102,241,0.22));
            border: 1px solid rgba(255,255,255,0.22);
            display: grid; place-items: center;
        }}
        .brand-title {{ margin: 0; font-size: 1.32rem; font-weight: 700; letter-spacing: -0.02em; color: {text_primary}; }}
        .brand-sub {{ margin: 2px 0 0; font-size: 0.82rem; color: {text_secondary}; font-weight: 500; }}
        .meta-pills {{ display: flex; flex-wrap: wrap; gap: 6px; }}
        .meta-pill {{
            display: inline-flex; align-items: center; gap: 6px;
            padding: 5px 11px; border-radius: 999px;
            background: {pill_bg}; border: 1px solid {glass_border};
            font-size: 0.74rem; font-weight: 600; color: {text_secondary};
            font-variant-numeric: tabular-nums;
        }}
        .meta-dot {{
            width: 6px; height: 6px; border-radius: 50%;
            background: #2DD4BF; box-shadow: 0 0 8px #2DD4BF;
        }}
        .context-banner {{
            border-left: 3px solid {teal_accent};
            border-radius: 16px;
            padding: 12px 16px;
            font-size: 0.84rem;
            color: {text_secondary};
            line-height: 1.45;
        }}
        .context-banner strong {{ color: {text_primary}; }}
        .kpi-card {{
            height: 100%;
            display: flex; flex-direction: column; justify-content: space-between; gap: 8px;
            padding: 16px 18px;
        }}
        .kpi-top {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; }}
        .kpi-label {{
            font-size: 0.71rem; font-weight: 700; text-transform: uppercase;
            letter-spacing: 0.06em; color: {text_muted};
        }}
        .kpi-badge {{
            font-size: 0.69rem; font-weight: 650; padding: 3px 9px; border-radius: 999px;
            font-variant-numeric: tabular-nums;
        }}
        .badge-teal {{ background: {badge_teal_bg}; color: {badge_teal_fg}; }}
        .badge-indigo {{ background: {badge_indigo_bg}; color: {badge_indigo_fg}; }}
        .kpi-value {{
            font-size: 1.82rem; font-weight: 750; letter-spacing: -0.03em;
            color: {text_primary}; font-variant-numeric: tabular-nums; line-height: 1.15;
        }}
        .accent-bar {{ height: 3px; width: 38px; border-radius: 999px; margin-top: 4px; }}
        .bar-teal {{ background: linear-gradient(90deg, #14B8A6, #2DD4BF); box-shadow: 0 0 10px rgba(20,184,166,0.4); }}
        .bar-indigo {{ background: linear-gradient(90deg, #6366F1, #94A3B8); box-shadow: 0 0 10px rgba(99,102,241,0.35); }}
        .kpi-caption {{ font-size: 0.76rem; color: {text_secondary}; line-height: 1.38; }}
        .module-title {{ font-size: 1.0rem; font-weight: 700; color: {text_primary}; margin: 0; }}
        .module-sub {{ font-size: 0.76rem; color: {text_muted}; margin: 2px 0 8px; }}
        .gov-pill {{
            display: inline-flex; align-items: center; gap: 6px;
            padding: 5px 11px; border-radius: 999px;
            background: {pill_bg}; border: 1px solid {glass_border};
            font-size: 0.74rem; color: {text_secondary}; margin-right: 6px; margin-bottom: 6px;
        }}
        .bridge-pill {{
            padding: 9px 13px; border-radius: 13px;
            background: {pill_bg}; border: 1px solid {glass_border};
            font-size: 0.76rem; color: {text_secondary}; font-variant-numeric: tabular-nums;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_dashboard() -> None:
    """Render the single-page Liquid Glass executive marketing KPI dashboard."""
    st.set_page_config(
        page_title="Noor Atelier — Q1 2025 Marketing Performance",
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    data = load_verified_data(DATA_DIR)
    qa_df: pd.DataFrame = data["qa"]

    # Step 0 Gate Check
    failed_checks = qa_df[qa_df["status"] == "FAIL"]
    if not failed_checks.empty:
        st.error("Gate check failed: required data reconciliation checks did not pass. Resolve QA failures before viewing metrics.")
        st.dataframe(failed_checks[["check_name", "status", "actual", "expected"]], use_container_width=True)
        st.stop()

    kpis = compute_dashboard_kpis(data["rec"])
    fx = kpis["fx"]

    # Top-right compact interactive controls
    hdr_left, hdr_ctrl1, hdr_ctrl2 = st.columns([3.4, 0.85, 0.85])
    with hdr_ctrl1:
        currency_mode = st.segmented_control("Currency", ["PKR", "USD"], default="PKR", label_visibility="collapsed") or "PKR"
    with hdr_ctrl2:
        theme_choice = st.segmented_control("Theme", ["Dark", "Light"], default="Dark", label_visibility="collapsed") or "Dark"

    dark_mode = theme_choice == "Dark"
    _inject_liquid_glass_css(dark_mode)

    text_color = "#CBD5E1" if dark_mode else "#334155"
    grid_color = "rgba(255,255,255,0.08)" if dark_mode else "rgba(15,23,42,0.08)"
    rev_color = "#2DD4BF" if dark_mode else "#0F766E"
    spend_color = "#64748B" if dark_mode else "#475569"
    roas_color = "#FB923C" if dark_mode else "#EA580C"

    with hdr_left:
        st.markdown(
            f"""
            <div class="glass-panel header-wrap">
                <div class="brand-row">
                    <div class="brand-icon">
                        <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
                            <path d="M12 2.5L21.5 12L12 21.5L2.5 12L12 2.5Z" stroke="#2DD4BF" stroke-width="1.8"/>
                            <path d="M12 6.5L17.5 12L12 17.5L6.5 12L12 6.5Z" fill="#2DD4BF" fill-opacity="0.28" stroke="#818CF8" stroke-width="1.4"/>
                            <circle cx="12" cy="12" r="2.2" fill="#2DD4BF"/>
                        </svg>
                    </div>
                    <div>
                        <h1 class="brand-title">Noor Atelier</h1>
                        <p class="brand-sub">Q1 2025 Marketing Performance</p>
                    </div>
                </div>
                <div class="meta-pills">
                    <span class="meta-pill"><span class="meta-dot"></span>{kpis['date_min']} &rarr; {kpis['date_max']}</span>
                    <span class="meta-pill">PKT (UTC+5)</span>
                    <span class="meta-pill">FX: {fx:.2f} PKR/USD</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown(
        '<div class="glass-panel context-banner">'
        '<strong>ROAS Context:</strong> Blended ROAS (<strong>3.6x</strong>) compares total net store revenue across all channels '
        '(after refunds) to clean ad spend. Platform dashboards report higher ad-only ROAS (Google <strong>3.9x</strong>, Meta <strong>3.1x</strong>) '
        'because they use self-attributed sales before store refunds.'
        "</div>",
        unsafe_allow_html=True,
    )

    # Bento KPI Row
    c1, c2, c3, c4 = st.columns(4)
    cpa_dec = 2 if currency_mode == "USD" else 0
    with c1:
        st.markdown(
            f"""
            <div class="glass-panel kpi-card">
                <div class="kpi-top">
                    <span class="kpi-label">Blended ROAS</span>
                    <span class="kpi-badge badge-teal">Clean vs 3.56x Raw</span>
                </div>
                <div>
                    <div class="kpi-value">{kpis['blended_roas']:.1f}x</div>
                    <div class="accent-bar bar-teal"></div>
                </div>
                <div class="kpi-caption">Every 1 PKR spent returned {kpis['blended_roas']:.2f} PKR in net store sales.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f"""
            <div class="glass-panel kpi-card">
                <div class="kpi-top">
                    <span class="kpi-label">True CPA</span>
                    <span class="kpi-badge badge-indigo">{kpis['clean_conversions']:,} Orders</span>
                </div>
                <div>
                    <div class="kpi-value">{_fmt_money(kpis['true_cpa'], currency_mode, fx, cpa_dec)}</div>
                    <div class="accent-bar bar-indigo"></div>
                </div>
                <div class="kpi-caption">Average ad cost per non-refunded order ({kpis['clean_conversions']:,} orders).</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f"""
            <div class="glass-panel kpi-card">
                <div class="kpi-top">
                    <span class="kpi-label">Total Clean Spend</span>
                    <span class="kpi-badge badge-indigo">-136 Dupes</span>
                </div>
                <div>
                    <div class="kpi-value">{_fmt_money(kpis['total_spend_eq'], currency_mode, fx, 0)}</div>
                    <div class="accent-bar bar-indigo"></div>
                </div>
                <div class="kpi-caption">PKR {kpis['spend_pkr']:,.0f} + USD {kpis['spend_usd']:,.2f} (136 duplicate ad rows removed).</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            f"""
            <div class="glass-panel kpi-card">
                <div class="kpi-top">
                    <span class="kpi-label">Net Revenue</span>
                    <span class="kpi-badge badge-teal">After Refunds</span>
                </div>
                <div>
                    <div class="kpi-value">{_fmt_money(kpis['total_net_eq'], currency_mode, fx, 0)}</div>
                    <div class="accent-bar bar-teal"></div>
                </div>
                <div class="kpi-caption">PKR {kpis['net_pkr']:,.0f} + USD {kpis['net_usd']:,.2f} after PKR {kpis['total_refund_eq']:,.0f} refunds.</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # Main 2-column grid
    left_col, right_col = st.columns([1.06, 1.14])

    with left_col:
        st.markdown('<div class="glass-panel">', unsafe_allow_html=True)
        h_l, f_l = st.columns([1.2, 1.3])
        with h_l:
            st.markdown('<p class="module-title">Channel Breakdown</p><p class="module-sub">Net Revenue vs. Clean Ad Spend</p>', unsafe_allow_html=True)
        with f_l:
            ch_filter = st.segmented_control(
                "Filter",
                ["All (7)", "Paid (2)", "Owned (5)"],
                default="All (7)",
                label_visibility="collapsed",
            ) or "All (7)"

        ch_df = kpis["channel_df"].copy()
        if ch_filter == "Paid (2)":
            ch_df = ch_df[ch_df["Channel Type"] == "paid"].reset_index(drop=True)
        elif ch_filter == "Owned (5)":
            ch_df = ch_df[ch_df["Channel Type"] == "owned"].reset_index(drop=True)

        scale = fx if currency_mode == "USD" else 1.0
        unit_label = "USD" if currency_mode == "USD" else "PKR Equivalent"

        fig_ch = go.Figure()
        fig_ch.add_trace(
            go.Bar(
                y=ch_df["Channel"],
                x=ch_df["Net Revenue (PKR)"] / scale,
                name="Net Revenue",
                orientation="h",
                marker_color=rev_color,
            )
        )
        fig_ch.add_trace(
            go.Bar(
                y=ch_df["Channel"],
                x=ch_df["Spend (PKR)"] / scale,
                name="Ad Spend",
                orientation="h",
                marker_color=spend_color,
            )
        )
        fig_ch.update_layout(
            barmode="group",
            height=240,
            margin=dict(l=8, r=10, t=8, b=8),
            yaxis=dict(autorange="reversed", title="", tickfont=dict(color=text_color)),
            xaxis=dict(title=unit_label, tickformat=",.0s", gridcolor=grid_color, tickfont=dict(color=text_color), title_font=dict(color=text_color)),
            legend=dict(orientation="h", y=1.14, x=0, font=dict(color=text_color)),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_ch, use_container_width=True)

        display_ch = pd.DataFrame(
            {
                "Channel": ch_df["Channel"],
                "Spend": ch_df["Spend (PKR)"].map(lambda x: _fmt_money(x, currency_mode, fx, 0) if x > 0 else "—"),
                "Net Revenue": ch_df["Net Revenue (PKR)"].map(lambda x: _fmt_money(x, currency_mode, fx, 0)),
                "Orders": ch_df["clean_conversions"].map(lambda x: f"{x:,}"),
                "ROAS": ch_df["ROAS"],
                "CPA": ch_df["CPA_num"].map(lambda x: _fmt_money(x, currency_mode, fx, cpa_dec) if pd.notna(x) else "N/A"),
            }
        )
        st.dataframe(display_ch, use_container_width=True, hide_index=True, height=275)
        st.markdown("</div>", unsafe_allow_html=True)

    with right_col:
        st.markdown('<div class="glass-panel">', unsafe_allow_html=True)
        st.markdown(
            '<p class="module-title">Weekly Trend</p>'
            '<p class="module-sub">14 Monday-start weeks: Spend, Net Revenue &amp; Blended ROAS (0x–5x)</p>',
            unsafe_allow_html=True,
        )
        wk_df = kpis["weekly_df"].copy()

        fig_wk = make_subplots(specs=[[{"secondary_y": True}]])
        fig_wk.add_trace(
            go.Bar(
                x=wk_df["week_start"].astype(str),
                y=wk_df["Spend"] / scale,
                name="Weekly Spend",
                marker_color=spend_color,
                opacity=0.88,
            ),
            secondary_y=False,
        )
        fig_wk.add_trace(
            go.Bar(
                x=wk_df["week_start"].astype(str),
                y=wk_df["Net Revenue"] / scale,
                name="Weekly Net Revenue",
                marker_color=rev_color,
                opacity=0.92,
            ),
            secondary_y=False,
        )
        fig_wk.add_trace(
            go.Scatter(
                x=wk_df["week_start"].astype(str),
                y=wk_df["ROAS"],
                name="Blended ROAS",
                mode="lines+markers",
                line=dict(color=roas_color, width=2.8, shape="spline"),
                marker=dict(size=7, color=roas_color),
            ),
            secondary_y=True,
        )
        fig_wk.update_layout(
            barmode="group",
            height=485,
            margin=dict(l=8, r=8, t=22, b=30),
            legend=dict(orientation="h", y=1.08, x=0, font=dict(color=text_color)),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            xaxis=dict(title="Week Starting (Monday)", tickangle=-35, tickfont=dict(color=text_color), title_font=dict(color=text_color)),
        )
        fig_wk.update_yaxes(title_text=unit_label, tickformat=",.0s", gridcolor=grid_color, tickfont=dict(color=text_color), title_font=dict(color=text_color), secondary_y=False)
        fig_wk.update_yaxes(title_text="Blended ROAS (x)", range=[0, 5.2], ticksuffix="x", showgrid=False, tickfont=dict(color=roas_color), title_font=dict(color=roas_color), secondary_y=True)
        st.plotly_chart(fig_wk, use_container_width=True)
        st.markdown("</div>", unsafe_allow_html=True)

    # Governance & Bridge Footer Dock
    warn_count = int((qa_df["status"] == "WARN").sum())
    pass_count = int((qa_df["status"] == "PASS").sum())
    raw_cpa = _fmt_money(1379.35, currency_mode, fx, cpa_dec)
    clean_cpa = _fmt_money(kpis["true_cpa"], currency_mode, fx, cpa_dec)
    dupes_str = _fmt_money(888559.49, currency_mode, fx, 0)
    refunds_str = _fmt_money(kpis["total_refund_eq"], currency_mode, fx, 0)

    st.markdown(
        f"""
        <div class="glass-panel">
            <div>
                <span class="gov-pill"><strong>Sources:</strong> Google Ads, Meta Ads, &amp; Shopify/CRM Leads (reconciled Q1 2025)</span>
                <span class="gov-pill"><strong>Last Refresh:</strong> {data['last_refresh']}</span>
                <span class="gov-pill"><strong>QA Gate:</strong> <span style="color:#34D399; font-weight:700;">{pass_count} PASS</span> &middot; <span style="color:#FBBF24; font-weight:700;">{warn_count} WARN</span> (ID 17845120302 collision disambiguated)</span>
            </div>
            <div class="bridge-pill">
                <strong>Quality Bridge:</strong>
                Raw (3.56x ROAS &middot; {raw_cpa} CPA) &rarr;
                <strong style="color:{rev_color};">Clean (3.62x ROAS &middot; {clean_cpa} CPA)</strong>
                after removing 136 duplicate Meta ad rows ({dupes_str}) and {refunds_str} in refunds.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    render_dashboard()
