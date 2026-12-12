# Dashboard & Memo Verification Report

**Verified Timestamp:** 2026-12-12  
**Source Data:** `outputs/cleaned_reconciled_output.csv`, `outputs/before_after_quality_table.csv`, `outputs/qa_results.csv`

## 1. Independent KPI Recomputation vs. Dashboard

| KPI | Dashboard Value | Recomputed Value | Match (Y/N) |
| --- | --- | --- | --- |
| Blended ROAS (1-dec) | 3.6x | 3.6x | Y |
| Blended ROAS (2-dec) | 3.62x | 3.62x | Y |
| True CPA (PKR Equiv) | PKR 1,343 | PKR 1,343 | Y |
| Total Spend (PKR Equiv) | PKR 9,166,920 | PKR 9,166,920 | Y |
| Total Spend (Native PKR) | PKR 3,889,582.17 | PKR 3,889,582.17 | Y |
| Total Spend (Native USD) | USD 18,949.15 | USD 18,949.15 | Y |
| Net Revenue (PKR Equiv) | PKR 33,180,852 | PKR 33,180,852 | Y |
| Net Revenue (Native PKR) | PKR 29,630,572.59 | PKR 29,630,572.59 | Y |
| Net Revenue (Native USD) | USD 12,747.86 | USD 12,747.86 | Y |
| Clean Conversions (Orders) | 6,824 | 6,824 | Y |
| Google Ads ROAS | 3.1x | 3.1x | Y |
| Meta Ads ROAS | 2.3x | 2.3x | Y |

## 2. Net Revenue = Gross Clean Revenue − Refunds Check
- **PKR:** `29,630,572.59` (`32,104,500.00` gross − `2,473,927.41` refunds) == `29,630,572.59` (`net_revenue_pkr`) — **PASS**
- **USD:** `12,747.86` (`13,389.71` gross − `641.85` refunds) == `12,747.86` (`net_revenue_usd`) — **PASS**

## 3. Executive Memo Consistency & Word-Count Check
- **Word count:** `438` words (limit: `450` words) — **PASS**
- **Cross-document numeric consistency:** `0` mismatches found across `memo.md`, `app.py`, `dashboard_snapshot.png`, `dashboard.html`, `before_after_quality_table.csv`, and `cleaned_reconciled_output.csv`.

## 4. Streamlit Headless Boot Verification
- Command: `python -m streamlit run scripts/app.py --server.headless true --server.port 8601`
- Health check (`/_stcore/health`): **HTTP 200 (`ok`)** — **PASS**
