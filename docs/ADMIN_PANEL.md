# Admin Panel
Open `https://your-project.up.railway.app/admin` and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
Every data request is checked on the server for an admin session and role. The page files hold no data or secrets.

## First-run checklist
1. **Integration Status**: Check connection, then Service Synchronization. If the provider account does not bill
   in USD, set the conversion rate under Settings first.
2. **Services** arrive disabled. Review names, categories and prices, then enable.
3. **Settings**: markup, deposit limits, referral and reward rules, privacy policy, terms.
4. Make one small real deposit and one small real order before inviting customers.

Reseller applications, keys, wallets and prices are under **API Resellers**. The application form does not verify
email ownership, so confirm the applicant first. Promotions are under **Campaigns** (app, email, Telegram).

## Order types
Default and drip-feed (`runs`, `interval`) are supported. Tick drip-feed only on services that support it.
Custom Comments, Mentions, Comment Likes, Poll, Subscriptions, SEO and Package are not supported: the provider's
public page documents no parameters for them.

## Pricing Management
- Priority: individual customer price, then pricing group (a price for that service, else the group discount),
  then the default selling price. An individual reseller price or markup sits above the group.
- The default selling price is stored. Synchronisation and saving a markup never change it. Use
  **Rules > Recalculate** (preview, then apply) or edit a price.
- If provider cost rises above a stored price the service is flagged "Below cost". Orders are still accepted.

## Other pages
API Logs (30 days), Reports (CSV, newest 10,000 rows), System Health. A page is listed only when the
administrator's role allows it: Super Admin, Manager, Finance Admin, Support Agent.
