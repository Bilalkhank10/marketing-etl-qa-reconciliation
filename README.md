# Automated Marketing ETL, QA Reconciliation & Executive Dashboard

> **Portfolio Demonstration using Synthetic/Public Data** — All brand names (*Noor Atelier*), ad accounts, and transaction exports in this repository are synthetic data created to demonstrate production-grade marketing analytics, automated data QA, and executive reporting workflows.

## Executive Dashboard Preview

![Noor Atelier — Q1 2025 Marketing Performance (Liquid Glass Dashboard)](outputs/dashboard_snapshot.png)

---

## Business Impact: Why Raw Exports Mislead Budget Decisions

Marketing teams pulling weekly CSVs from **Google Ads**, **Meta Ads**, and **Shopify / CRM** routinely make budget calls on distorted numbers. On this Q1 2025 dataset (`2025-01-01` to `2025-03-31`, `PKT UTC+5`, FX `278.50 PKR/USD`), running raw exports without automated reconciliation introduced **PKR 888,559** in duplicated Meta ad spend, **PKR 2,652,683** in unnetted store refunds, and **100** rows of colliding Google Campaign IDs.

| Scope | Metric | Before (Raw Naive) | After (Clean Reconciled) | Variance | % Change | Root Cause Resolved |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| **Blended Total** | **Spend (PKR Equiv)** | `PKR 10,055,480` | `PKR 9,166,920` | `-PKR 888,559` | `-8.84%` | `136` duplicate Meta ad rows removed |
| **Blended Total** | **Net Revenue (PKR Equiv)** | `PKR 35,833,534` | `PKR 33,180,852` | `-PKR 2,652,683` | `-7.40%` | `466` full + `209` partial refunds netted |
| **Blended Total** | **Orders (Conversions)** | `7,290` | `6,824` | `-466` | `-6.39%` | Fully refunded orders excluded |
| **Blended Total** | **Blended ROAS** | `3.56x` | **`3.62x` (`3.6x`)** | `+0.06x` | `+1.57%` | Net revenue / deduplicated ad spend |
| **Blended Total** | **True CPA (PKR Equiv)** | `PKR 1,379` | **`PKR 1,343`** | `-PKR 36` | `-2.61%` | Clean ad spend / non-refunded orders |
| **Meta Ads** | **ROAS / CPA** | `2.11x` / `PKR 2,255` | **`2.27x` (`2.3x`)** / **`PKR 2,069`** | `+0.16x` / `-PKR 186` | `+7.63%` / `-8.23%` | `14.35%` duplicate Meta spend removed |
| **Google Ads** | **ROAS / CPA** | `3.31x` / `PKR 1,555` | **`3.09x` (`3.1x`)** / **`PKR 1,657`** | `-0.22x` / `+PKR 102` | `-6.68%` / `+6.56%` | Store refunds netted from gross revenue |

---

## Automated Data QA Gate (5 Core Checks + 3 Integrity Checks)

Before any dashboard renders, [`scripts/qa_checks.py`](scripts/qa_checks.py) enforces automated assertions and logs every row action to [`outputs/cleaning_log.csv`](outputs/cleaning_log.csv) (`5,078` logged actions):

| # | Automated QA Check | Status | Verified Result |
| --- | --- | --- | --- |
| 1 | **Row Count Tie-Out** | **PASS** | `google_ads: 646=646+0`; `meta_ads: 964=828+136`; `shopify_crm: 8,860=8,860+0` |
| 2 | **Zero Duplicate Keys** | **WARN** | `0` duplicate keys remain (`100` Google rows sharing `Campaign ID 17845120302` disambiguated cleanly) |
| 3 | **Required-Field Null Check** | **PASS** | `0` nulls in required spend/revenue/ID fields (`1,570` CRM leads logged & tracked separately) |
| 4 | **Reporting Window & Future-Date Check** | **PASS** | `100%` of normalized dates fall within `2025-01-01` to `2025-03-31` (`0` out-of-window, `0` future) |
| 5 | **Spend & Revenue Bridge Tie-Out** | **PASS** | `PKR` & `USD` bridges match reconciled output within `±0.01` (`0.00` variance) |

*(Bonus checks #6–#8 for negative values, currency separation, and join coverage—`62.5%` campaign-matched, `71.8%` platform-matched—all **PASS**.)*

---

## Executive & Sales Assets

- **Interactive Liquid Glass Dashboard:** [`scripts/app.py`](scripts/app.py) (`streamlit run scripts/app.py`)
- **Static HTML & PNG Backups:** [`outputs/dashboard.html`](outputs/dashboard.html) | [`outputs/dashboard_snapshot.png`](outputs/dashboard_snapshot.png)
- **1-Page Executive Findings Memo:** [`outputs/memo.pdf`](outputs/memo.pdf) | [`outputs/memo.md`](outputs/memo.md)
- **Metric Dictionary & Verification Report:** [`outputs/metric_dictionary.md`](outputs/metric_dictionary.md) | [`outputs/verification_report.md`](outputs/verification_report.md)
- **6-Slide Case Study Deck:** [`docs/case_study_6_slides.pdf`](docs/case_study_6_slides.pdf) *(source: [`docs/case_study_6_slides.html`](docs/case_study_6_slides.html))*
- **1-Page Paid Pilot Service Deck:** [`docs/pilot_service_deck_1_page.pdf`](docs/pilot_service_deck_1_page.pdf) *(source: [`docs/pilot_service_deck_1_page.html`](docs/pilot_service_deck_1_page.html))*
- **Loom Walkthrough Script:** [`docs/loom_walkthrough_script.md`](docs/loom_walkthrough_script.md)

---

## Repository Structure

```text
├── data/                        # Raw CSV exports (Google Ads, Meta Ads, Shopify/CRM)
├── scripts/
│   ├── etl_pipeline.py          # Repeatable cleaning, attribution & reconciliation CLI
│   ├── qa_checks.py             # Modular PASS/WARN/FAIL data quality assertions
│   └── app.py                   # Single-page Liquid Glass Streamlit executive dashboard
├── outputs/                     # Reconciled CSVs, audit logs, KPI dictionary, dashboard & memo
├── docs/                        # Case study PDF, 1-page pilot deck, Loom script & guides
├── .gitignore
└── README.md
```

---

## How to Run the Pipeline & Dashboard

```bash
# 1. Run synthetic ground-truth verification test + full ETL & QA pipeline
python scripts/etl_pipeline.py --run-sample-test

# 2. Launch the Liquid Glass Streamlit dashboard
streamlit run scripts/app.py
```

Detailed column mappings, attribution logic, and refresh instructions are documented in [`docs/etl_methodology.md`](docs/etl_methodology.md) and [`docs/dashboard_guide.md`](docs/dashboard_guide.md).
