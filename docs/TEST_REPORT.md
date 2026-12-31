# Test report (31 December 2026)

## Passed
**40 of 40** backend tests on a real PostgreSQL 16 server (28 existing, 12 new). The provider, BSC RPC,
Firebase and email transport were **simulated**.

New tests cover: wholesale deduction and wallet separation; insufficient balance; concurrent reseller orders;
duplicate requests; reseller isolation; hashed keys, rotation, IP limits, suspension, rate and daily limits,
custom pricing; refund, reconciliation, refill, cancel; reseller deposit and cross-wallet hash reuse; drip-feed;
attachment type, size and access control; push de-duplication and dead-token removal; campaign scheduling,
consent, repeat runs and retry limit.

Migration: `002` was applied to a `001` database holding a user, wallet and notification; data was kept.

Admin Panel: headless Chromium against the real backend (simulated external services) opened every page, approved a
reseller, created a key and used it, adjusted its wallet, sent an in-app campaign, downloaded an attachment and
submitted the application form. No console errors; new pages did not overflow at 390 px.

## Implemented but not tested
- **Android app: never compiled or run** (no Android SDK; Gradle could not fetch the Android plugin). Only XML parsing
  and bracket balance were checked. This includes the new logos, attachments, drip-feed fields and push. **No APK.**
- Production driver psycopg, including BYTEA attachments (tests used `backend/tests/pgdriver.py`). CI covers it.
- GitHub Actions run, Docker build, Railway deployment.

## Blocked
| Item | Needed from you |
|---|---|
| Custom Comments, Mentions, Comment Likes, Poll, Subscriptions, SEO, Package | provider's exact parameters and billing rules |
| Drip-feed billing confirmation | provider confirms total billed = quantity x runs |
| Real orders | provider API URL and key |
| Real deposits | BSC RPC URL and your public receiving address |
| Real push | Firebase project and service account |
| Real email | Resend or SMTP credentials and verified sender |

## Packaging checks (31 December 2026)
All five ZIPs pass an integrity test and a scan for common secret formats. Tests passed (40/40) from the extracted
GitHub and backend-only ZIPs. The extracted Admin Panel ZIP, hosted on a separate origin, signed in and opened every
page against the backend from the backend ZIP. The same-origin browser check was repeated after adding `config.js`.
Gradle could not fetch the Android plugin here, so **no APK is available**.
