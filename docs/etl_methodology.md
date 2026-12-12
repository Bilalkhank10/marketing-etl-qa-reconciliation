# Marketing ETL, Reconciliation, and QA Pipeline

> *Portfolio Demonstration using Synthetic/Public Data*

Repeatable pandas ETL pipeline that ingests messy Q1 2025 exports from Google Ads, Meta Ads, and Shopify/CRM Leads, applies deterministic cleaning and attribution rules, runs automated QA assertions, and produces reconciled outputs in `./outputs/`.

## Deliverables

- `etl_pipeline.py`: End-to-end runnable CLI pipeline (`pandas`) with raw source inspection, deterministic cleaning, attribution and reconciliation, automated QA checks, Before/After comparison, and a synthetic sample verification test (`--run-sample-test`).
- `qa_checks.py`: Modular QA checks returning structured `PASS` / `WARN` / `FAIL` results.
- `cleaned_reconciled_output.csv`: Daily campaign-level reconciled dataset (`(date, platform, campaign_key)` grain) with separate `PKR` and `USD` columns plus explicit FX-normalized `*_pkr_equiv` columns.
- `before_after_quality_table.csv` & `before_after_quality_table.md`: Naive (Raw) vs Clean metrics by platform and blended total.
- `cleaning_log.csv`: Row-level audit trail of every removed, deduplicated, refund-netted, disambiguated, or normalized record.
- `qa_results.csv`: Automated QA check results.

## How to Run

From the data directory (containing `google_ads_export.csv`, `meta_ads_export.csv`, and `shopify_or_crm_leads.csv`):

```bash
# Run synthetic ground-truth sample test + full production pipeline
python scripts/etl_pipeline.py --run-sample-test

# Run with custom paths, reporting window, or FX rate
python scripts/etl_pipeline.py \
  --google-ads data/google_ads_export.csv \
  --meta-ads data/meta_ads_export.csv \
  --shopify-crm data/shopify_or_crm_leads.csv \
  --output-dir outputs \
  --usd-to-pkr 278.50 \
  --start-date 2025-01-01 \
  --end-date 2025-03-31
```

The pipeline is **idempotent**: running it multiple times produces byte-for-byte identical CSV/Markdown outputs.

## Column Mapping

| Source File | Source Column | Standard Name | Notes / Ambiguity Resolution |
| --- | --- | --- | --- |
| `google_ads_export.csv` | `Day` | `date` | Mixed `MM/DD/YYYY` (Jan 1–Feb 14) and `DD/MM/YYYY` (Feb 15–Mar 31); parsed chronologically per campaign |
| `google_ads_export.csv` | `Campaign ID` | `campaign_id` / `campaign_id_resolved` | `17845120302` collides across `Search \| Non-Brand \| Lawn` and `Search \| Competitor`; disambiguated via `campaign_key` |
| `google_ads_export.csv` | `Campaign` | `campaign_name` | Mapped to `campaign_key` via `Final URL suffix` (or name fallback when suffix is blank) |
| `google_ads_export.csv` | `Currency code` | `currency` | `PKR` (570 rows) and `USD` (76 rows) kept in separate columns |
| `google_ads_export.csv` | `Impr.`, `Clicks`, `Cost` | `impressions`, `clicks`, `spend` | Parsed via `parse_currency_float` |
| `google_ads_export.csv` | `Conversions`, `Conv. value` | `platform_conversions`, `platform_conv_value` | Kept as platform-reported metrics (distinct from Shopify `net_revenue`) |
| `meta_ads_export.csv` | `Reporting starts` | `date` | Mixed `YYYY-MM-DD` (Jan–Feb) and `DD/MM/YYYY` (Mar); normalized to `date` |
| `meta_ads_export.csv` | `Account currency` | `currency` | `USD` (`act_1048223371`) and `PKR` (`act_1048229904`) kept in separate columns |
| `meta_ads_export.csv` | `Campaign ID`, `Ad set ID` | `campaign_id`, `ad_set_id` | 50 rows had Excel scientific truncation (`1.20211E+17`), recovered via `campaign_name` / `ad_set_name` |
| `meta_ads_export.csv` | `Campaign name`, `Ad set name` | `campaign_name`, `ad_set_name` | Aggregated from ad-set grain to campaign-day grain after deduplication |
| `meta_ads_export.csv` | `Impressions`, `Link clicks`, `Amount spent` | `impressions`, `clicks`, `spend` | Deduplicated on `(date, platform, campaign_id, ad_set_id)` keeping latest row (`136` duplicate rows removed) |
| `meta_ads_export.csv` | `Purchases`, `Purchases conversion value` | `platform_conversions`, `platform_conv_value` | Kept as platform-reported attribution metrics (distinct from Shopify `net_revenue`) |
| `shopify_or_crm_leads.csv` | `record_id`, `record_type` | `record_id`, `record_type` | `order` (`7,290`) and `lead` (`1,570`) split after cleaning |
| `shopify_or_crm_leads.csv` | `created_at` | `date` | ISO `+05:00`, UTC `+0000`, `MM/DD/YYYY HH:MM` (UTC), and `DD/MM/YYYY HH:MM` (PKT) normalized to `Asia/Karachi` (`UTC+5`) naive `date` |
| `shopify_or_crm_leads.csv` | `customer_email`, `city` | `customer_email`, `city` | Email trimmed/lowercased; city trimmed/title-cased |
| `shopify_or_crm_leads.csv` | `utm_source`, `utm_medium`, `utm_campaign`, `fbclid`, `gclid` | `platform`, `channel_group`, `campaign_key` | Standardized casing; `120211450000010003` mapped to `na_retarget_atc_30d` |
| `shopify_or_crm_leads.csv` | `total_price`, `refund_amount`, `financial_status` | `total_price`, `refund_amount`, `net_revenue` | `net_revenue = max(total_price - refund_amount, 0)`; leads excluded from revenue (logged) |

## Key Assumptions & Attribution Rules

1. **Timezone Standardization (`UTC+5`, Pakistan Standard Time):**
   - `shopify_or_crm_leads.csv` contains `+05:00` PKT timestamps, `+0000` UTC timestamps, and slash timestamps on CRM leads (`MM/DD/YYYY HH:MM` UTC before Feb 15; `DD/MM/YYYY HH:MM` PKT from Feb 15 onward). Converting all timestamps to `UTC+5` brings `2024-12-31 19:42:27 +0000` (`#NA1001`) and `12/31/2024 20:00` (`LD-4001`) into `2025-01-01`, aligning 100% of records inside `2025-01-01` to `2025-03-31`.
2. **Multi-Currency Handling:**
   - Ad exports and Shopify orders contain both `PKR` and `USD`. Native currencies are never mixed silently: `cleaned_reconciled_output.csv` and all reconciliation bridges keep `PKR` and `USD` in separate columns.
   - For cross-platform ROAS/CPA comparison in `before_after_quality_table.csv`, an explicit FX rate (`--usd-to-pkr`, default `278.50`) produces clearly labeled `*_pkr_equiv` rows.
3. **Attribution Rule:**
   - `google_ads`: `(utm_source in {'google', 'adwords'} AND utm_medium in {'cpc', 'paid_search'})` OR `(utm_source == '' AND gclid != '')`.
   - `meta_ads`: `(utm_source in {'facebook', 'fb', 'instagram', 'ig', 'meta'} AND utm_medium in {'paid_social', 'paid-social', 'paid social', 'cpc'})` OR `(utm_source == '' AND fbclid != '')`.
   - `non_ad_*`: `google / organic` (`organic_search`), `instagram / social` (`organic_social`), `klaviyo` / `email` (`email`), `whatsapp` (`whatsapp`), `referral` (`fashionblog.pk`, `influencer_zoya`).
   - `unattributed`: remaining direct/unknown orders (`724` orders).
4. **Pending COD Orders:**
   - All `267` `pending` orders (`PKR 1,235,100.00`) use `payment_gateway = COD` and represent placed Cash-on-Delivery orders awaiting courier settlement; they are retained in placed order revenue and documented here.
5. **CRM Leads (`1,570` rows):**
   - Leads have null `total_price` / `currency` (no transaction value in CRM). Per null-handling rules, they are never filled with `0` for revenue; they are excluded from revenue aggregation (logged in `cleaning_log.csv`) and reported separately via `leads_count` and `converted_leads_count`.

## Known Limitations

- **Google Ads `Campaign ID` Collision (`17845120302`):** `Search | Non-Brand | Lawn` (90 days) and `Search | Competitor` (50 days) share `Campaign ID = 17845120302` (`17845120307` is missing). The pipeline flags this collision (`WARN` in QA check #2) and disambiguates via `campaign_key` rather than dropping 50 days of real search spend.
- **Unmapped Campaign Orders (`9.3%` of orders):** Paid-platform orders with `gclid`/`fbclid` or `utm_source` present but empty `utm_campaign` are attributed at the platform level (`paid_platform_unmatched_campaign`) and cannot be tied to a specific daily campaign without click-ID lookup tables.
- **Static FX Assumption:** The PKR-equivalent blended view applies a single constant rate (`278.50 PKR/USD`) across Q1 2025 rather than daily historical FX rates.
