# Feature inventory: Android app to Web App
| Android screen or feature | Web app (`web/app.js`) |
|---|---|
| Splash, onboarding, maintenance screen | same |
| Register (with referral code), sign in, forgot/reset password, email verification | same |
| Home: balance, order counts, announcements, recent orders, popular services | `#home` |
| Services: search, category, refill/cancel filters; service detail | `#services`, `#service/ID` |
| New order: quote, promo code, drip-feed, confirmation, no double charge on retry | `#new` |
| Order history: search and status filter; detail, timeline, refresh, refill, cancel | `#orders`, `#order/ID` |
| Wallet, transaction history | `#wallet`, `#transactions` |
| USDT BEP20 deposit: exact amount, address, QR, copy, transaction hash, status | `#funds` |
| Notifications | `#notifications` |
| Support tickets, replies, image/PDF upload and download | `#support`, `#ticket/ID` |
| Profile, change password, sign out | `#profile` |
| Theme, promotion and offer-email switches, privacy, terms, about | `#settings`, `#page/...` |
| Referrals with share; reward points and redemption | `#referrals`, `#rewards` |
| Push notifications (Firebase) | **Replaced** by Telegram bot messages for linked users. There is no browser push |

**Removed on purpose:** the Android project, Firebase code and the `/api/v1/devices` endpoints.
**Added:** Telegram sign-in/linking and bot; `/api/v1/deposits/{id}/qr`; short-lived attachment links for Telegram.

Unchanged in function: Admin Panel modules (labels for push now say Telegram), reseller API and prepaid wallet
(API only, no reseller dashboard), provider hiding, database (one additive migration).
