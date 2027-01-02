# Apply this update
These are complete replacement files relative to `AUREVAN-WEB-GITHUB-SOURCE.zip`. They also contain the previous
redesign/deposit update, so it works whether or not you applied that one. If you edited any of these files on
GitHub, compare before replacing.

## 1. Back up
    pg_dump "$DATABASE_URL" -Fc -f before.dump

## 2. Copy the files (extract the ZIP outside your repository first)
    cd YOUR-REPO
    git checkout -b roadmap-update
    cp -R /path/to/extracted/. .
    git status
    git add -A && git commit -m "Security, accounts and roadmap fixes"
    git push -u origin roadmap-update
Open a pull request, wait for CI, merge. In the browser: **Add file > Upload files** and drag the extracted
folders into the repository root, keeping the paths.

## 3. Database migration
Nothing to run by hand: migrations 004, 005 and 006 run when the app starts (see `docs/DATABASE.md`). Confirm under
**Admin > System Health** that the last migration is `006_security_accounts.sql`.

## 4. Railway environment variables
No new or renamed variables. Keep what you have (`docs/ENVIRONMENT.md`). Provider credentials stay in Railway only.

## 5. After the deploy
1. Open `/health`, then **Admin > System Health**.
2. **Provider Sync > Service Synchronization** to fill provider names and categories.
3. **Pricing Management**: check prices and the "Selling below cost" filter.
4. **Payments / Settings**: Test RPC connection; make one small real deposit.
5. Place one small real order.

6. **Admin > My account**: turn on two-step sign-in and keep the recovery codes.
7. Do not change `JWT_SECRET` or `SETTINGS_ENCRYPTION_KEY` afterwards: authenticator secrets are encrypted with it.

To undo: revert the merge. The database changes are almost all additions. Before running old code, set any banned
customer to `suspended`, because the old code does not offer that state.
