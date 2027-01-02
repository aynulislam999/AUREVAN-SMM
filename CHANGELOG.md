# Changelog

## Accounts, security and profile (this update)
- Google Authenticator sign-in for customers and admins, with recovery codes; admins can reset a lost device.
- Sign-in history, favorite services, ban and unban, one-tap Telegram account creation.
- Redesigned Profile page and Admins page; new Security page.
- Services synchronise automatically every 6 hours. Selling prices are never changed by it.
- Database connections now time out and retry. Admin token refresh is rate limited.
- Fixed: the Help page's Privacy policy link opened an empty page.
- `ROADMAP.md` lists every roadmap item with its status.

## Platform redesign (earlier, included)
- New navy, cyan and blue design with dark and light themes, collapsible sidebars, skeleton loading, count-up
  figures and charts. Reduced-motion settings are respected.
- Pricing Management: stored selling prices that synchronisation never overwrites, global and category markup,
  per-service manual or markup mode, bulk edit, pricing groups, individual customer prices, preview, history,
  margin and below-cost warnings.
- Customer dashboard: deposits, spending, today's orders, 14-day spending chart, recent transactions.
- Reseller portal and developer documentation on the website; session management; help page.
- Admin: grouped sidebar, new dashboard figures, provider service details and balance (authorised admins only),
  user pricing assignment, name edit and activity, reseller linking and groups, API logs, CSV reports, system health.

## Behaviour changes to know
- Selling prices no longer follow provider cost automatically. Check the "Selling below cost" filter after syncs.
- Changing the default markup does not change existing prices until you recalculate.

## Earlier update (included here)
- Deposit fixes: stuck hashes no longer block later payments; admin form no longer silently overrides Railway
  variables; hashes not found for 2 hours can be resubmitted; RPC test; new logo.

## REPLACE FILE
- `admin/admin.css`
- `admin/admin.js`
- `admin/assets/aurevan-logo.png`
- `admin/index.html`
- `backend/app/database/db.py`
- `backend/app/main.py`
- `backend/app/routes/admin.py`
- `backend/app/routes/auth.py`
- `backend/app/routes/customer.py`
- `backend/app/routes/extras.py`
- `backend/app/routes/reseller.py`
- `backend/app/routes/telegram.py`
- `backend/app/services/catalog.py`
- `backend/app/services/deposits.py`
- `backend/app/services/orders.py`
- `backend/tests/test_platform.py`
- `docs/ADMIN_PANEL.md`
- `docs/API.md`
- `docs/DATABASE.md`
- `docs/ENVIRONMENT.md`
- `docs/RESELLER_API.md`
- `docs/TEST_REPORT.md`
- `web/app.css`
- `web/app.js`
- `web/aurevan-logo.png`
- `web/index.html`

## NEW FILE
- `CHANGELOG.md`
- `GITHUB_UPDATE.md`
- `ROADMAP.md`
- `admin/assets/favicon.png`
- `backend/app/database/migrations/004_deposit_checks.sql`
- `backend/app/database/migrations/005_pricing_portal.sql`
- `backend/app/database/migrations/006_security_accounts.sql`
- `backend/app/routes/control.py`
- `backend/app/routes/portal.py`
- `backend/app/services/pricing.py`
- `backend/app/services/twofa.py`
- `backend/tests/test_deposit_fix.py`
- `backend/tests/test_pricing_portal.py`
- `backend/tests/test_security_accounts.py`
- `web/account.js`
- `web/apple-touch-icon.png`
- `web/favicon.png`
- `web/portal.js`
