# Telegram bot and Mini App
## Bot
1. In Telegram open **@BotFather**, send `/newbot`, choose a name and a username ending in `bot`.
2. Copy the token into the Railway variable `TELEGRAM_BOT_TOKEN`. Never put it in the code.
3. Set `TELEGRAM_WEBAPP_URL` (or `PUBLIC_BASE_URL`) to `https://your-project.up.railway.app`, with no path.
4. Redeploy. At start-up the app registers the webhook, `/start`, `/help` and the **Open app** menu button.
   The deploy log should not show `telegram ... rejected` or `telegram bot inactive`.
5. Send `/start` to your bot and tap **Open AUREVAN SMM**.

## Mini App (optional BotFather extras)
- `/mybots` > your bot > **Bot Settings > Configure Mini App**: enable it with the same URL to get an
  "Open" button on the bot profile. `/newapp` creates a direct link `t.me/YourBot/yourapp`.
- `/setdescription`, `/setuserpic` for branding (`web/aurevan-logo.png`).

## How accounts work
- The server verifies Telegram's signed `initData` with your bot token and rejects anything older than 24 hours.
- First time: the person signs in or registers, then taps **Link Telegram**. Later openings sign in automatically.
- One Telegram account links to one customer account. Unlink in Settings; changing or resetting the password also unlinks.
- Telegram sign-in gives customer access only, never admin access.
- Linked users get notifications as bot messages. `/start` ref links keep the referral code.

Test on real Android, iOS and Desktop Telegram after deploying; only a simulated Telegram was tested here.
