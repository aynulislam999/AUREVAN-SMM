# Troubleshooting
| Symptom | Check |
|---|---|
| Backend exits: `JWT_SECRET must be set` | set a value of 32+ characters |
| `/health` returns `unavailable` | `DATABASE_URL` and the database service |
| Cannot sign in to the panel | admin is created only if none exists and both variables were set at start |
| `/admin/` is 404 | you deployed the backend-only ZIP; host the panel separately |
| Separate panel shows "Network error" | `config.js` address and backend `CORS_ORIGINS` |
| No services in the app | run Service Synchronization, then enable services |
| Deposits "not ready" | receiving address and `BSC_RPC_URL` |
| Deposit stays Verifying | confirmations still accumulating, or RPC errors in logs |
| Email says it is not set up | `MAIL_FROM` plus Resend or SMTP variables |
| No push | backend service account and all four Android `FIREBASE_*` values |
| App cannot connect | `AUREVAN_API_URL` still the placeholder |
| Gradle Sync fails | internet access, SDK Platform 35, JDK 17+ |
| CI: `gradlew: Permission denied` | `git update-index --chmod=+x android/gradlew` |
