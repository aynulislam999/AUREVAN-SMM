# Apply this update
These are complete replacement files relative to `AUREVAN-WEB-GITHUB-SOURCE.zip`. They also contain the previous
redesign/deposit update, so it works whether or not you applied that one. If you edited any of these files on
GitHub, compare before replacing.

## 1. Back up
    pg_dump "$DATABASE_URL" -Fc -f before.dump

## 2. Copy the files (extract the ZIP outside your repository first)
    cd YOUR-REPO
    git checkout -b platform-redesign
    cp -R /path/to/extracted/. .
    git status
    git add -A && git commit -m "Platform redesign and pricing management"
    git push -u origin platform-redesign
Open a pull request, wait for CI, merge. In the browser: **Add file > Upload files** and drag the extracted
folders into the repository root, keeping the paths.

## 3. Database migration
Nothing to run by hand: migrations 004 and 005 run when the app starts (see `docs/DATABASE.md`). Confirm under
**Admin > System Health** that the last migration is `005_pricing_portal.sql`.

## 4. Railway environment variables
No new or renamed variables. Keep what you have (`docs/ENVIRONMENT.md`). Provider credentials stay in Railway only.

## 5. After the deploy
1. Open `/health`, then **Admin > System Health**.
2. **Provider Sync > Service Synchronization** to fill provider names and categories.
3. **Pricing Management**: check prices and the "Selling below cost" filter.
4. **Payments / Settings**: Test RPC connection; make one small real deposit.
5. Place one small real order.

To undo: revert the merge. The database changes only add things.
