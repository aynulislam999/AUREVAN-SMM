# Admin Panel setup
`AUREVAN-ADMIN-PANEL.zip` is a static site: HTML, CSS, JavaScript and the logo. It needs the backend.

**Same origin (recommended):** deploy the GitHub repository. The backend serves the panel at `/admin/`;
leave `config.js` unchanged.

**Separate hosting:**
1. Extract the ZIP to any HTTPS static host.
2. In `config.js`, set `window.AUREVAN_API_BASE` to the backend address, without a trailing slash.
3. Set the backend variable `CORS_ORIGINS` to the panel's origin (scheme and host, no path) and redeploy.

A separately hosted panel does not receive the backend's security headers; configure equivalents on your host.

**Sign in** with the `ADMIN_EMAIL` / `ADMIN_PASSWORD` set on the backend. The files contain no credentials.
Provider credentials are never entered in the panel.

**First steps:** Integration Status > Check connection > Service Synchronization; enable services; review Settings.
Reseller applications, keys, wallets and pricing are under **API Resellers**; promotions under **Campaigns**;
attachments appear inside each support ticket.
