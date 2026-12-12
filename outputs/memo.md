# Q1 2025 Marketing Performance Executive Memo

**Period:** Jan 1 – Mar 31, 2025 | **Currency:** PKR Equivalent (USD @ `278.50`)

## 1. Headline
Noor Atelier generated **PKR 33,180,852** in clean net store revenue on **PKR 9,166,920** in verified ad spend in Q1 2025, delivering a **3.6x** Blended ROAS (Return on Ad Spend: total net sales divided by total ad spend) and a **PKR 1,343** True CPA (Cost Per Acquisition: ad spend per non-refunded order).

## 2. What Changed (Raw vs. Clean)
Removing duplicate Meta ad rows and subtracting refunds moved Blended ROAS from **3.56x** raw to **3.62x** (**3.6x**) clean and lowered True CPA from **PKR 1,379** raw to **PKR 1,343** clean. Google Ads ROAS moved from **3.31x** to **3.09x** (**3.1x**) and CPA from **PKR 1,555** to **PKR 1,657** after refund netting, while Meta Ads ROAS rose from **2.11x** to **2.27x** (**2.3x**) and CPA dropped from **PKR 2,255** to **PKR 2,069** once duplicate spend was cut.
- **Spend Bridge:** Raw `PKR 10,055,480` − Duplicates `PKR 888,559` − Tests/Errors `PKR 0` = **Clean `PKR 9,166,920`**.
- **Revenue Bridge:** Raw `PKR 35,833,534` − Duplicates `PKR 0` − Tests `PKR 0` − Refunds `PKR 2,652,683` = **Clean `PKR 33,180,852`**.

## 3. Where Data Was Leaking
1. **Refunds (`675` orders, `PKR 2,652,683`):** `466` full and `209` partial refunds reduced gross revenue by `7.4%` (`7,290` placed orders became `6,824` clean orders). Reporting gross sales overstates profitability.
2. **Duplicate Meta Rows (`136` rows, `PKR 888,559`):** `89` exact duplicates and `47` superseded March 1–7 rows inflated Meta spend by `14.35%`, hiding true Meta returns.
3. **Missing Tracking (`1,298` clean orders, `PKR 6,330,515`):** `687` orders (`PKR 3,362,769`) lacked attribution tags and `611` paid orders (`PKR 2,967,746`) lacked campaign tags, restricting campaign-level budget optimization.

## 4. What to Check Next
1. **Verify Pending COD Orders:** `267` pending Cash-on-Delivery orders (`PKR 1,235,100`) remain in net revenue. What percentage typically delivers versus returns unpaid?
2. **Fix Tracking & Campaign IDs:** Are `Search | Non-Brand | Lawn` and `Search | Competitor` intentionally sharing Google Campaign ID `17845120302`, and can tracking templates capture the `611` campaign-unmatched paid orders?
3. **Align Agency Pacing:** Platform dashboards report higher ad-only ROAS (`3.9x` Google, `3.1x` Meta) than Shopify (`3.1x`, `2.3x`). Should pacing use store-verified net ROAS?

## 5. Known Data Limitations
- Attribution uses UTM parameters and click-ID fallback; multi-touch journeys are not modeled.
- Dates use `UTC+5` (`PKT`); `USD` (`USD 18,949.15` spend; `USD 12,747.86` net revenue) uses static `278.50`.
- QA Check #2 flagged a **WARN** for `100` Google rows sharing `Campaign ID 17845120302` across two campaigns (disambiguated by campaign name). `1,570` CRM leads (`140` converted) lack revenue and are excluded from revenue metrics.
