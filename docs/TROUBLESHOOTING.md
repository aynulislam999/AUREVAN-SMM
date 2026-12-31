# Troubleshooting
| Symptom | Check |
|---|---|
| "Function not found" | see [DEPLOYMENT.md](DEPLOYMENT.md) |
| Exits with `JWT_SECRET must be set` | 32+ characters |
| Health check fails, `/health` says `unavailable` | `DATABASE_URL` and the database service |
| Cannot sign in to `/admin` | admin is created only if none exists and both variables were set at start |
| No services | run Service Synchronization, then enable services |
| Deposits "not ready" | receiving address and `BSC_RPC_URL` |
| Deposit stays Verifying | confirmations accumulating, or RPC errors in logs |
| Email not set up | `MAIL_FROM` plus Resend or SMTP |
| Bot silent | token; https URL; redeploy after changing either |
| "Telegram data could not be verified" | token belongs to the bot that opened the app; reopen the app |
