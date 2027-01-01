'use strict';
const $ = s => document.querySelector(s);
const store = {
  get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v ? sessionStorage.setItem(k, v) : sessionStorage.removeItem(k); } catch { /* unavailable */ } },
};
const BASE = window.AUREVAN_API_BASE || '';
let access = store.get('a'), refreshToken = store.get('r'), me = null, refreshing = null;

function setTokens(t) {
  access = t ? t.access_token : null;
  refreshToken = t ? t.refresh_token : null;
  store.set('a', access); store.set('r', refreshToken);
}

async function api(path, body, retried) {
  const headers = {};
  if (access) headers.Authorization = 'Bearer ' + access;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(BASE + '/api/admin' + path, { method: body === undefined ? 'GET' : 'POST', headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch { throw new Error('Network error. Check your connection and retry.'); }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !retried && path !== '/login' && refreshToken) {
    // One refresh shared by all waiting requests: refresh tokens are single use.
    refreshing = refreshing || fetch(BASE + '/api/admin/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: refreshToken }) })
      .then(async r => { setTokens(r.ok ? await r.json() : null); }).finally(() => { refreshing = null; });
    await refreshing;
    if (access) return api(path, body, true);
  }
  if (res.status === 401 && path !== '/login') { setTokens(null); showLogin(); }
  if (!res.ok) throw new Error(data.error?.message || 'Request failed');
  return data;
}

// DOM builder. Text is always inserted as text, never as HTML.
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...children.flat().filter(c => c != null && c !== false).map(c => c instanceof Node ? c : String(c)));
  return el;
}

function toast(message, bad) {
  const t = $('#toast');
  t.textContent = message;
  t.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(t.timer);
  t.timer = setTimeout(() => { t.className = ''; }, 4500);
}

async function run(fn, done) {
  try { await fn(); if (done) toast(done); } catch (e) { toast(e.message, true); }
}

const button = (label, fn, cls) => h('button', { type: 'button', class: cls, onclick: async e => { const b = e.currentTarget; b.disabled = true; await run(fn); b.disabled = false; } }, label);
const date = v => v ? new Date(v).toLocaleString() : '—';
const usd = v => v == null ? '—' : '$' + Number(v).toFixed(Math.abs(v) < 1 && v != 0 ? 4 : 2);

function table(columns, rows) {
  if (!rows.length) return h('div', { class: 'table' }, h('div', { class: 'empty' }, 'Nothing to show yet.'));
  return h('div', { class: 'table' }, h('table', {},
    h('thead', {}, h('tr', {}, columns.map(c => h('th', {}, c[0])))),
    h('tbody', {}, rows.map(r => h('tr', {}, columns.map(c => {
      const v = typeof c[1] === 'function' ? c[1](r) : r[c[1]];
      return h('td', {}, v == null || v === '' ? '—' : v);
    }))))));
}

function openModal(title, ...content) {
  $('#modal-body').replaceChildren(h('div', { class: 'toolbar' }, h('h3', {}, title), button('Close', () => $('#modal').close())), ...content);
  if (!$('#modal').open) $('#modal').showModal();
}

/* fields: [name, label, type, value, options] */
function form(fields, submitLabel, onSubmit) {
  const el = h('form', { class: 'grid' }, fields.map(([name, label, type = 'text', value, options]) => {
    if (type === 'checkbox') return h('label', { class: 'check' }, h('input', { type, name, checked: !!value }), label);
    let input;
    if (type === 'select') input = h('select', { name }, options.map(o => { const [v, t] = Array.isArray(o) ? o : [o, o]; return h('option', { value: v, selected: String(v) === String(value) }, t); }));
    else if (type === 'textarea') input = h('textarea', { name }, value ?? '');
    else input = h('input', { name, type, value: value ?? '', autocomplete: type === 'password' ? 'new-password' : 'off' });
    return h('label', { class: type === 'textarea' ? 'wide' : null }, label, input);
  }), h('button', { class: 'primary' }, submitLabel));
  el.addEventListener('submit', async e => {
    e.preventDefault();
    const out = {};
    for (const i of el.elements) if (i.name) out[i.name] = i.type === 'checkbox' ? i.checked : i.value;
    const b = el.querySelector('button.primary'); b.disabled = true;
    await run(() => onSubmit(out), 'Saved');
    b.disabled = false;
  });
  return el;
}

/* A searchable, filterable, paged list. */
function list({ path, columns, filters = [], search = true, extra }) {
  const state = { page: 1, limit: 25 };
  const holder = h('div'), pager = h('div', { class: 'toolbar' });
  async function load() {
    holder.replaceChildren(h('div', { class: 'empty' }, 'Loading…'));
    try {
      const qs = new URLSearchParams(Object.entries(state).filter(([, v]) => v !== ''));
      const data = await api(path + '?' + qs);
      holder.replaceChildren(table(columns(load), data.items));
      pager.replaceChildren(
        h('button', { disabled: state.page === 1, onclick: () => { state.page--; load(); } }, 'Previous'),
        h('span', { class: 'muted' }, 'Page ' + state.page),
        h('button', { disabled: data.items.length < state.limit, onclick: () => { state.page++; load(); } }, 'Next'));
    } catch (e) { holder.replaceChildren(h('div', { class: 'empty' }, e.message + ' ', button('Retry', load))); }
  }
  const bar = h('div', { class: 'toolbar' },
    search && h('input', { type: 'search', placeholder: 'Search…', onchange: e => { state.q = e.target.value; state.page = 1; load(); } }),
    filters.map(([name, options]) => h('select', { onchange: e => { state[name] = e.target.value; state.page = 1; load(); } }, options.map(([v, t]) => h('option', { value: v }, t)))),
    extra && extra(load));
  load();
  return [bar, holder, pager];
}

const ORDER_STATUSES = ['Pending', 'Processing', 'In Progress', 'Completed', 'Partial', 'Canceled', 'Failed'];
const statusFilter = (all) => ['status', [['', 'All statuses'], ...all.map(s => [s, s])]];

function paymentCard(p, card) {
  const from = key => ({ admin: 'saved here', railway: 'Railway variable', missing: 'not set' })[p.sources[key]];
  const result = h('div');
  const reset = form([['password', 'Your password', 'password']], 'Use Railway variables', async v => { await api('/payment/reset', v); render(); });
  return card('Payment settings (receive only)',
    h('p', {}, h('span', { class: 'badge ' + (p.ready ? 'good' : 'bad') }, p.ready ? 'Deposits ready' : 'Deposits not ready'), ' ', p.network),
    p.problems.map(x => h('p', { class: 'error' }, x)),
    table([['Setting', 'name'], ['In use', 'value'], ['Source', 'source']], [
      { name: 'Receiving address', value: p.receiving_address, source: from('address') },
      { name: 'USDT contract', value: p.usdt_contract, source: from('contract') },
      { name: 'BSC RPC URL', value: p.rpc_configured ? 'configured' : '', source: from('rpc') },
      { name: 'Confirmations', value: String(p.confirmations), source: from('confirmations') }]),
    button('Test RPC connection', async () => {
      const r = await api('/payment/test', {});
      result.replaceChildren(table([['Check', 'name'], ['Result', c => c.ok ? 'OK' : 'Problem'], ['Detail', 'detail']], r.checks));
    }), result,
    h('p', { class: 'muted' }, 'A value saved here replaces the Railway variable. Leave a field unchanged to keep what is in use.'),
    form([['receiving_address', 'Public receiving address', 'text', p.receiving_address], ['rpc_url', 'BSC RPC URL (blank keeps)', 'password'], ['confirmations', 'Confirmations required', 'number', p.confirmations], ['password', 'Your password', 'password']], 'Save', async v => { await api('/payment', v); render(); }),
    Object.values(p.sources).includes('admin') && reset);
}

const ICONS = {
  dashboard: 'M4 13h6V4H4zM14 20h6V4h-6zM4 20h6v-3H4z', customers: 'M9 11a4 4 0 100-8 4 4 0 000 8zM2 21a7 7 0 0114 0M17 4a3.500 3.500 0 010 7M18 14a6 6 0 014 7',
  orders: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01', services: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  deposits: 'M12 3v12M7 10l5 5 5-5M4 20h16', promos: 'M3 11V4h7l11 11-7 7zM7.500 8h.01', referrals: 'M12 7v14M4 11h16v10H4zM3 7h18v4H3zM12 7S8 1 7 4s5 3 5 3zm0 0s4-6 5-3-5 3-5 3z',
  loyalty: 'M12 3l2.800 5.700 6.200.900-4.500 4.400 1.100 6.200L12 17.300l-5.600 2.900 1.100-6.200L3 9.600l6.200-.900z', tickets: 'M4 5h16v11H9l-5 4z',
  notifications: 'M6 16V11a6 6 0 1112 0v5l2 2H4zM10 21h4', resellers: 'M8 9l-5 3 5 3M16 9l5 3-5 3M14 5l-4 14', campaigns: 'M3 10v4h4l9 5V5l-9 5zM19 9v6',
  integration: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 01-12 0zM12 17v4', settings: 'M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6',
  admins: 'M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6z', logs: 'M6 3h9l4 4v14H6zM9 12h7M9 16h7', account: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', ICONS[name] || ICONS.dashboard); svg.append(path);
  return svg;
}

const pages = {
  dashboard: ['Dashboard', 'dashboard.view', async () => {
    const holder = h('div', { id: 'view' });
    async function load(days) {
      const d = await api('/dashboard?days=' + days);
      const max = Math.max(1, ...d.daily.map(x => +x.sales));
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('class', 'chart'); svg.setAttribute('viewBox', `0 0 ${Math.max(d.daily.length, 14) * 10} 100`); svg.setAttribute('preserveAspectRatio', 'none');
      d.daily.forEach((x, i) => {
        const r = document.createElementNS(svg.namespaceURI, 'rect');
        const height = Math.max(1, +x.sales / max * 98);
        for (const [k, v] of Object.entries({ x: i * 10 + 1, y: 100 - height, width: 8, height })) r.setAttribute(k, v);
        const t = document.createElementNS(svg.namespaceURI, 'title'); t.textContent = `${x.day}: ${usd(x.sales)}, ${x.orders} orders`;
        r.append(t); svg.append(r);
      });
      holder.replaceChildren(
        h('div', { class: 'toolbar' }, h('select', { onchange: e => run(() => load(e.target.value)) }, [1, 7, 30, 90, 365].map(n => h('option', { value: n, selected: n == days }, n === 1 ? 'Last 24 hours' : `Last ${n} days`))),
          h('span', { class: 'muted' }, 'Total users is all-time; other figures follow the date filter.')),
        h('div', { class: 'stats' }, [['Total users', d.users], ['Active users', d.active_users], ['Orders', d.orders], ['Pending', d.pending], ['Processing', d.processing], ['Completed', d.completed], ['Canceled', d.canceled], ['Deposits', usd(d.deposits)], ['Customer spending', usd(d.spending)], ['Sales', usd(d.sales)], ['Est. gross margin', usd(d.gross_margin)], ['Orders to review', d.needs_review], ['Ledger mismatches', d.ledger_mismatches]]
          .map(([k, v]) => h('div', { class: 'card stat' }, h('span', { class: 'muted' }, k), h('b', {}, v)))),
        h('p', { class: 'muted' }, 'Gross margin is sales minus service cost. It is not net profit: fees, hosting and other expenses are not deducted.'),
        h('div', { class: 'card' }, h('h3', {}, 'Sales per day'), d.daily.length ? svg : h('div', { class: 'empty' }, 'No orders in this period.')),
        h('h3', {}, 'Recent activity'), table([['Action', 'action'], ['Target', 'target'], ['By', 'actor_kind'], ['When', r => date(r.created_at)]], d.recent));
    }
    await load(30);
    return [holder];
  }],

  customers: ['Customers', 'customers.view', () => list({ path: '/customers', columns: reload => [['ID', 'id'], ['Email', 'email'], ['Name', 'name'], ['Balance', r => usd(r.balance)], ['Status', 'status'], ['Joined', r => date(r.created_at)], ['', r => button('Open', () => customerModal(r.id, reload))]] })],

  orders: ['Orders', 'orders.view', () => list({ path: '/orders', filters: [statusFilter(ORDER_STATUSES), ['problems', [['', 'All orders'], ['true', 'Failed or needs review']]]],
    columns: reload => [['ID', 'id'], ['Customer', 'email'], ['Service', 'service_name'], ['Qty', 'quantity'], ['Charge', r => usd(r.charge)], ['Status', 'status'], ['Problem', 'sync_problem'], ['Created', r => date(r.created_at)], ['', r => button('Open', () => orderModal(r.id, reload))]] })],

  services: ['Services', 'services.manage', () => {
    const selected = new Set();
    return list({ path: '/services',
      extra: reload => [button('Bulk update', () => openModal(`Update ${selected.size} services`, form(
        [['markup_percent', 'Markup % (blank keeps)', 'number'], ['markup_fixed', 'Fixed markup per 1000 (blank keeps)', 'number'], ['enabled', 'Availability', 'select', '', [['', 'Keep'], ['yes', 'Enable'], ['no', 'Disable']]]], 'Apply', async v => {
          const changes = {};
          if (v.markup_percent !== '') changes.markup_percent = v.markup_percent;
          if (v.markup_fixed !== '') changes.markup_fixed = v.markup_fixed;
          if (v.enabled) changes.enabled = v.enabled === 'yes';
          await api('/services/bulk', { ids: [...selected], changes }); selected.clear(); $('#modal').close(); reload();
        }))), button('Categories', categoriesModal)],
      columns: reload => [['', r => h('input', { type: 'checkbox', checked: selected.has(r.id), onchange: e => e.target.checked ? selected.add(r.id) : selected.delete(r.id) })],
        ['ID', 'id'], ['Name', 'display_name'], ['Category', 'category'], ['Cost/1000', r => usd(r.cost_per_1000)], ['Price/1000', r => usd(r.price_per_1000)], ['Gross margin', r => usd(r.margin_per_1000)],
        ['State', r => !r.available ? 'Unavailable' : !r.orderable ? 'Unsupported type' : r.enabled ? 'Enabled' : 'Disabled'], ['', r => button('Edit', () => serviceModal(r, reload))]] });
  }],

  deposits: ['Deposits', 'deposits.view', () => list({ path: '/deposits', filters: [statusFilter(['Pending', 'Verifying', 'Confirmed', 'Rejected', 'Failed'])],
    columns: reload => [['ID', 'id'], ['Customer', 'email'], ['Expected', 'pay_amount'], ['Received', 'received_amount'], ['Status', 'status'], ['Reason', 'reason'], ['Hash', 'tx_hash'], ['Verified', r => date(r.verified_at)], ['', r => button('Open', () => depositModal(r, reload))]] })],

  promos: ['Promo codes', 'promos.manage', () => list({ path: '/promos', search: false, extra: reload => button('New code', () => promoModal({}, reload), 'primary'),
    columns: reload => [['Code', 'code'], ['Type', 'kind'], ['Value', 'value'], ['Used', r => `${r.used}${r.usage_limit ? ' / ' + r.usage_limit : ''}`], ['Expires', r => date(r.expires_at)], ['Active', r => r.active ? 'Yes' : 'No'],
      ['', r => h('div', { class: 'toolbar' }, button('Edit', () => promoModal(r, reload)), button('History', async () => {
        const d = await api(`/promos/${r.id}/history`);
        openModal(r.code + ' redemptions', table([['Customer', 'email'], ['Order', 'order_id'], ['Discount', x => usd(x.discount)], ['Released', x => x.released ? 'Yes' : 'No'], ['When', x => date(x.created_at)]], d.items));
      }))]] })],

  referrals: ['Referrals', 'referrals.manage', async () => {
    const { stats } = await api('/referrals');
    return [h('div', { class: 'stats' }, Object.entries(stats).map(([k, v]) => h('div', { class: 'card stat' }, h('span', { class: 'muted' }, k), h('b', {}, v)))),
      h('p', { class: 'muted' }, 'Reward amount, eligibility and limits are under Settings.'),
      ...list({ path: '/referrals', search: false, columns: reload => [['Referrer', 'referrer'], ['Invited', 'referee'], ['Flag', 'flag'], ['Reward', r => usd(r.amount)], ['Joined', r => date(r.created_at)],
        ['', r => button(r.blocked ? 'Unblock' : 'Block rewards', async () => { await api('/referrals/' + r.referee_id, { blocked: !r.blocked }); reload(); })]] })];
  }],

  loyalty: ['Loyalty', 'loyalty.manage', () => [h('div', { class: 'card' }, h('h3', {}, 'Bonus campaign'), h('p', { class: 'muted' }, 'Gives every active customer the same points once per campaign name. Earning, redemption and tier rules are under Settings.'),
    form([['name', 'Campaign name'], ['points', 'Points', 'number']], 'Award', async v => { const r = await api('/loyalty/campaign', v); toast(`Awarded to ${r.awarded} customers`); })),
    ...list({ path: '/loyalty', search: false, columns: () => [['Customer', 'email'], ['Points', 'points'], ['Description', 'description'], ['When', r => date(r.created_at)]] })]],

  tickets: ['Support', 'support.manage', () => list({ path: '/tickets', filters: [statusFilter(['Open', 'Answered', 'Waiting', 'Closed'])],
    columns: reload => [['ID', 'id'], ['Customer', 'email'], ['Category', 'category'], ['Subject', 'subject'], ['Status', 'status'], ['Assigned', 'assigned'], ['Updated', r => date(r.updated_at)], ['', r => button('Open', () => ticketModal(r.id, reload))]] })],

  notifications: ['Notifications', 'notifications.manage', () => {
    let reload;
    const lists = list({ path: '/notifications', search: false, extra: r => { reload = r; }, columns: () => [['Type', 'kind'], ['Title', 'title'], ['Message', 'body'], ['To', r => r.user_id || 'Everyone'], ['Sent', r => date(r.created_at)]] });
    return [h('div', { class: 'card' }, form([['kind', 'Type', 'select', 'announcement', ['announcement', 'promotion', 'maintenance', 'system']], ['user_id', 'Customer ID (blank = everyone)', 'number'], ['title', 'Title'], ['body', 'Message', 'textarea']], 'Send',
      async v => { await api('/notifications', v); reload(); })), ...lists];
  }],

  resellers: ['API Resellers', 'resellers.manage', () => [
    h('p', { class: 'muted' }, `Application form: ${BASE || location.origin}/reseller · API endpoint: ${BASE || location.origin}/api/v2`),
    h('div', { class: 'toolbar' }, button('Usage report (30 days)', async () => {
      const d = await api('/resellers/usage?limit=100');
      openModal('API usage, last 30 days', table([['Reseller', 'name'], ['Calls', 'calls'], ['Errors', 'errors'], ['Last used', 'last_day']], d.items));
    })),
    ...list({ path: '/resellers', filters: [statusFilter(['pending', 'active', 'suspended', 'rejected'])],
      columns: reload => [['ID', 'id'], ['Name', 'name'], ['Email', 'email'], ['Balance', r => usd(r.balance)], ['Status', 'status'], ['Applied', r => date(r.created_at)], ['', r => button('Open', () => resellerModal(r.id, reload))]] })]],

  campaigns: ['Campaigns', 'campaigns.manage', () => {
    let reload;
    const lists = list({ path: '/campaigns', search: false, extra: r => { reload = r; }, columns: r => [['ID', 'id'], ['Title', 'title'], ['Target', 'segment'], ['Channels', 'channels'], ['Status', 'status'], ['Scheduled', c => date(c.scheduled_at)], ['Sent', c => `${c.sent} / ${c.total}`], ['Failed', 'failed'], ['Skipped', 'skipped'],
      ['', c => h('div', { class: 'toolbar' },
        ['draft', 'scheduled'].includes(c.status) && button('Edit', () => openModal('Edit campaign', campaignForm(c, () => { $('#modal').close(); r(); }))),
        ['draft', 'scheduled', 'sending'].includes(c.status) && button('Cancel', async () => { await api(`/campaigns/${c.id}/cancel`, {}); r(); }, 'danger'),
        (c.failed > 0 || c.skipped > 0) && button('Problems', async () => openModal('Not delivered', table([['Customer', 'email'], ['Channel', 'channel'], ['Status', 'status'], ['Attempts', 'attempts'], ['Error', 'error']], (await api(`/campaigns/${c.id}/failures`)).items))))]] });
    return [h('div', { class: 'card' }, h('h3', {}, 'New campaign'), h('p', { class: 'muted' }, 'Only customers with notifications on receive promotions. Email also needs their opt-in and a verified address.'), campaignForm({ channels: 'inapp' }, () => reload())), ...lists];
  }],

  integration: ['Integration Status', 'integration.manage', async () => {
    const d = await api('/integration');
    const yes = v => v ? 'configured' : 'not configured';
    return [h('div', { class: 'card' }, h('h3', {}, 'API Connection'),
      h('p', {}, `Service integration: ${yes(d.configured)} · Available services: ${d.services}`),
      h('p', { class: 'muted' }, 'Credentials are set only in the server environment variables.'),
      h('div', { class: 'toolbar' }, button('Check connection status', async () => { const r = await api('/integration/check', {}); toast(r.connected ? 'Connected' : 'Not connected: ' + r.reason, !r.connected); }),
        button('Service Synchronization', async () => { const r = await api('/integration/sync', {}); toast(`Received ${r.received}, new ${r.added}, skipped ${r.skipped}`); render(); }, 'primary'))),
      h('div', { class: 'card' }, h('h3', {}, 'Telegram and email'),
        h('p', {}, `Telegram messages: ${yes(d.push_configured)} · Email: ${yes(d.email_configured)} · Linked chats: ${d.devices}`),
        table([['Telegram delivery', 'status'], ['Count', 'n']], d.push_stats)),
      h('h3', {}, 'Recent operations'), table([['Operation', 'action'], ['Result', r => r.ok ? 'OK' : r.code], ['When', r => date(r.created_at)]], d.events)];
  }],

  settings: ['Settings', 'settings.manage', async () => {
    const [s, p] = await Promise.all([api('/settings'), api('/payment')]);
    const save = fields => form(fields, 'Save', v => api('/settings', v));
    const card = (title, ...c) => h('div', { class: 'card' }, h('h3', {}, title), ...c);
    return [
      card('Maintenance mode', h('p', {}, s.maintenance ? 'ON: customers cannot order or deposit.' : 'Off'),
        form([['enabled', 'Maintenance enabled', 'checkbox', s.maintenance], ['message', 'Message shown to customers', 'text', s.maintenance_message]], 'Apply', async v => { await api('/maintenance', v); render(); })),
      paymentCard(p, card),
      card('Pricing and deposits', save([['default_markup_percent', 'Default markup %', 'number', s.default_markup_percent], ['cost_to_usd_rate', 'Cost currency → USD rate (if not USD)', 'text', s.cost_to_usd_rate], ['min_deposit', 'Minimum deposit USD', 'text', s.min_deposit], ['max_deposit', 'Maximum deposit USD', 'text', s.max_deposit]])),
      card('Referral rules', save([['referral_enabled', 'Enabled', 'checkbox', s.referral_enabled], ['referral_reward', 'Reward USD', 'text', s.referral_reward], ['referral_min_order', 'Minimum completed order USD', 'text', s.referral_min_order], ['referral_max_rewards', 'Maximum rewards per referrer', 'number', s.referral_max_rewards]])),
      card('Loyalty rules', save([['loyalty_enabled', 'Enabled', 'checkbox', s.loyalty_enabled], ['loyalty_points_per_usd', 'Points earned per USD', 'text', s.loyalty_points_per_usd], ['loyalty_points_per_usd_redeem', 'Points that equal $1', 'number', s.loyalty_points_per_usd_redeem], ['loyalty_min_redeem', 'Minimum redemption', 'number', s.loyalty_min_redeem], ['loyalty_daily_redeem_limit', 'Daily redemption limit', 'number', s.loyalty_daily_redeem_limit], ['loyalty_expiry_days', 'Expiry days (0 = never)', 'number', s.loyalty_expiry_days]]),
        h('p', { class: 'muted' }, 'Tiers: one per line as Name:lifetime points'),
        form([['tiers', 'Tiers', 'textarea', s.loyalty_tiers.map(t => `${t.name}:${t.min_points}`).join('\n')]], 'Save tiers', v => api('/settings', { loyalty_tiers: v.tiers.split('\n').filter(Boolean).map(l => { const [name, min] = l.split(':'); return { name, min_points: (min || '').trim() }; }) }))),
      card('App content', save([['about', 'About', 'textarea', s.about], ['privacy_policy', 'Privacy policy', 'textarea', s.privacy_policy], ['terms', 'Terms and conditions', 'textarea', s.terms]])),
    ];
  }],

  admins: ['Administrators', 'admins.manage', async () => {
    const d = await api('/admins');
    const edit = a => openModal(a ? a.email : 'New administrator', form(
      [...(a ? [] : [['email', 'Email', 'email']]), ['password', a ? 'New password (blank keeps)' : 'Password (12+ characters)', 'password'], ['role', 'Role', 'select', a?.role || 'support_manager', d.roles], ['active', 'Active', 'checkbox', a ? a.active : true]],
      'Save', async v => { await api('/admins', a ? { ...v, id: a.id } : v); $('#modal').close(); render(); }));
    return [h('div', { class: 'toolbar' }, button('New administrator', () => edit(), 'primary')), table([['Email', 'email'], ['Role', 'role'], ['Active', a => a.active ? 'Yes' : 'No'], ['Created', a => date(a.created_at)], ['', a => button('Edit', () => edit(a))]], d.items)];
  }],

  logs: ['Security logs', 'logs.view', () => list({ path: '/logs', columns: () => [['When', r => date(r.created_at)], ['Actor', r => `${r.actor_kind} ${r.actor_id ?? ''}`], ['Action', 'action'], ['Target', 'target'], ['Detail', 'detail'], ['IP', 'ip']] })],

  account: ['My account', null, () => [h('div', { class: 'card' }, h('p', {}, `${me.email} · ${me.role}`), form([['current_password', 'Current password', 'password'], ['new_password', 'New password', 'password']], 'Change password', v => api('/password', v)))]],
};

function campaignForm(c, done) {
  const has = x => (c.channels || '').split(',').includes(x);
  return form([['title', 'Title', 'text', c.title], ['body', 'Message', 'textarea', c.body],
    ['segment', 'Target group', 'select', c.segment || 'all', [['all', 'All customers'], ['has_ordered', 'Have ordered'], ['never_ordered', 'Never ordered'], ['has_balance', 'Have balance'], ['inactive_30_days', 'No order in 30 days']]],
    ['inapp', 'In-app', 'checkbox', has('inapp')], ['push', 'Telegram', 'checkbox', has('push')], ['email', 'Email', 'checkbox', has('email')],
    ['action', 'Action', 'select', c.status === 'scheduled' ? 'schedule' : 'draft', [['draft', 'Save draft'], ['schedule', 'Schedule'], ['send', 'Send now']]],
    ['scheduled_at', 'Schedule time, UTC (YYYY-MM-DD HH:MM)', 'text', c.scheduled_at ? new Date(c.scheduled_at).toISOString().slice(0, 16).replace('T', ' ') : '']], 'Save campaign', async v => {
    if (v.action === 'send' && !confirm('Send this campaign now?')) return;
    await api('/campaigns', { ...v, id: c.id }); done();
  });
}

async function resellerModal(id, reload) {
  const r = await api('/resellers/' + id);
  const refresh = async () => { reload(); await resellerModal(id, reload); };
  const update = async body => { await api('/resellers/' + id, body); await refresh(); };
  const newKey = async rotate => {
    const { key } = await api(`/resellers/${id}/keys`, { rotate });
    await refresh();
    $('#modal-body').prepend(h('div', { class: 'card' }, h('b', {}, 'Copy this key now. It will not be shown again.'), h('p', { class: 'secret' }, key)));
  };
  const requestId = crypto.randomUUID().slice(0, 36);
  openModal(r.name,
    h('p', {}, `${r.email} · ${r.status} · Balance ${usd(r.balance)}`), h('p', { class: 'muted' }, [r.website, r.description].filter(Boolean).join(' · ')),
    h('div', { class: 'toolbar' },
      r.status !== 'active' && button(r.status === 'suspended' ? 'Activate' : 'Approve', () => update({ status: 'active' }), 'primary'),
      r.status === 'pending' && button('Reject', () => update({ status: 'rejected' }), 'danger'),
      r.status === 'active' && button('Suspend', () => update({ status: 'suspended' }), 'danger')),
    h('h3', {}, 'API keys'),
    r.status === 'active' && h('div', { class: 'toolbar' }, button('Generate key', () => newKey(false), 'primary'), button('Rotate (revoke all, new key)', () => newKey(true))),
    table([['Starts with', 'prefix'], ['Created', k => date(k.created_at)], ['Last used', k => date(k.last_used_at)], ['State', k => k.revoked_at ? 'Revoked' : 'Active'],
      ['', k => !k.revoked_at && button('Revoke', async () => { await api(`/reseller-keys/${k.id}/revoke`, {}); await refresh(); }, 'danger')]], r.keys),
    h('h3', {}, 'Limits and pricing'),
    form([['markup_percent', 'Markup % over cost (blank = retail default)', 'text', r.markup_percent], ['rate_per_minute', 'API requests per minute', 'number', r.rate_per_minute],
      ['daily_order_limit', 'Orders per 24h (blank = none)', 'number', r.daily_order_limit], ['daily_spend_limit', 'Spend USD per 24h (blank = none)', 'text', r.daily_spend_limit],
      ['allowed_ips', 'Allowed IPs / CIDR, comma separated (blank = any)', 'text', r.allowed_ips]], 'Save limits', update),
    form([['service_id', 'Service ID', 'number'], ['price_per_1000', 'Price per 1000 (blank removes)', 'text']], 'Set service price', async v => { await api(`/resellers/${id}/prices`, v); await refresh(); }),
    table([['Service', 'service_id'], ['Name', 'display_name'], ['Price/1000', 'price_per_1000']], r.prices),
    h('h3', {}, 'Wallet adjustment'), form([['amount', 'Amount USD (+/-)', 'text'], ['reason', 'Reason']], 'Apply', async v => {
      if (!confirm(`Apply ${v.amount} USD to ${r.name}?`)) return;
      await api(`/resellers/${id}/adjust`, { ...v, request_id: requestId }); await refresh();
    }),
    h('h3', {}, 'Ledger'), table([['Type', 'type'], ['Amount', 'amount'], ['Balance', 'balance_after'], ['Description', 'description'], ['When', x => date(x.created_at)]], r.ledger),
    h('h3', {}, 'Orders'), table([['ID', 'id'], ['Service', 'service_name'], ['Qty', 'quantity'], ['Charge', 'charge'], ['Refunded', 'refunded'], ['Status', 'status'], ['Problem', 'sync_problem']], r.orders),
    h('p', { class: 'muted' }, 'Reconcile or refund reseller orders from the Orders page.'),
    h('h3', {}, 'Deposits'), table([['ID', 'id'], ['Amount', 'pay_amount'], ['Status', 'status'], ['Hash', 'tx_hash']], r.deposits),
    h('h3', {}, 'API usage'), table([['Day', 'day'], ['Action', 'action'], ['Calls', 'calls'], ['Errors', 'errors']], r.usage));
}

async function download(id, name) {
  const res = await fetch(BASE + '/api/admin/attachments/' + id, { headers: { Authorization: 'Bearer ' + access } });
  if (!res.ok) throw new Error('Download failed');
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}

const can = p => !p || me.permissions.includes(p);

async function customerModal(id, reload) {
  const u = await api('/customers/' + id);
  const update = async body => { await api('/customers/' + id, body); reload(); await customerModal(id, reload); };
  const requestId = crypto.randomUUID().slice(0, 36);
  openModal(u.email,
    h('p', {}, `Balance ${usd(u.balance)} · ${u.status} · referral code ${u.referral_code}`),
    can('customers.manage') && h('div', { class: 'toolbar' },
      button(u.status === 'active' ? 'Suspend' : 'Reactivate', () => update({ status: u.status === 'active' ? 'suspended' : 'active' }), 'danger'),
      button(u.can_order ? 'Block ordering' : 'Allow ordering', () => update({ can_order: !u.can_order })),
      button(u.can_deposit ? 'Block deposits' : 'Allow deposits', () => update({ can_deposit: !u.can_deposit }))),
    can('wallet.manage') && h('div', {}, h('h3', {}, 'Wallet adjustment'), form([['kind', 'Type', 'select', 'admin_adjustment', [['admin_adjustment', 'Correction (+/-)'], ['refund', 'Refund'], ['promo_credit', 'Promotional credit']]], ['amount', 'Amount USD', 'number'], ['reason', 'Reason']], 'Apply', async v => {
      if (!confirm(`Apply ${v.amount} USD to ${u.email}?`)) return;
      await api(`/customers/${id}/adjust`, { ...v, request_id: requestId }); reload(); await customerModal(id, reload);
    })),
    h('h3', {}, 'Ledger'), table([['Type', 'type'], ['Amount', 'amount'], ['Balance', 'balance_after'], ['Description', 'description'], ['Admin', 'admin_id'], ['When', r => date(r.created_at)]], u.ledger),
    h('h3', {}, 'Orders'), table([['ID', 'id'], ['Service', 'service_name'], ['Charge', 'charge'], ['Status', 'status']], u.orders),
    h('h3', {}, 'Deposits'), table([['ID', 'id'], ['Amount', 'pay_amount'], ['Status', 'status'], ['Hash', 'tx_hash']], u.deposits),
    h('h3', {}, 'Referred customers'), table([['Email', 'email'], ['Flag', 'flag'], ['Blocked', r => r.blocked ? 'Yes' : 'No']], u.referred));
  $('#modal input[type=number]')?.setAttribute('step', 'any');
}

async function orderModal(id, reload) {
  const o = await api('/orders/' + id);
  const act = async (action, body = {}) => { await api(`/orders/${id}/${action}`, body); reload(); await orderModal(id, reload); };
  openModal('Order #' + id,
    h('p', {}, `${o.email} · ${o.service_name} · ${o.quantity}`), h('p', {}, o.target),
    h('p', {}, `Charge ${usd(o.charge)} · Refunded ${usd(o.refunded)} · Cost ${usd(o.cost)} · ${o.status}`),
    o.sync_problem && h('p', { class: 'error' }, o.sync_problem),
    can('orders.manage') && o.submit_state === 'unknown' && h('div', { class: 'card' }, h('h3', {}, 'Reconcile submission'),
      h('p', { class: 'muted' }, 'Look for this order in your integration account first. Never refund an order that was actually placed.'),
      form([['reference', 'Order number found (blank if none)'], ['not_placed', 'I checked: it was not placed. Refund it.', 'checkbox']], 'Reconcile', v => act('reconcile', v))),
    can('orders.manage') && o.submit_state === 'accepted' && h('div', { class: 'toolbar' },
      button('Refresh status', () => act('refresh')),
      o.cancel_eligible && !['Completed', 'Partial', 'Canceled', 'Failed'].includes(o.status) && button('Request cancellation', () => act('cancel'), 'danger'),
      o.refill_eligible && o.status === 'Completed' && button('Request refill', () => act('refill'))),
    can('orders.manage') && o.submit_state === 'accepted' && !['Completed', 'Partial', 'Canceled', 'Failed'].includes(o.status) && form(
      [['status', 'Manual status (audited)', 'select', 'Completed', ORDER_STATUSES.slice(1)], ['remains', 'Remaining (Partial only)', 'number'], ['reason', 'Reason']], 'Change status', v => act('status', v)),
    h('h3', {}, 'History'), table([['Status', 'status'], ['Source', 'source'], ['Note', 'note'], ['When', r => date(r.created_at)]], o.history),
    h('h3', {}, 'Refills'), table([['Status', 'status'], ['When', r => date(r.created_at)]], o.refills));
}

function serviceModal(s, reload) {
  openModal('Service ' + s.id, form([['display_name', 'Display name', 'text', s.display_name], ['category_id', 'Category ID', 'number', s.category_id], ['description', 'Description', 'textarea', s.description], ['delivery_info', 'Delivery information', 'text', s.delivery_info],
    ['markup_percent', 'Markup % (blank = default)', 'text', s.markup_percent], ['markup_fixed', 'Fixed markup per 1000', 'text', s.markup_fixed], ['price_override', 'Exact price per 1000 (overrides markup)', 'text', s.price_override],
    ['min_override', `Minimum (source ${s.provider_min})`, 'number', s.min_override], ['max_override', `Maximum (source ${s.provider_max})`, 'number', s.max_override], ['sort', 'Sort order', 'number', s.sort],
    ['enabled', 'Enabled', 'checkbox', s.enabled], ['featured', 'Featured as popular', 'checkbox', s.featured], ['drip_feed', 'Drip-feed (only if this service supports it)', 'checkbox', s.drip_feed]], 'Save', async v => { await api('/services/' + s.id, v); $('#modal').close(); reload(); }));
}

async function categoriesModal() {
  const d = await api('/categories');
  const edit = c => openModal(c.id ? 'Edit category' : 'New category', form([['name', 'Name', 'text', c.name], ['sort', 'Sort order', 'number', c.sort || 0], ['active', 'Active', 'checkbox', c.id ? c.active : true]], 'Save', async v => { await api('/categories', { ...v, id: c.id }); await categoriesModal(); }));
  openModal('Categories', button('New category', () => edit({}), 'primary'), table([['ID', 'id'], ['Name', 'name'], ['Sort', 'sort'], ['Active', c => c.active ? 'Yes' : 'No'], ['', c => button('Edit', () => edit(c))]], d.items));
}

async function depositModal(d, reload) {
  const records = (await api(`/deposits/${d.id}/records`)).items;
  openModal('Deposit #' + d.id,
    h('p', {}, `${d.email} · expected ${d.pay_amount} USDT · received ${d.received_amount ?? '—'} · ${d.status}`), h('p', {}, d.tx_hash || 'No hash submitted'),
    d.tx_hash && d.status !== 'Confirmed' && button('Verify on blockchain again', async () => { await api(`/deposits/${d.id}/reverify`, {}); $('#modal').close(); reload(); }),
    me.role === 'super_admin' && ['Rejected', 'Failed'].includes(d.status) && d.received_amount && h('div', { class: 'card' }, h('h3', {}, 'Exceptional manual credit'),
      h('p', { class: 'muted' }, 'Confirm this customer really sent the payment. The action is permanent and audited.'),
      form([['amount', 'Amount (no more than received)', 'text'], ['reason', 'Reason (10+ characters)']], 'Credit', async v => { if (!confirm('Credit this deposit manually?')) return; await api(`/deposits/${d.id}/manual-credit`, v); $('#modal').close(); reload(); })),
    h('h3', {}, 'Verification records'), table([['Outcome', 'outcome'], ['Detail', 'detail'], ['When', r => date(r.created_at)]], records));
}

function promoModal(p, reload) {
  openModal(p.id ? p.code : 'New promo code', form([['code', 'Code', 'text', p.code], ['kind', 'Type', 'select', p.kind || 'percent', ['percent', 'fixed']], ['value', 'Value', 'text', p.value], ['max_discount', 'Maximum discount USD', 'text', p.max_discount], ['min_order', 'Minimum order USD', 'text', p.min_order],
    ['usage_limit', 'Total usage limit', 'number', p.usage_limit], ['per_user_limit', 'Per customer limit', 'number', p.per_user_limit || 1], ['user_id', 'Only customer ID', 'number', p.user_id], ['expires_at', 'Expires (YYYY-MM-DD, UTC)', 'text', p.expires_at], ['active', 'Active', 'checkbox', p.id ? p.active : true]],
    'Save', async v => { await api('/promos', v); $('#modal').close(); reload(); }));
}

async function ticketModal(id, reload) {
  const t = await api('/tickets/' + id);
  const update = async body => { await api('/tickets/' + id, body); reload(); await ticketModal(id, reload); };
  openModal(`#${t.id} ${t.subject}`, h('p', { class: 'muted' }, `${t.email} · ${t.category} · ${t.status}`),
    t.messages.map(m => h('div', { class: 'card' }, h('b', {}, m.admin || 'Customer'), h('p', {}, m.body), h('small', { class: 'muted' }, date(m.created_at)))),
    t.attachments.length ? h('div', { class: 'toolbar' }, t.attachments.map(a => button(`${a.filename} (${Math.ceil(a.size / 1024)} KB)`, () => run(() => download(a.id, a.filename))))) : null,
    form([['message', 'Reply', 'textarea']], 'Send reply', v => update(v)),
    h('div', { class: 'toolbar' }, button('Assign to me', () => update({ assign_to_me: true })), ['Open', 'Waiting', 'Closed'].map(s => button('Mark ' + s, () => update({ status: s })))));
}

async function render() {
  let key = location.hash.slice(1);
  const allowed = Object.keys(pages).filter(k => can(pages[k][1]));
  if (!allowed.includes(key)) key = allowed[0];
  const [title, , build] = pages[key];
  $('#title').textContent = title;
  $('#side').classList.remove('open');
  $('#nav').replaceChildren(...allowed.map(k => h('a', { href: '#' + k, class: k === key ? 'active' : null }, icon(k), pages[k][0])));
  $('#view').replaceChildren(h('div', { class: 'empty' }, 'Loading…'));
  try {
    const content = await build();
    if ($('#title').textContent === title) $('#view').replaceChildren(...content);
  } catch (e) {
    $('#view').replaceChildren(h('div', { class: 'empty' }, e.message + ' ', button('Retry', render)));
  }
}

function showLogin() { $('#modal').close(); $('#app').hidden = true; $('#login').hidden = false; }

async function start() {
  if (!access) return showLogin();
  try { me = await api('/me'); } catch (e) { toast(e.message, true); return showLogin(); }
  $('#login').hidden = true; $('#app').hidden = false;
  render();
}

$('#login-form').addEventListener('submit', async e => {
  e.preventDefault();
  $('#login-error').textContent = '';
  try {
    setTokens(await api('/login', Object.fromEntries(new FormData(e.target))));
    e.target.reset();
    await start();
  } catch (err) { $('#login-error').textContent = err.message; }
});
$('#logout').addEventListener('click', () => run(async () => { try { await api('/logout', {}); } finally { setTokens(null); showLogin(); } }));
$('#menu').addEventListener('click', () => $('#side').classList.toggle('open'));
addEventListener('hashchange', () => { if (me && access) render(); });

let theme = 'dark';
try { theme = localStorage.getItem('theme') || 'dark'; } catch { /* unavailable */ }
document.documentElement.dataset.theme = $('#theme').value = theme;
$('#theme').addEventListener('change', e => { document.documentElement.dataset.theme = e.target.value; try { localStorage.setItem('theme', e.target.value); } catch { /* unavailable */ } });

start();
