# Railway deployment
Recommended: deploy from the GitHub repository; the backend then serves the Admin Panel at `/admin/`.
`AUREVAN-RAILWAY-BACKEND.zip` deploys the backend **without** the panel (see the last section).

1. New Project > Deploy from GitHub repo. Railway reads `railway.json` and builds the `Dockerfile`.
2. Add a PostgreSQL database.
3. Add the variables below.
4. Generate a domain, open `/health` (expect `{"status": "ok"}`), then sign in at `/admin/`.

Start command (already in the Dockerfile): `uvicorn app.main:create_app --factory --host 0.0.0.0 --port $PORT`.
No Procfile is needed. Run one replica unless you have tested more. Docker build and deployment are untested.

## Environment variables
| Variable | Needed | Value |
|---|---|---|
| `DATABASE_URL` | yes | `${{Postgres.DATABASE_URL}}` |
| `JWT_SECRET` | yes | at least 32 random characters |
| `SETTINGS_ENCRYPTION_KEY` | recommended | second random value; never change it later |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | first start | first Super Admin, password 12+ characters |
| `SMM_PROVIDER_API_URL`, `SMM_PROVIDER_API_KEY` | orders | from your provider |
| `USDT_BEP20_RECEIVING_ADDRESS` | deposits | **public** address only |
| `BSC_RPC_URL` | deposits | HTTPS BSC mainnet RPC |
| `USDT_BEP20_CONTRACT_ADDRESS` | no | defaults to the official BSC USDT contract |
| `BSC_CONFIRMATIONS` | no | default 15 |
| `PUBLIC_BASE_URL` | recommended | your public address, for referral links |
| `REQUIRE_EMAIL_VERIFICATION` | no | `true` needs email configured |
| `MAIL_FROM` | email | verified sender |
| `RESEND_API_KEY` | email, option A | |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | email, option B | port default 587 |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | push | service-account JSON on one line |
| `SYNC_INTERVAL_SECONDS` | no | default 60 |
| `CORS_ORIGINS` | separate panel only | the panel's origin, e.g. `https://admin.example.com` |

`PORT` is set by Railway. Never add a private key or seed phrase; the system only reads the blockchain.

## Backend ZIP only
Extract it, then either push it to a private repository or run `railway up` from that folder.
Its Dockerfile omits the panel, so `/admin/` returns 404 and `/reseller` is unstyled.
Host `AUREVAN-ADMIN-PANEL.zip` separately and set `CORS_ORIGINS` (see the Admin Panel guide).
