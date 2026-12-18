# Price Monitor

Monitors prices via GitHub Actions — runs every Friday and sends an email report only when a price drops.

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

## How each site is read

| Site | Platform | Method |
|------|----------|--------|
| K-Way (k-way.fr) | Shopify | Native `/products/<handle>.json` endpoint (no key needed) |
| Montura (montura.com) | Shopify | Native `/products/<handle>.json` endpoint (no key needed) |
| Molchanovs | Shopify | Native `.json` endpoint |
| Rab (rab.equipment) | Magento | Generic HTML parsing (JSON-LD, `.price`, `data-price-amount`, meta `product:price:amount`) |
| Patagonia | Salesforce Commerce | Generic HTML parsing + ScraperAPI fallback |
| Arc'teryx | Custom | Generic HTML parsing + ScraperAPI fallback |

Cloudflare-protected pages are fetched via ScraperAPI (free tier: 1000 req/month) which renders pages with a real headless browser. Sign up at https://www.scraperapi.com and add `SCRAPERAPI_KEY` as a GitHub Actions secret. Without it, those products are skipped on failure.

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
| SCRAPERAPI_KEY | (optional) for Cloudflare-protected sites |

### 4. Gmail App Password
Enable 2FA then go to https://myaccount.google.com/apppasswords

### 5. Test it
GitHub repo > Actions > "Price Monitor" > "Run workflow"

## Schedule
Runs every Friday at 09:00 UTC (11:00 Paris time). Sends an email only if the price dropped since the previous check. The first run after adding a product records its baseline price without sending an email.

## Adding more products
Open dashboard.html in your browser to manage products visually. You can set a per-product `css_selector` (right-click the price → Inspect → copy selector) if auto-detection picks the wrong value; the monitor tries that selector first, then falls back to auto-detection.
