# Database migrations
Files in `backend/app/database/migrations/` run in name order at start-up, once each
(recorded in `schema_migrations`, guarded by a lock).

| File | Contents |
|---|---|
| `001_init.sql` | original schema |
| `002_reseller_campaigns_push.sql` | resellers, attachments, push, campaigns; additive |
| `003_telegram.sql` | Telegram account links; deletes old Android push tokens |
| `004_deposit_checks.sql` | two deposit columns for the verifier; additive |

**Upgrading:** back up first (`pg_dump "$DATABASE_URL" -Fc -f before.dump`), then deploy.
If you had saved provider credentials in the old panel, move them to the environment variables.

**Restore:** `pg_restore --clean --if-exists -d "$DATABASE_URL" before.dump` into a database you have checked.

**Adding a change:** create `005_name.sql`. Never edit a file that has already been applied.
