'use strict';
/* Reseller portal, developer documentation, sessions and help. Uses the helpers in app.js. */

const apiBase = () => location.origin + '/api/v2';

function table(columns, rows, emptyText) {
  if (!rows.length) return empty(emptyText);
  return h('div', { class: 'table' }, h('table', {},
    h('thead', {}, h('tr', {}, columns.map(c => h('th', {}, c[0])))),
    h('tbody', {}, rows.map(r => h('tr', {}, columns.map(c => h('td', {}, c[1](r))))))));
}

function portal(d, reload) {
  if (d.status === 'none') {
    const name = field('Business name', { maxlength: 80 }), site = field('Website or app (optional)', { maxlength: 200 });
    const use = field('How will you use the API?', { type: 'textarea', maxlength: 1000 });
    return [card(title('Resell with our API'), muted('Connect your own website or bot. Requests are reviewed by our team before keys can be created.'),
      name.el, site.el, use.el, action('Request API access', async () => {
        await post('/reseller/apply', { name: name.value, website: site.value, description: use.value }); await reload();
      })), h('a', { class: 'button secondary', href: '#api-docs' }, 'Read the API documentation')];
  }
  if (d.status !== 'active') {
    return [card(h('div', { class: 'line' }, title(d.name), badge(d.status)), muted(d.status === 'pending' ? 'Your request is waiting for review.' : 'API access is not active. Contact support.')),
      h('a', { class: 'button secondary', href: '#api-docs' }, 'API documentation')];
  }
  const password = field('Account password (needed for key and IP changes)', { type: 'password', autocomplete: 'current-password' });
  const confirmed = () => ({ password: password.input.value });
  const newKey = rotate => action(rotate ? 'Regenerate (revokes all current keys)' : 'Create API key', async () => {
    const { key } = await post('/reseller/keys', { ...confirmed(), rotate });
    dialog(h('h3', {}, 'Your new API key'), h('p', { class: 'warning' }, 'Copy it now. It cannot be shown again.'), h('p', { class: 'address' }, key),
      copyButton('Copy key', key), h('button', { class: 'secondary', onclick: () => { closeDialog(); reload(); } }, 'I have saved it'));
  }, rotate ? 'secondary' : null);
  const active = d.keys.filter(k => !k.revoked_at);
  const ips = field('Allowed IP addresses (blank = any)', { value: d.allowed_ips, maxlength: 1000, placeholder: '203.0.113.5, 198.51.100.0/24' });
  const amount = field('Amount in USD', { inputmode: 'decimal' });
  return [
    h('div', { class: 'card hero' }, muted('API balance'), figure(d.balance, usd, 'money'), h('a', { class: 'button', href: '#api-docs' }, 'API documentation')),
    h('div', { class: 'stats' }, [['API orders', d.total_orders], ['API spending', d.total_spending, usd], ['Requests per minute', d.rate_per_minute]]
      .map(([k, v, format]) => card(figure(v, format), muted(k)))),
    d.usage.length ? chart('API requests per day', d.usage.map(u => [u.day.slice(5), Number(u.calls)])) : null,
    card(title('API keys'), d.keys.map(k => h('div', { class: 'line' },
      h('span', {}, `${k.prefix}… · ${k.revoked_at ? 'revoked' : k.last_used_at ? 'last used ' + date(k.last_used_at) : 'never used'}`),
      !k.revoked_at && h('button', { class: 'secondary', onclick: async e => {
        e.target.disabled = true;
        try { await post(`/reseller/keys/${k.id}/revoke`, confirmed()); await reload(); } catch (x) { dialog(errorText(x.message), h('button', { onclick: closeDialog }, 'Close')); e.target.disabled = false; }
      } }, 'Revoke'))), password.el, newKey(false), active.length ? newKey(true) : null),
    card(title('IP whitelist'), ips.el, action('Save IP addresses', async () => { await post('/reseller/ips', { ...confirmed(), allowed_ips: ips.value }); await reload(); }, 'secondary')),
    card(title('Add API funds (USDT BEP20)'), amount.el, action('Continue', async () => {
      const deposit = await post('/reseller/deposits', { amount: amount.value }); location.hash = '#api-deposit/' + deposit.id;
    }), d.deposits.map(x => h('a', { class: 'line', href: '#api-deposit/' + x.id }, h('span', {}, `#${x.id} · ${x.pay_amount} USDT`), badge(x.status)))),
    h('h3', { class: 'section' }, 'API orders'), table([['ID', r => r.id], ['Service', r => r.service_name], ['Qty', r => r.quantity], ['Charge', r => usd(r.charge)], ['Status', r => badge(r.status)]], d.orders, 'No API orders yet.'),
    h('h3', { class: 'section' }, 'API transactions'), table([['Date', r => date(r.created_at)], ['Detail', r => r.description], ['Amount', r => usd(r.amount)], ['Balance', r => cash(r.balance_after)]], d.transactions, 'No transactions yet.'),
    h('h3', { class: 'section' }, 'Request log'), table([['Time', r => date(r.created_at)], ['Action', r => r.action], ['Result', r => r.ok ? 'OK' : r.code], ['IP', r => r.ip]], d.requests, 'No requests yet.'),
  ];
}

/* ---------- Developer documentation (mirrors backend/app/routes/reseller.py) ---------- */
const DOCS = [
  ['Services', 'services', 'No parameters.', [], '[{"service":1,"name":"Example","type":"Default","category":"Followers","rate":"1.500000","min":"100","max":"10000","refill":true,"cancel":true,"dripfeed":false}]'],
  ['Add order', 'add', 'service, link, quantity. Optional: runs and interval (drip-feed), request_id (safe retries, recommended).', ['service=1', 'link=https://example.com/p/1', 'quantity=1000', 'request_id=shop-000123'], '{"order":812}'],
  ['Order status', 'status', 'order', ['order=812'], '{"charge":"1.500000","start_count":"3572","status":"Partial","remains":"157","currency":"USD"}'],
  ['Multiple order status', 'multi_status', 'orders: up to 100 IDs, comma separated.', ['orders=812,813'], '{"812":{"status":"Completed"},"813":{"error":"Incorrect order ID"}}'],
  ['Refill', 'refill', 'order', ['order=812'], '{"refill":5}'],
  ['Multiple refill', 'multi_refill', 'orders', ['orders=812,813'], '[{"order":812,"refill":5},{"order":813,"refill":{"error":"..."}}]'],
  ['Refill status', 'refill_status', 'refill', ['refill=5'], '{"status":"Completed"}'],
  ['Multiple refill status', 'multi_refill_status', 'refills', ['refills=5,6'], '[{"refill":5,"status":"Pending"},{"refill":"6","error":"Refill not found"}]'],
  ['Cancel', 'cancel', 'orders', ['orders=812,813'], '[{"order":812,"cancel":1},{"order":813,"cancel":{"error":"..."}}]'],
  ['Balance', 'balance', 'No parameters.', [], '{"balance":"90.000000","currency":"USD"}'],
  ['Transactions', 'transactions', 'Optional: page (100 per page).', ['page=1'], '[{"id":9,"type":"order_payment","amount":"-2.000000","balance_after":"98.000000","description":"Order #812"}]'],
  ['Create deposit', 'deposit', 'amount in USD', ['amount=100'], '{"deposit":7,"status":"Pending","pay_amount":"100.0042","address":"0x...","network":"BNB Smart Chain (BEP20)"}'],
  ['Submit deposit hash', 'deposit_submit', 'deposit, tx_hash. Send exactly pay_amount first.', ['deposit=7', 'tx_hash=0x...'], '{"deposit":7,"status":"Verifying"}'],
  ['Deposit status', 'deposit_status', 'deposit', ['deposit=7'], '{"deposit":7,"status":"Confirmed","credited_amount":"100.004200"}'],
];
const ERRORS = [['invalid_key', 'Key missing, wrong or revoked'], ['suspended', 'Account not active'], ['ip_not_allowed', 'IP not on your whitelist'],
  ['rate_limited', 'Too many requests; wait a minute'], ['usage_limit', 'Daily order or spending limit reached'], ['insufficient_funds', 'Add API funds'],
  ['invalid', 'A parameter is missing or out of range'], ['duplicate', 'request_id reused with different values'], ['not_found', 'Unknown ID'],
  ['not_eligible', 'Refill or cancel not available'], ['maintenance', 'Ordering is paused'], ['unknown_action', 'Check the action name'], ['server_error', 'Check order status before retrying']];

/** Colours strings, keys and numbers without ever inserting HTML. */
function code(text) {
  const parts = text.split(/("(?:[^"\\]|\\.)*"\s*:?|\b\d+(?:\.\d+)?\b|\btrue\b|\bfalse\b|--[a-z-]+)/g);
  return h('pre', {}, h('code', {}, parts.map((p, i) => i % 2 ? h('span', { class: p.endsWith(':') ? 'k' : p.startsWith('"') ? 's' : p.startsWith('--') ? 'k' : 'n' }, p) : p)));
}
const sample = (text) => h('div', { class: 'stack' }, code(text), copyButton('Copy', text));

function apiDocs() {
  const curl = (action, params) => `curl -X POST ${apiBase()} \\\n  --data key=YOUR_KEY \\\n  --data action=${action}` + params.map(p => ` \\\n  --data "${p}"`).join('');
  return [
    card(title('Base URL'), sample(apiBase())),
    card(title('Authentication'), muted('Send a form-encoded POST (not JSON) with your key and an action. Create the key on the Reseller API page and use it only from your server, never from a browser or app.')),
    card(title('Pricing and limits'), muted('The services action returns your own USD price per 1000 units. That price is deducted from your API balance; you set your own retail prices. Your requests-per-minute and daily limits are set on your account. Errors return HTTP 200 with an error and a code.')),
    DOCS.map(([name, action, params, values, response]) => h('details', { class: 'card' }, h('summary', {}, h('b', {}, name), h('code', {}, action)),
      muted('Parameters: ' + params), sample(curl(action, values)), muted('Example response'), code(response))),
    card(title('Error codes'), code('{"error":"Insufficient wallet balance","code":"insufficient_funds"}'), table([['Code', r => r[0]], ['Meaning', r => r[1]]], ERRORS, '')),
  ];
}

Object.assign(screens, {
  api: ['Reseller API', () => load('/reseller', portal)],
  'api-docs': ['API documentation', apiDocs],
  'api-deposit': ['API deposit', id => depositDetail(id, '/reseller/deposits', '#api')],
  sessions: ['Active sessions', () => load('/sessions', (d, reload) => [
    d.items.map(s => card(h('div', { class: 'line' }, h('span', {}, s.ip || 'Unknown address'), s.current ? badge('This device') : null), muted('Signed in ' + date(s.created_at)))),
    d.items.length > 1 && action('Sign out all other devices', async () => { await post('/sessions/revoke-others'); await reload(); }, 'secondary'),
  ])],
  help: ['Help center', () => [
    [['How do I add funds?', 'Open Add funds, enter an amount, send exactly the USDT amount shown on BNB Smart Chain (BEP20), then paste the transaction hash.'],
      ['My deposit is not credited', 'Check the status on the deposit. It needs several confirmations. A different amount or network is not credited automatically; contact support with the hash.'],
      ['Where is my order?', 'Open Orders for the current status. Refill and cancel appear when the service supports them.'],
      ['How do refunds work?', 'Canceled, failed and partly delivered orders are refunded to your wallet for the undelivered part.']]
      .map(([q, a]) => h('details', { class: 'card' }, h('summary', {}, h('b', {}, q)), h('p', {}, a))),
    menu([['support', 'Contact support', 'help'], ['page/about', 'About', 'star'], ['page/terms', 'Terms and conditions', 'list'], ['page/privacy_policy', 'Privacy policy', 'shield']]),
  ]],
});
