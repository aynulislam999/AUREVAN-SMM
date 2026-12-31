# GitHub upload
Use `AUREVAN-GITHUB-SOURCE.zip`. Extract it; the extracted folder is the repository root.

1. Create an empty **private** repository on GitHub.
2. In the extracted folder:

       git init
       git add .
       git update-index --chmod=+x android/gradlew
       git commit -m "AUREVAN SMM"
       git branch -M main
       git remote add origin https://github.com/YOUR-NAME/AUREVAN-SMM.git
       git push -u origin main

   Use git or GitHub Desktop. Browser drag-and-drop can skip hidden folders such as `.github`.
3. **Settings > Secrets and variables > Actions > Variables**: add `AUREVAN_API_URL` (your Railway https address).
4. **Actions**: the `CI` workflow has a `backend` job (tests on PostgreSQL 16) and an `android` job (debug APK).
5. After a successful `android` job, open the run and download the artifact `aurevan-debug-apk`.

The workflow has not been run yet. Before committing, check that no `.env`, keystore or key file is listed
by `git status`.
