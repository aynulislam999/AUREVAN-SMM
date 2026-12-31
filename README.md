# AUREVAN SMM: Web App + Telegram Mini App

One Railway service and one domain:

| Address | What |
|---|---|
| `https://your-project.up.railway.app/` | Customer app (browser and Telegram Mini App) |
| `https://your-project.up.railway.app/admin` | Admin Panel |
| `https://your-project.up.railway.app/api/` | REST API (customer `/api/v1`, admin `/api/admin`, reseller `/api/v2`) |
| `https://your-project.up.railway.app/reseller` | Reseller application form |
| `https://your-project.up.railway.app/health` | Health check |

| Folder | Contents |
|---|---|
| `web/` | Customer app (plain HTML, CSS, JavaScript; no build step) |
| `admin/` | Admin Panel |
| `backend/` | Python (Starlette + Uvicorn) API, Telegram bot, PostgreSQL migrations, tests |
| `docs/` | Setup guides and reports |

## Setup, in order
1. [Upload to GitHub and deploy on Railway](docs/DEPLOYMENT.md) (includes the "Function not found" checklist)
2. [Environment variables](docs/ENVIRONMENT.md)
3. [Telegram bot and Mini App](docs/TELEGRAM.md)
4. [Admin Panel and first-run checklist](docs/ADMIN_PANEL.md)

Also: [features](docs/FEATURES.md), [test report](docs/TEST_REPORT.md), [testing](docs/TESTING.md),
[database](docs/DATABASE.md), [API](docs/API.md), [reseller API](docs/RESELLER_API.md),
[troubleshooting](docs/TROUBLESHOOTING.md), [file list](docs/STRUCTURE.md).

## How money is protected
- Balances change only through `services/wallet.py`, which writes an append-only ledger row each time.
- An order is paid and saved before it is sent out. If the result is unknown it is never resent; an admin reconciles it.
- Each deposit has a unique exact amount and must be mined after the request. A hash can be credited once.
- The system only reads the blockchain. It holds no private key and cannot send funds.
