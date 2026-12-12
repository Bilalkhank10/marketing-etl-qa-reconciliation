# Executive Marketing Dashboard — User Guide

> *Portfolio Demonstration using Synthetic/Public Data*

## How to Run the Interactive Dashboard
From the repository root (`create-messy-marketing-dataset/`):

```bash
streamlit run scripts/app.py
```

Static backups are also available in `./outputs/`:
- [`outputs/dashboard_snapshot.png`](../outputs/dashboard_snapshot.png): One-page Dark Liquid Glass PNG snapshot
- [`outputs/dashboard.html`](../outputs/dashboard.html): Standalone interactive HTML backup (works offline)

## Data Sources
The dashboard reads verified pipeline outputs in `./outputs/`:
1. `qa_results.csv`: Automated QA gate checks (`PASS` / `WARN` / `FAIL`). The app blocks rendering if any required check fails.
2. `cleaned_reconciled_output.csv`: Reconciled daily campaign-level dataset (`date`, `platform`, `campaign_key`, native `PKR`/`USD` spend and revenue, `clean_conversions`, `leads_count`).
3. `before_after_quality_table.csv`: Raw vs. clean metrics comparison.

## Refresh Steps
1. Place updated raw exports in `./data/` (`google_ads_export.csv`, `meta_ads_export.csv`, `shopify_or_crm_leads.csv`).
2. Re-run the ETL and QA pipeline from the repository root:
   ```bash
   python scripts/etl_pipeline.py --run-sample-test
   ```
3. Confirm `outputs/qa_results.csv` shows zero `FAIL` statuses.
4. Refresh the Streamlit browser tab (or re-run `streamlit run scripts/app.py`).
