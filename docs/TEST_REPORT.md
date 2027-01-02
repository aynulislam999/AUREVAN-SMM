# Test report (2 January 2027)
## Passed (sandbox, real PostgreSQL 16)
- 61 automated tests, including two-step sign-in and replay, bans, favorites, Telegram sign-up, automatic sync, price priority, frozen prices after sync, website and API pricing, API keys,
  suspension, request logs, sessions, CSV export, health, and that every API action is documented.
- Chromium: customer site at 390, 768, 1280 and 1920 px (screens, order, deposit, ticket, portal apply and key,
  theme toggle); Admin Panel pages and main actions, including pricing; no console errors; tested pages did not
  overflow horizontally (Admin at 390 and 768 px).
- Upgrade of a seeded database from both earlier versions: stored prices equal the old prices (also with a
  custom default markup); existing rows remain.
- Telegram sign-in and linking with a stub SDK and real signature check.

## Simulated only
All provider and blockchain responses. No real order, deposit, transaction or Telegram message was made.

## Not tested
`psycopg` driver (a test driver stood in), `docker build`, dependency install, GitHub Actions, your real
database, a Railway deployment, real devices, Safari, Firefox, load testing, screen readers.
This is not verified as production-ready.

## Not built or incomplete
See `ROADMAP.md`. Also:
Mass order, daily tasks, VIP membership (loyalty tiers exist), leaderboard, a separate
commission history, SEO settings, Excel (.xlsx) export (CSV only), editing a customer's email, order types that
need extra provider parameters.
