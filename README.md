# AUREVAN SMM

Guides in `docs/`: ANDROID_STUDIO, GITHUB, RAILWAY, ADMIN_PANEL, DATABASE, TESTING, TROUBLESHOOTING, STRUCTURE (which ZIP is for what), API, RESELLER_API.

| Folder | Contents |
|---|---|
| `backend/` | Python (Starlette + Uvicorn) REST API, PostgreSQL migrations, tests |
| `admin/` | Web Admin Panel, served by the backend at `/admin/` |
| `android/` | Native Kotlin / Jetpack Compose customer app |
| `docs/` | API reference and test report |

## 1. Upload to GitHub
Create an empty **private** repository, then from this folder:

    git init && git add . && git commit -m "AUREVAN SMM"
    git branch -M main
    git remote add origin https://github.com/YOUR-NAME/AUREVAN-SMM.git
    git push -u origin main

Use git or GitHub Desktop: the web drag-and-drop upload can skip hidden folders such as `.github`.
Never commit `.env`, keystores or credentials.

## 2. Deploy on Railway
1. New Project, Deploy from GitHub repo. Railway builds the root `Dockerfile`.
2. Add a PostgreSQL database to the project.
3. In the service's **Variables**, set:

| Variable | Value |
|---|---|
| `DATABASE_URL` | reference to the PostgreSQL service: `${{Postgres.DATABASE_URL}}` |
| `JWT_SECRET` | output of `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `SETTINGS_ENCRYPTION_KEY` | a second random value; keep it, changing it makes saved settings unreadable |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | first Super Admin (12+ characters). Used only while no admin exists |
| `SMM_PROVIDER_API_URL` | the API address from your provider's API page |
| `SMM_PROVIDER_API_KEY` | your API key |
| `USDT_BEP20_RECEIVING_ADDRESS` | your **public** address only |
| `BSC_RPC_URL` | an HTTPS BNB Smart Chain mainnet RPC endpoint |
| `PUBLIC_BASE_URL` | your Railway address, used in referral links |

4. Generate a public domain, check `/health`, then sign in at `/admin/`.
   Migrations run automatically at start-up. Run one replica unless you have tested more.

### Email (password reset, verification, campaign email)
Set `MAIL_FROM` (a sender on a domain you verified), then **either** `RESEND_API_KEY` (Resend, uses HTTPS)
**or** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`. Without these, the app reports that email is not set up.
Check that your Railway plan allows outbound SMTP.

### Push notifications (optional)
1. Create a Firebase project and add an Android app with package `com.aurevan.smm`.
2. Put the app ID, API key, project ID and sender ID into `android/gradle.properties`
   (`FIREBASE_*`). No `google-services.json` is needed; blank values simply turn push off.
3. Project settings > Service accounts > Generate new private key. Paste the whole JSON, as one line, into the Railway
   variable `FIREBASE_SERVICE_ACCOUNT_JSON`. Never commit it.
Push is sent at most once; the in-app notification is always kept.

### API resellers
Applications arrive from `/reseller`; approve them and create keys under **API Resellers**.
The application form does not verify email ownership, so confirm the applicant before approving or sending a key.
Documentation to share: `docs/RESELLER_API.md`.

See `backend/.env.example` for every variable.

Payment settings saved in the Admin Panel override the environment variables.
**Provider credentials are read only from `SMM_PROVIDER_API_URL` and `SMM_PROVIDER_API_KEY`.**

### Upgrading a running v1 deployment
1. Back up the database (section 7).
2. If you had entered the provider URL or key in the Admin Panel, copy them into the two variables above first.
   Old saved values are now ignored (the encrypted rows are left in place).
3. Deploy. `002_reseller_campaigns_push.sql` runs at start-up and only adds; existing data is kept.
4. Old notifications are not pushed retroactively.

## 3. First-run checklist
1. **Integration Status**: Check connection, then Service Synchronization.
   If the account does not bill in USD, set the conversion rate under Settings first and update it when rates move.
2. **Services**: new services arrive **disabled**. Review names, categories and prices, then enable.
   Imported names are filtered for links and the source's own name, but read them before enabling.
3. **Settings**: markup, deposit limits, referral and loyalty rules, privacy policy, terms.
4. Make one small real deposit and one small real order before inviting customers.

## 4. Android app
Set `AUREVAN_API_URL` in `android/gradle.properties`, then either:

- **Android Studio**: open the `android/` folder, let it sync, then Build > Build APK(s), or `./gradlew assembleDebug`.
  Output: `android/app/build/outputs/apk/debug/app-debug.apk`.
- **GitHub Actions**: add a repository variable `AUREVAN_API_URL`; each push builds the APK,
  downloadable from the run's Artifacts.

Release build: create a keystore (`keytool -genkeypair -v -keystore aurevan.jks -alias aurevan -keyalg RSA -keysize 2048 -validity 10000`),
put it in `android/`, add `android/keystore.properties` with `storeFile`, `storePassword`, `keyAlias`, `keyPassword`,
then run `./gradlew assembleRelease`. Back the keystore up; updates need the same one.

**Logos:** the launcher icon is in `res/mipmap-*` (artwork with social icons); the in-app logo is
`res/drawable-nodpi/aurevan_logo.png`; the Admin Panel uses `admin/assets/aurevan-logo.png`.

## 5. Local development and tests

    cd backend
    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt pytest
    TEST_DATABASE_URL=postgresql://user:pass@localhost/aurevan_test python -m pytest -q   # wipes that database

## 6. How money is protected
- Balances change only through `services/wallet.py`, which writes an append-only ledger row each time.
- An order is paid and saved before it is sent out. If the result is unknown it is **never resent**;
  an admin reconciles it (Orders > Failed or needs review).
- Each deposit has a unique exact amount and must be mined after the request, so a copied hash is useless.
  A hash can be credited once. A wrong amount is rejected; a Super Admin may credit it with a recorded reason.
  Before doing so, confirm the sender really is that customer.
- The system only reads the blockchain. It holds no private key and cannot send funds.

## 7. Backup and recovery
Enable Railway's database backups if your plan includes them, and also schedule your own dump:

    pg_dump "$DATABASE_URL" -Fc -f aurevan-$(date +%F).dump
    pg_restore --clean --if-exists -d "$DATABASE_URL" aurevan-2026-01-01.dump

Keep `JWT_SECRET` and `SETTINGS_ENCRYPTION_KEY` with your backups (stored separately and securely).
Test a restore into a spare database. After restoring, review Dashboard > Ledger mismatches and open orders.

## Order types
**Default** and **drip-feed** (`runs`, `interval`) are supported. Drip-feed is off until you tick it on a service
that really supports it; customers are charged `quantity x runs`. Confirm with your provider that it bills the same way.

Custom Comments, Mentions, Comment Likes, Poll, Subscriptions, SEO and Package are **not** supported:
the provider's public page names them but documents no parameters. Ask your provider for, for each type:
the exact `add` parameter names, value format (for example one comment per line), whether `quantity` is sent,
how the price is calculated, what `status` returns, and whether refill and cancel apply.

## Business note
Social networks generally prohibit bought engagement, and Google Play may reject SMM apps.
Plan to distribute the APK directly and say clearly in your terms what customers are buying.
