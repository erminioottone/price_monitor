# Price Monitor

Monitors prices via GitHub Actions — runs daily and sends an email report only when a price drops.

Goal: track warm / waterproof technical mountain jackets for winter in Toulouse (mild, wet winters, roughly 0–12 °C), plus existing freediving gear.

## Currently monitored

| Product | Brand | URL | Currency | Warmth | Waterproofing |
|---------|-------|-----|----------|--------|----------------|
| Microlight Shield Waterproof Down Jacket | Rab | https://rab.equipment/eu/mens-microlight-shield-waterproof-down-jacket | EUR | 700FP hydrophobic down | Pertex Shield 2L, 20,000 mm (fully waterproof) |
| Microlight Down Jacket | Rab | https://rab.equipment/eu/mens-microlight-down-jacket | EUR | 700FP hydrophobic down | DWR only (windproof, light rain) |
| Le Vrai 4.0 Claude Warm | K-Way | https://k-way.fr/products/vestes-unisexe-le-vrai-4-0-claude-warm-noir-pur-k61273w-usy | EUR | PrimaLoft (recycled) | 10K/10K micro ripstop (waterproof) |
| Vertigo Primaloft Jacket | Montura | https://www.montura.com/products/vertigo-primaloft-jacket-steel-blue | EUR | PrimaLoft Gold 90 g + Aerogel | DWR (water-repellent, not a shell) |
| Men's Nano Puff Insulated Jacket | Patagonia | https://eu.patagonia.com/fr/fr/product/mens-nano-puff-insulated-jacket/84213.html | EUR | PrimaLoft synthetic | DWR (weather-resistant midlayer) |
| Atom Jacket Men's | Arc'teryx | https://arcteryx.com/fr/en/shop/mens/atom-jacket-9561 | EUR | Coreloft synthetic | DWR (weather-resistant midlayer) |
| CORE Silicone Bifins | Molchanovs | https://www.molchanovs.com/collections/freediving-fins/products/core-silicone-bifins | USD | n/a (fins) | n/a |

First run after adding a product records its baseline price without sending an email.

## How a price is verified

- Shopify: the public product JSON must match the configured product handle. The monitor checks availability and matches the variant ID or SKU when configured. If no variant is chosen, all in-stock variants must have the same price.
- Other stores: the public product page must identify the exact product and provide an in-stock structured offer in the configured currency. Related products, aggregate minimums, ambiguous prices and unverified currencies are not used.
- If Shopify JSON omits its currency, the public product page must verify the same offer and amount. Blocked pages and pages without verifiable offers are reported as failed checks, not treated as unchanged prices.

## One-time setup (10 minutes)

### 1. Create a private GitHub repo named `price-monitor`

### 2. Upload ALL files keeping the folder structure

### 3. Add repository secrets
Settings > Secrets and variables > Actions > New repository secret:

| Secret | Value |
|--------|-------|
| SMTP_HOST | smtp.gmail.com |
| SMTP_PORT | 587 |
| SMTP_USER | your-gmail@gmail.com |
| SMTP_PASS | Gmail App Password (16-char) |
| NOTIFY_EMAIL | email to receive alerts |

### 4. Gmail App Password
Enable 2FA then go to https://myaccount.google.com/apppasswords

### 5. Test it
GitHub repo > Actions > "Price Monitor" > "Run workflow" (select main). This is a live price check and can send alerts. Pull requests run offline fixture tests only: python -m unittest discover -s tests -v.

## Schedule

Runs daily at 09:00 UTC (10:00 Paris time in winter, 11:00 in summer). Open the workflow run summary to see how many checks succeeded or failed and which products need attention. Failed checks leave their previous history untouched and don't send alerts for those products.

Qualifying drops are compared against the last verified observation for the same product URL, currency and offer selection. The first verified observation (including after this upgrade or after changing the selection) establishes a new baseline without emailing. Older observations remain in history.

## Adding more products

Open dashboard.html to configure the URL, currency, threshold, and optional variant ID or SKU. Export and commit products.json. A Shopify URL with ?variant=123 also selects that variant. Older price_index settings are ignored; price rank doesn't identify a variant. A CSS selector is optional and is only accepted when it identifies a single price matching the verified structured offer.
