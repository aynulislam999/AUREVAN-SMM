# AUREVAN API

JSON over HTTPS. Money values are decimal strings. Errors: `{"error":{"code","message"}}`.
Authenticate with `Authorization: Bearer <access_token>`. Access tokens last 15 minutes.
Lists accept `page` and `limit` (max 100). Request bodies are limited to 32 KB.

## Customer: `/api/v1`

| Method and path | Body / query | Notes |
|---|---|---|
| POST /auth/register | email, password, name, referral_code, device_id | tokens, or `verification_required` |
| POST /auth/login | email, password | |
| POST /auth/refresh | refresh_token | single use; replay ends the session |
| POST /auth/logout | | |
| POST /auth/forgot-password | email | needs email configured |
| POST /auth/reset-password | email, code, password | ends all sessions |
| POST /auth/verify-email, /auth/resend-verification | email, code | |
| GET /config | | public: maintenance, limits, legal text |
| GET /dashboard | | |
| GET /categories, /services, /services/{id} | q, category_id, refill, cancel | |
| POST /orders/quote | service_id, link, quantity, promo_code | |
| POST /orders | same | header `Idempotency-Key` required |
| GET /orders, /orders/{id} | q, status | |
| POST /orders/{id}/refresh, /refill, /cancel | | only when eligible |
| GET /wallet, /transactions | | |
| POST /deposits | amount | returns exact `pay_amount` and address |
| POST /deposits/{id}/submit | tx_hash | |
| GET /deposits, /deposits/{id} | | |
| GET /notifications; POST /notifications/read | | |
| GET, POST /tickets; GET /tickets/{id}; POST /tickets/{id}/reply | category, subject, message | |
| GET, POST /profile; POST /profile/password | name, notifications_enabled, marketing_email | |
| GET /referrals, /loyalty; POST /loyalty/redeem | points, request_id | |

## Admin: `/api/admin`

`POST /login`, `/refresh`, `/logout`, `/password`; `GET /me`, `/dashboard?days=`.

| Permission | Endpoints |
|---|---|
| customers.view / manage | GET /customers[/{id}], POST /customers/{id} |
| wallet.manage | POST /customers/{id}/adjust, POST /deposits/{id}/manual-credit (Super Admin) |
| orders.view / manage | GET /orders[/{id}], POST /orders/{id}/refresh, refill, cancel, reconcile, status |
| services.manage | GET /services, POST /services/{id}, /services/bulk, GET/POST /categories |
| deposits.view | GET /deposits, /deposits/{id}/records, POST /deposits/{id}/reverify |
| promos, referrals, loyalty | GET/POST /promos, GET /promos/{id}/history, /referrals, /loyalty, POST /loyalty/campaign |
| support, notifications | GET/POST /tickets[/{id}], /notifications |
| settings, integration | GET/POST /settings, /payment, /integration (GET only); POST /maintenance, /integration/check, /integration/sync |
| admins, logs | GET/POST /admins, GET /logs |

`GET /health` returns 200 when the database answers.

## Added in the upgrade
| Area | Endpoints |
|---|---|
| Telegram | POST /api/v1/auth/telegram `{init_data}`; POST /api/v1/telegram/link `{init_data}`, /telegram/unlink; POST /api/telegram/webhook (Telegram only, secret header) |
| Payment (admin) | GET, POST /api/admin/payment; POST /api/admin/payment/test, /payment/reset `{password}` |
| Deposit QR | GET /api/v1/deposits/{id}/qr |
| Attachment links | GET /api/v1/attachments/{id}/link, then GET /api/v1/files/{token} (5 minutes) |
| Attachments | POST /api/v1/tickets/{id}/attachments (multipart `file`, 2 MB, PNG/JPEG/WEBP/PDF); GET /api/v1/attachments/{id}; GET /api/admin/attachments/{id} |
| Resellers (admin) | /api/admin/resellers, /resellers/usage, /resellers/{id}, /{id}/keys, /{id}/adjust, /{id}/prices, /reseller-keys/{id}/revoke |
| Campaigns (admin) | /api/admin/campaigns, /{id}/cancel, /{id}/failures |
| Reseller API | POST /api/v2 (see RESELLER_API.md); GET/POST /reseller application form |

## Added: portal and sessions (signed-in customer)
- `GET /api/v1/sessions`, `POST /api/v1/sessions/revoke-others`
- `GET /api/v1/reseller`; `POST /api/v1/reseller/apply`, `/keys`, `/keys/{id}/revoke`, `/ips`
- `POST /api/v1/reseller/deposits`, `/deposits/{id}/submit`; `GET /api/v1/reseller/deposits/{id}`, `/{id}/qr`

## Added: administrator (permission in brackets)
- `/api/admin/pricing` and below: overview, default, categories, recalculate, services, bulk, history, preview,
  groups, users, resellers [pricing.manage]
- `GET /api/admin/export/{orders|deposits|customers}` [the matching view permission]
- `GET /api/admin/api-logs` [resellers.manage], `GET /api/admin/system-health` [logs.view]

## Added: account security
- `POST /api/v1/auth/login` and `/auth/telegram` accept `otp`; without it they answer 403 `otp_required`
- `POST /api/v1/auth/telegram/register`
- `GET /api/v1/security`; `POST /api/v1/security/2fa/setup`, `/2fa/enable`, `/2fa/disable`, `/credentials`
- `GET /api/v1/favorites`; `POST /api/v1/favorites/{id}`
- `POST /api/admin/2fa/setup`, `/enable`, `/disable`
