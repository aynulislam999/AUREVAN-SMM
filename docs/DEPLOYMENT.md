# GitHub upload and Railway deployment

## GitHub
1. Create an empty **private** repository on GitHub.
2. Extract `AUREVAN-WEB-GITHUB-SOURCE.zip`. The extracted folder is the repository root: `Dockerfile` and
   `railway.json` must be at the top level of the repository, not inside a sub-folder.
3. In that folder:

       git init
       git add .
       git commit -m "AUREVAN SMM web app"
       git branch -M main
       git remote add origin https://github.com/YOUR-NAME/YOUR-REPO.git
       git push -u origin main

   GitHub Desktop also works. Browser drag-and-drop can skip hidden files (`.github`, `.gitignore`, `.dockerignore`).
4. Reusing the old repository? Delete the old `android/` folder in it (`git rm -r android`).
5. Open **Actions**: the `CI` workflow runs `backend`, `web` and `docker` jobs. Deploy when all three are green.

## Railway
1. **New Project > Deploy from GitHub repo**, and choose the repository.
2. In the project, add **Database > PostgreSQL**.
3. On the app service, open **Variables** and add them as listed in [ENVIRONMENT.md](ENVIRONMENT.md).
4. **Settings**: leave *Root Directory* empty and *Custom Start Command* empty.
5. **Settings > Networking > Generate Domain**. If asked for a port, use the one in the deploy log line
   `Uvicorn running on http://0.0.0.0:PORT`.
6. Set `PUBLIC_BASE_URL` to that `https://` address and redeploy.
7. Check `/health` shows `{"status":"ok"}`, then open `/` and `/admin`.

Migrations run automatically at start-up. Run one replica unless you have tested more.
Back up an existing database first: `pg_dump "$DATABASE_URL" -Fc -f before.dump`.

## "Function not found"
This text does not appear anywhere in this code, and this app's own errors look different. The likely explanation,
**not verified** because your Railway project could not be inspected, is that the domain you open is not attached to
this Dockerfile service. Check:

| Check | Expected |
|---|---|
| Is the service a Railway **Function** (a code editor in the dashboard)? | No. Functions run a single TypeScript file and cannot run this project. Delete it and deploy from the GitHub repo |
| Service > Settings > Source | your repository and branch |
| Build log | says it is using the `Dockerfile` |
| Root Directory / Custom Start Command | both empty |
| Deploy log | `Uvicorn running on http://0.0.0.0:...` |
| Domain | generated on **this** service, not on another one |

If it still appears, send a screenshot of the error page with its address bar, the service's Settings page
and the deploy log (hide secret values).
