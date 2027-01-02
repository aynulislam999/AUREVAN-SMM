# AUREVAN SMM: UI redesign report (2 January 2027)

## Modified files
Only presentation files changed. Backend, migrations, API endpoints, authentication and business rules are identical to the previous version.

| File | Change |
|---|---|
| web/app.css | Blue, white and gray design system, dark theme, cards, forms, dropdowns, tables, dialogs, empty and error states, mobile navigation |
| web/app.js | Light theme by default, browser bar colour, SVG back icon and unread dot, star characters removed from labels |
| web/index.html | Default theme and theme colour, SVG back button |
| admin/admin.css | Same design system, sticky top bar, mobile drawer, success and error toasts |
| admin/admin.js | Light theme by default, SVG menu and collapse icons, tap outside closes the mobile drawer |
| admin/index.html | Default theme, theme colour, icon buttons |

Added: this report (docs/UI_REDESIGN_REPORT.md). No page, feature or file was removed.

## How it was tested
- 61 backend tests passed.
- Three browser scripts (customer, admin, security) finished with no errors.
- 184 page loads: each listed page in both themes at 390 and 1280 px, checking that it loaded, with no script or console errors and no sideways scrolling.
- Provider, blockchain and Telegram were simulated. Not tested: real devices, Safari, a real Telegram client, real payments or orders, your Railway deployment.
- Layout was judged from a sample of screenshots, not every one of them.

## Customer website
Sign-in screen: used in the tests.
| Page | Loads, light and dark, 390 and 1280 px | Actions exercised |
|---|---|---|
| Dashboard: balance, statistics, chart, recent activity | Pass | order and deposit results shown |
| Service catalogue | Pass | favourites filter |
| Service detail | Pass | add/remove favourite |
| New order: choose service | Pass | View only |
| New order form | Pass | review and place order |
| Order history | Pass | View only |
| Order detail | Pass | refresh status, cancel request |
| Wallet | Pass | View only |
| Transactions | Pass | View only |
| Add funds | Pass | create deposit |
| Deposit instructions | Pass | verify payment (simulated chain) |
| Referrals | Pass | View only |
| Rewards | Pass | inactive programme only |
| Reseller API dashboard | Pass | apply, approve, create key, call API |
| API documentation | Pass | View only |
| API balance deposit | Pass | View only |
| Profile | Pass | sign out |
| Security | Pass | two-step sign-in |
| Sessions | Pass | View only |
| Settings | Pass | View only |
| Notifications | Pass | View only |
| Support | Pass | open ticket |
| Ticket | Pass | upload, download, reply |
| Help | Pass | View only |
| Content pages | Pass | View only |

## Admin panel
Sign-in screen: used in the tests.
| Page | Loads, light and dark, 390 and 1280 px | Actions exercised |
|---|---|---|
| Dashboard | Pass | View only |
| Users | Pass | open user, adjust wallet |
| Orders | Pass | View only |
| Payments | Pass | View only |
| Services | Pass | enable and edit service |
| Pricing Management | Pass | pricing checks |
| Provider Sync | Pass | sync (simulated provider) |
| Promo codes | Pass | View only |
| Referrals | Pass | View only |
| Loyalty | Pass | View only |
| Resellers & API | Pass | approve, key, credit |
| API Logs | Pass | View only |
| Support | Pass | View only |
| Notifications | Pass | View only |
| Campaigns (broadcasts) | Pass | View only |
| Reports | Pass | report checks |
| Settings | Pass | RPC test (simulated) |
| Roles & Admins | Pass | View only |
| Audit Logs | Pass | View only |
| System Health | Pass | health checks |
| My account | Pass | View only |

## Missing or limited (needs backend work, so not changed)
1. **Force Join** does not exist: no page, setting or backend support.
2. **Telegram bot management** has no page of its own. Status is shown under Provider Sync. Broadcasts are handled by Campaigns and Notifications.
3. **Order history filters** are status and search only. A date range or service filter needs a new parameter on the orders endpoint.
4. Items marked Pending or In Progress in ROADMAP.md are still open.
