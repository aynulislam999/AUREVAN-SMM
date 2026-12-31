# Packages and file structure

| ZIP | Use it for |
|---|---|
| `AUREVAN-ANDROID-STUDIO.zip` | open in Android Studio and build the APK |
| `AUREVAN-GITHUB-SOURCE.zip` | upload to a private GitHub repository; recommended Railway source |
| `AUREVAN-RAILWAY-BACKEND.zip` | backend-only Railway deployment |
| `AUREVAN-ADMIN-PANEL.zip` | host the panel separately |
| `AUREVAN-DOCUMENTATION.zip` | reading |

Repository layout:

    android/    Android project (app/src/main/java/com/aurevan/smm, app/src/main/res)
    backend/    app/{main.py, core.py, routes/, services/, database/}, tests/, requirements.txt
    admin/      index.html, admin.css, admin.js, config.js, assets/
    docs/       guides and API references
    .github/workflows/ci.yml
    Dockerfile, railway.json, README.md

There is no separate ORM model layer: the database models are the SQL files in `backend/app/database/migrations/`.
Provider integration: `services/provider.py` and `catalog.py`. USDT verification: `services/deposits.py`.
Wallets: `services/wallet.py`. Reseller API: `routes/reseller.py`. Background jobs: `run_jobs` in `main.py`.
