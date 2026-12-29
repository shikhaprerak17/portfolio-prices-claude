# portfolio-prices-claude

Public market prices only. This repository holds no personal data.

A GitHub Actions job runs every night at 23:55 IST and publishes `prices.json` to the `data` branch:

| Section | Source |
|---|---|
| `nse` | NSE daily bhav copy: stocks, ETFs and SGBs, closing price by symbol |
| `amfi` | AMFI `NAVAll.txt`: every mutual fund NAV |
| `nps` | NPS NAV file: every scheme |
| `foreign` | Foreign stock basket (investing.com for DBS when it allows the request, otherwise Yahoo) and FX |
| `rates` | EPF and PPF interest rates, refreshed on the last day of each month |

If a source fails, its previous values are kept and the failure is listed under `status`.

Latest file: https://raw.githubusercontent.com/shikhaprerak17/portfolio-prices-claude/data/prices.json
