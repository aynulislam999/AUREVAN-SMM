# Test report (1 January 2027)
## Passed (run in a sandbox with a real PostgreSQL 16)
- 50 automated tests: accounts, orders, wallet, deposits, admin, resellers, attachments, campaigns,
  Telegram initData rejection cases, linking, notifications, webhook, QR, signed file links.
- Every admin API route answers 401/403 without a session and with a customer token.
- Migrations 001 to 004 apply on an empty database.
- `node --check` on `web/app.js` and `admin/admin.js` (there is no frontend build step).
- Browser (Chromium), mobile and desktop widths: register, sign in/out, screens, order, deposit, ticket with
  upload and download; no console errors. Admin Panel pages and main actions.
- Simulated Telegram (stub SDK, real signature check): link, automatic sign-in, attachment link.
- The Dockerfile's start command in a copy of the image's folder layout: `/health`, `/`, `/admin/`,
  `/reseller`, `/api/...` answer as expected on `0.0.0.0:$PORT`.

- Deposits (simulated chain): wrong address, wrong token, failed, short and under-confirmed transfers are not
  credited; one credit per hash; unknown hashes time out; a payment is no longer blocked by stuck hashes.
## Failed
None outstanding.

## Not tested
- The production database driver `psycopg` (not installable here; a test-only driver stood in).
- `docker build`, `pip install` of `requirements.txt`, and the GitHub Actions workflow. Pushing to GitHub runs them.
- Upgrading a copy of your existing production database.
- Real Telegram apps (Android, iOS, Desktop); Safari and Firefox; load testing.

## Requires your external credentials
- Provider connection, service sync and a real order. All provider responses here were simulated.
- A real USDT deposit and BSC RPC. All blockchain responses here were simulated; no real transaction was made.
- Telegram bot token (webhook, commands, menu button, messages); email delivery.

## Requires a real Railway deployment
- Build, healthcheck, domain, and whether "Function not found" is gone. The cause is **not confirmed**:
  see [DEPLOYMENT.md](DEPLOYMENT.md).
