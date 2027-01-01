# Environment variables
This is every variable the code reads (`backend/app/core.py`), plus `PORT`. All go in **Railway > your app service >
Variables**, none in a code file. Locally they are ordinary shell variables.

## Required to start
| Name | Purpose | Where to get it |
|---|---|---|
| `DATABASE_URL` | PostgreSQL connection | Type `${{Postgres.DATABASE_URL}}` (use your database service's name) |
| `JWT_SECRET` | Signs sign-in tokens and the Telegram webhook secret; 32+ characters | Generate: `python -c "import secrets;print(secrets.token_urlsafe(48))"` |

## Needed for a feature (the app starts without them)
| Name | Purpose | Required for | Where to get it |
|---|---|---|---|
| `ADMIN_EMAIL` | First Super Admin's email | Admin Panel (first start) | You choose |
| `ADMIN_PASSWORD` | Its password, 12+ characters; used only while no admin exists | Admin Panel (first start) | You choose |
| `SMM_PROVIDER_API_URL` | Provider API address | Services and orders | The provider's API page (https://my.smm4x.com/api) |
| `SMM_PROVIDER_API_KEY` | Provider API key | Services and orders | Your provider account |
| `USDT_BEP20_RECEIVING_ADDRESS` | Your **public** receiving address | Deposits | Your wallet's USDT (BEP20) deposit screen |
| `BSC_RPC_URL` | Reads the blockchain | Deposits | Any BSC mainnet HTTPS RPC provider |
| `TELEGRAM_BOT_TOKEN` | Runs the bot and verifies Mini App users | Telegram | @BotFather |
| `TELEGRAM_WEBAPP_URL` | Address the bot opens | Telegram, unless `PUBLIC_BASE_URL` is set | Your Railway `https://` domain |
| `PUBLIC_BASE_URL` | Referral links; fallback for the above | Recommended | Your Railway `https://` domain |

The receiving address is `USDT_BEP20_RECEIVING_ADDRESS`. A variable named `USDT_BEP20_WALLET_ADDRESS` is not read.
Payment values saved in **Admin > Settings > Payment settings** override the variables. That screen shows the
source of each value, has **Test RPC connection**, and **Use Railway variables** removes the saved values.

## Optional
| Name | Purpose | Default / source |
|---|---|---|
| `SETTINGS_ENCRYPTION_KEY` | Encrypts saved settings (recommended). Never change it later | `JWT_SECRET` |
| `USDT_BEP20_CONTRACT_ADDRESS` | Token contract | official BSC USDT |
| `BSC_CONFIRMATIONS` | Confirmations before credit | 15 |
| `REQUIRE_EMAIL_VERIFICATION` | `true` = new users verify email (needs email) | off |
| `MAIL_FROM` | Sender address, needed for any email | your verified domain |
| `RESEND_API_KEY` | Email through Resend | resend.com |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Email through SMTP instead | your mail provider; port 587 |
| `SYNC_INTERVAL_SECONDS` | Order status check interval | 60 |
| `CORS_ORIGINS` | Only if an Admin Panel is hosted on another domain | empty |
| `PORT` | Listening port | set by Railway; do not add it |

Without email, password reset reports that it is not set up. **Firebase is no longer used**; remove
`FIREBASE_SERVICE_ACCOUNT_JSON`. Never add a private key, seed phrase, mnemonic, signing key or Binance key.
