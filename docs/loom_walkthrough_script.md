# 2.5–3 Minute Loom Walkthrough Script

> **Portfolio Demonstration using Synthetic/Public Data** — Keep the spoken delivery calm, conversational, and around 135–145 words per minute (~405 spoken words = ~2 min 50 sec). Zero technical jargon.

---

### 0:00–0:30 — Hook & Pain (The Monday Morning CSV Nightmare)
`[SCREEN CUE: Start with the 3 raw CSV files open side-by-side—Google Ads, Meta Ads, and Shopify/CRM—showing mixed date formats and messy columns.]`

If your team spends every Monday morning downloading CSVs from Meta, Google Ads, and Shopify just to stitch together a client report, you already know the real problem isn't the hours wasted—it's that those numbers quietly lie to you.

Look at this Q1 sample dataset for an ecommerce brand. If you sum the raw exports as-is, Meta ad spend looks 14% higher than reality, and store revenue is inflated by over 2.6 million PKR in unsubtracted refunds. One wrong spreadsheet merge and you end up cutting a winning campaign or scaling a loser.

---

### 0:30–1:30 — The Proof (Messy Exports → Automated QA → Discrepancy Table)
`[SCREEN CUE: Switch to outputs/cleaning_log.csv and outputs/qa_results.csv, highlighting the 5 core PASS/WARN gates.]`

Instead of manual copy-pasting, we pass those three messy exports through an automated reconciliation workflow with five built-in quality gates before a single number reaches the client.

Here is what those checks caught automatically:
First, 136 duplicate Meta Ads rows—worth 888,559 PKR—were double-counting spend.
Second, 675 refunded orders—worth 2.65 million PKR—were sitting inside gross sales, distorting real order profitability.
Third, 50 Meta campaign IDs were broken by spreadsheet rounding, and 100 Google Ads rows had two different campaigns sharing the exact same ID.
Fourth, dates jumped between US, UK, and UTC formats mid-quarter.
And fifth, our financial tie-out check proved every single rupee and dollar reconciled to zero variance.

`[SCREEN CUE: Switch to outputs/before_after_quality_table.md showing Raw vs. Clean ROAS and CPA.]`

Look at the Before-versus-After impact: Meta's real ROAS actually moved from 2.1x up to 2.3x once duplicate spend was removed, while Google's dropped from 3.3x down to 3.1x after subtracting real refunds. Same business, completely different budget decision.

---

### 1:30–2:30 — The Outcome (1-Page Liquid Glass Dashboard & Executive Memo)
`[SCREEN CUE: Open outputs/dashboard.html (or live Streamlit app) in dark Liquid Glass view. Hover over the Weekly Trend bars and switch PKR/USD.]`

Once the checks pass, the founder or agency owner gets one clean view they can read in thirty seconds: 3.6x Blended ROAS, 1,343 PKR True CPA, 9.17 million PKR clean spend, and 33.18 million PKR net revenue across 6,824 verified orders—plus channel breakdowns and Monday-start weekly trends.

`[SCREEN CUE: Scroll to the Quality Bridge footer, then flash outputs/memo.pdf.]`

Alongside the dashboard, they get a one-page Executive Memo in plain English—highlighting exactly where money was leaking, pending cash-on-delivery orders to verify, and tracking gaps to fix next.

---

### 2:30–3:00 — Low-Friction CTA (5-Day Paid Pilot)
`[SCREEN CUE: Show docs/pilot_service_deck_1_page.pdf on screen.]`

If you want to eliminate Monday spreadsheet chaos on one client account or internal reporting workflow, I offer a fixed 5-Day Paid Pilot for $350 to $500. You send up to three raw exports under NDA, and in five days you get an automated reconciliation workflow, a full discrepancy log, a clean one-page dashboard, and a Loom handover—100% creditable if we expand to a full build. If that's useful, just reply and I'll send over five quick setup questions.
