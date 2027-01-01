# Apply this update to your repository
These files are complete replacements, based on the `AUREVAN-WEB-GITHUB-SOURCE.zip` delivered earlier.
If you edited any file listed in `CHANGELOG.md` on GitHub since then, compare before replacing it.

## Before
Back up the database: `pg_dump "$DATABASE_URL" -Fc -f before.dump`.

## With git (recommended)
Extract the update ZIP somewhere **outside** your repository, then:

    cd YOUR-REPO
    git checkout -b redesign
    cp -R /path/to/extracted-update/. .
    git status          # should list only the files in CHANGELOG.md
    git add -A
    git commit -m "Redesign, new logo, deposit fixes"
    git push -u origin redesign

Open a pull request, wait for the CI jobs to pass, then merge. Railway redeploys `main` automatically.
On Windows, copy the extracted contents into the repository folder and choose "Replace"; GitHub Desktop works too.

## In the browser
**Add file > Upload files**, drag the extracted folders and files into the repository root, and commit to a new
branch. Check that the file list shows full paths such as `backend/app/services/deposits.py`.

## After the deploy
1. Open `/health`.
2. **Admin > Settings > Payment settings**: "Deposits ready", correct address; press **Test RPC connection**.
   If a value shows "saved here" and you want the Railway variable, press **Use Railway variables**.
3. **Admin > Deposits**: for older stuck or failed rows, press **Verify on blockchain again**.
4. Make one small real deposit.
5. Telegram: set the bot picture in @BotFather with `/setuserpic` if you want the new logo there.

To undo: revert the merge on GitHub. The database change only adds two columns and can stay.
