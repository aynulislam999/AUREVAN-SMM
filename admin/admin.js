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
  if (!res.ok) throw Object.assign(new Error(data.error?.message || 'Request failed'), { code: data.error?.code });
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
// Prices and charges show two decimals, and more only when the amount has a fraction of a cent.
const usd = v => v == null || v === '' ? '—' : (Number(v) < 0 ? '-$' : '$') + Math.abs(Number(v)).toFixed(6).replace(/(\.\d\d\d*?)0+$/, '$1');
/** Balances and totals: always two decimals, cut rather than rounded so a balance is never overstated. */
function cash(v) {
  if (v === null || v === undefined || v === '' || isNaN(Number(v))) return '—';
  const n = Number(v), fixed = Math.abs(n).toFixed(6).slice(0, -4);
  return (n < 0 && fixed !== '0.00' ? '-$' : '$') + fixed;
}

function countUp(value, money) {
  const show = v => money ? cash(v) : String(Math.round(v)), el = h('b', {}, show(value));
  if (!value || matchMedia('(prefers-reduced-motion: reduce)').matches) return el;
  const start = performance.now();
  const step = t => { const p = Math.min(1, (t - start) / 600); el.textContent = p === 1 ? show(value) : show(value * (1 - (1 - p) ** 3)); if (p < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
  return el;
}

function chart(title, points, fmt) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
  const max = Math.max(1e-9, ...points.map(p => p[1]));
  svg.setAttribute('class', 'chart'); svg.setAttribute('viewBox', `0 0 ${Math.max(points.length, 14) * 10} 100`); svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', title);
  points.forEach(([label, v], i) => {
    const r = document.createElementNS(ns, 'rect'), height = Math.max(1, v / max * 98), t = document.createElementNS(ns, 'title');
    for (const [k, x] of Object.entries({ x: i * 10 + 1, y: 100 - height, width: 8, height, rx: 1.5 })) r.setAttribute(k, x);
    t.textContent = `${label}: ${fmt(v)}`; r.append(t); svg.append(r);
  });
  return h('div', { class: 'card' }, h('h3', {}, title), points.length ? [svg, h('small', { class: 'muted' }, `${points[0][0]} to ${points[points.length - 1][0]} · peak ${fmt(max)}`)] : h('div', { class: 'empty' }, 'No data in this period.'));
}

function skeleton() { return h('div', { class: 'skeletons', 'aria-label': 'Loading' }, [1, 2, 3, 4].map(() => h('div', { class: 'skeleton' }))); }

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
    holder.replaceChildren(skeleton());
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
    extra && extra(load, state));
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

const ROLES = { super_admin: 'Super Admin', order_manager: 'Manager', finance_manager: 'Finance Admin', support_manager: 'Support Agent' };

const ICONS = {
  menu: 'M4 7h16M4 12h16M4 17h16', chevron: 'M14 6l-6 6 6 6',
  dashboard: 'M4 13h6V4H4zM14 20h6V4h-6zM4 20h6v-3H4z', customers: 'M9 11a4 4 0 100-8 4 4 0 000 8zM2 21a7 7 0 0114 0M17 4a3.500 3.500 0 010 7M18 14a6 6 0 014 7',
  orders: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01', services: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  deposits: 'M12 3v12M7 10l5 5 5-5M4 20h16', promos: 'M3 11V4h7l11 11-7 7zM7.500 8h.01', referrals: 'M12 7v14M4 11h16v10H4zM3 7h18v4H3zM12 7S8 1 7 4s5 3 5 3zm0 0s4-6 5-3-5 3-5 3z',
  loyalty: 'M12 3l2.800 5.700 6.200.900-4.500 4.400 1.100 6.200L12 17.300l-5.600 2.900 1.100-6.200L3 9.600l6.200-.900z', tickets: 'M4 5h16v11H9l-5 4z',
  notifications: 'M6 16V11a6 6 0 1112 0v5l2 2H4zM10 21h4', resellers: 'M8 9l-5 3 5 3M16 9l5 3-5 3M14 5l-4 14', campaigns: 'M3 10v4h4l9 5V5l-9 5zM19 9v6',
  forcejoin: 'M9 11a3 3 0 100-6 3 3 0 000 6zM3 20a6 6 0 0112 0M18 8v6M15 11h6', logos: 'M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15 9h.01',
  integration: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 01-12 0zM12 17v4', settings: 'M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6',
  pricing: 'M12 3v18M16 7c-1-2-8-2.500-8 1.500s9 2.500 9 7-8 4-9 1.500', apilogs: 'M4 5h16v14H4zM7 9l3 3-3 3M12 15h5', docs: 'M5 4h11l3 3v13H5zM9 10h6M9 14h6', reports: 'M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3', health: 'M3 12h4l2-6 4 12 2-6h6',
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
    const holder = h('div', { class: 'stack' });
    async function load(days) {
      const d = await api('/dashboard?days=' + days);
      holder.replaceChildren(
        h('div', { class: 'toolbar' }, h('select', { 'aria-label': 'Period', onchange: e => run(() => load(e.target.value)) }, [1, 7, 30, 90, 365].map(n => h('option', { value: n, selected: n == days }, n === 1 ? 'Last 24 hours' : `Last ${n} days`))),
          h('span', { class: 'muted' }, 'Total users is all-time; other figures follow the date filter.')),
        h('div', { class: 'stats' }, [['Total users', d.users], ['Active users', d.active_users], ['Revenue', d.sales, true], ['Deposits', d.deposits, true], ['Orders', d.orders], ['Pending', d.pending], ['Processing', d.processing], ['Completed', d.completed], ['Failed', d.failed], ['Canceled', d.canceled],
          ['Provider cost', d.provider_cost, true], ['Est. gross profit', d.gross_margin, true], ['API revenue', d.api_revenue, true], ['Customer spending', d.spending, true], ['Orders to review', d.needs_review], ['Ledger mismatches', d.ledger_mismatches]]
          .map(([k, v, money]) => h('div', { class: 'card stat' }, h('span', { class: 'muted' }, k), countUp(+v, money)))),
        h('p', { class: 'muted' }, 'Gross profit is revenue minus provider cost. It is not net profit: fees, hosting and other expenses are not deducted.'),
        h('div', { class: 'split' },
          chart('Revenue per day', d.daily.map(x => [x.day, +x.sales]), usd),
          chart('Orders per day', d.daily.map(x => [x.day, +x.orders]), String),
          chart('Deposits per day', d.daily_deposits.map(x => [x.day, +x.amount]), usd),
          chart('Orders by status', Object.entries(d.order_status), String)),
        h('h3', {}, 'Recent activity'), table([['Action', 'action'], ['Target', 'target'], ['By', 'actor_kind'], ['When', r => date(r.created_at)]], d.recent));
    }
    await load(30);
    return [holder];
  }],

  customers: ['Users', 'customers.view', () => list({ path: '/customers', columns: reload => [['ID', 'id'], ['Email', 'email'], ['Name', 'name'], ['Balance', r => cash(r.balance)], ['Status', 'status'], ['Joined', r => date(r.created_at)], ['', r => button('Open', () => customerModal(r.id, reload))]] })],

  orders: ['Orders', 'orders.view', () => list({ path: '/orders', filters: [statusFilter(ORDER_STATUSES), ['problems', [['', 'All orders'], ['true', 'Failed or needs review']]]],
    columns: reload => [['ID', 'id'], ['Customer', 'email'], ['Service', 'service_name'], ['Qty', 'quantity'], ['Charge', r => usd(r.charge)], ['Status', 'status'], ['Problem', 'sync_problem'], ['Created', r => date(r.created_at)], ['', r => button('Open', () => orderModal(r.id, reload))]] })],

  services: ['Services', 'services.manage', () => {
    const selected = new Set();
    return list({ path: '/services',
      extra: (reload, state) => [...selectButtons('/services', selected, reload, state), button('Bulk update', () => selected.size ? openModal(`Update ${selected.size} services`, form(
        [['markup_percent', 'Markup % (blank keeps)', 'number'], ['markup_fixed', 'Fixed markup per 1000 (blank keeps)', 'number'], ['enabled', 'Availability', 'select', '', [['', 'Keep'], ['yes', 'Enable'], ['no', 'Disable']]]], 'Apply', async v => {
          const changes = {};
          if (v.markup_percent !== '') changes.markup_percent = v.markup_percent;
          if (v.markup_fixed !== '') changes.markup_fixed = v.markup_fixed;
          if (v.enabled) changes.enabled = v.enabled === 'yes';
          await inBatches([...selected], ids => api('/services/bulk', { ids, changes })); selected.clear(); $('#modal').close(); reload();
        })) : toast('Select at least one service first.', true)), button('Categories', categoriesModal)],
      columns: reload => [[pageBox(selected), r => h('input', { type: 'checkbox', checked: selected.has(r.id), onchange: e => e.target.checked ? selected.add(r.id) : selected.delete(r.id) })],
        ['ID', 'id'], ['Name', 'display_name'], ['Category', 'category'], ['Provider', r => r.provider_service_id && h('div', {}, '#' + r.provider_service_id, h('small', { class: 'muted block' }, [r.provider_name, r.provider_category].filter(Boolean).join(' · ') || 'Synchronise to fill'))], ['Min / Max', r => `${r.min_override || r.provider_min} / ${r.max_override || r.provider_max}`], ['Cost/1000', r => usd(r.cost_per_1000)], ['Price/1000', r => usd(r.price_per_1000)], ['Gross margin', r => usd(r.margin_per_1000)],
        ['State', r => !r.available ? 'Unavailable' : !r.orderable ? 'Unsupported type' : r.enabled ? 'Enabled' : 'Disabled'], ['', r => button('Edit', () => serviceModal(r, reload))]] });
  }],

  deposits: ['Payments', 'deposits.view', () => list({ path: '/deposits', filters: [statusFilter(['Pending', 'Verifying', 'Confirmed', 'Rejected', 'Failed'])],
    columns: reload => [['ID', 'id'], ['Customer', 'email'], ['Expected', 'pay_amount'], ['Received', 'received_amount'], ['Status', 'status'], ['Reason', 'reason'], ['Hash', 'tx_hash'], ['Verified', r => date(r.verified_at)], ['', r => button('Open', () => depositModal(r, reload))]] })],

  promos: ['Promo codes', 'promos.manage', () => list({ path: '/promos', search: false, extra: reload => button('New code', () => promoModal({}, reload), 'primary'),
    columns: reload => [['Code', 'code'], ['Type', 'kind'], ['Value', 'value'], ['Used', r => `${r.used}${r.usage_limit ? ' / ' + r.usage_limit : ''}`], ['Expires', r => date(r.expires_at)], ['Active', r => r.active ? 'Yes' : 'No'],
      ['', r => h('div', { class: 'toolbar' }, button('Edit', () => promoModal(r, reload)), button('History', async () => {
        const d = await api(`/promos/${r.id}/history`);
        openModal(r.code + ' redemptions', table([['Customer', 'email'], ['Order', 'order_id'], ['Discount', x => usd(x.discount)], ['Released', x => x.released ? 'Yes' : 'No'], ['When', x => date(x.created_at)]], d.items));
      }))]] })],

  forcejoin: ['Force Join', 'settings.manage', async () => {
    const { items } = await api('/force-join');
    return [h('div', { class: 'card' }, h('h3', {}, 'Add a channel or group'),
      h('p', { class: 'muted' }, 'First make your bot an administrator there. Telegram accounts must join every active chat; email accounts are never asked.'),
      form([['chat', '@username or -100… ID'], ['url', 'Invite link (only needed for private chats)']], 'Add', async v => { await api('/force-join', v); render(); })),
    table([['Title', 'title'], ['Chat', 'chat'], ['Link', 'url'], ['State', r => r.active ? 'Active' : 'Off'],
      ['', r => h('div', { class: 'toolbar' }, button(r.active ? 'Turn off' : 'Turn on', async () => { await api('/force-join/' + r.id, { active: !r.active }); render(); }),
        button('Remove', async () => { if (confirm(`Remove ${r.title}?`)) { await api('/force-join/' + r.id, { remove: true }); render(); } }, 'danger'))]], items)];
  }],

  logos: ['Platform Logos', 'services.manage', async () => {
    const { items } = await api('/logos');
    return [h('p', { class: 'muted' }, 'These are the buttons on the New order screen. Upload the official logo for each platform you sell; without one a simple icon is shown.'),
      table([['Platform', 'name'], ['Logo', r => r.logo ? h('img', { src: r.logo, alt: r.name, width: '40', height: '40' }) : 'Default icon'],
        ['', r => h('div', { class: 'toolbar' }, h('input', { type: 'file', accept: 'image/png,image/webp,image/jpeg', 'aria-label': 'Logo for ' + r.name, onchange: async e => {
          const file = e.target.files[0];
          if (file) await run(async () => { await api('/logos', { key: r.key, data: await shrink(file) }); render(); }, 'Logo saved');
        } }), r.logo && button('Remove', async () => { await api('/logos', { key: r.key, data: '' }); render(); }, 'danger'))]], items)];
  }],

  referrals: ['Referrals', 'referrals.manage', async () => {
    const { stats } = await api('/referrals');
    return [h('div', { class: 'stats' }, Object.entries(stats).map(([k, v]) => h('div', { class: 'card stat' }, h('span', { class: 'muted' }, k), h('b', {}, v)))),
      h('p', { class: 'muted' }, 'Reward amount, eligibility and limits are under Settings.'),
      ...list({ path: '/referrals', search: false, columns: reload => [['Referrer', 'referrer'], ['Invited', r => h('div', {}, r.name || r.referee, r.name && h('small', { class: 'muted block' }, r.referee))], ['Label', r => referralTag(r.tag)], ['Flag', 'flag'], ['Reward', r => usd(r.amount)], ['Joined', r => date(r.created_at)],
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

  resellers: ['Resellers & API', 'resellers.manage', () => [
    h('p', { class: 'muted' }, `Application form: ${BASE || location.origin}/reseller · API endpoint: ${BASE || location.origin}/api/v2`),
    h('div', { class: 'toolbar' }, button('Usage report (30 days)', async () => {
      const d = await api('/resellers/usage?limit=100');
      openModal('API usage, last 30 days', table([['Reseller', 'name'], ['Calls', 'calls'], ['Errors', 'errors'], ['Last used', 'last_day']], d.items));
    })),
    ...list({ path: '/resellers', filters: [statusFilter(['pending', 'active', 'suspended', 'rejected'])],
      columns: reload => [['ID', 'id'], ['Name', 'name'], ['Email', 'email'], ['Balance', r => cash(r.balance)], ['Status', 'status'], ['Applied', r => date(r.created_at)], ['', r => button('Open', () => resellerModal(r.id, reload))]] })]],

  campaigns: ['Campaigns', 'campaigns.manage', () => {
    let reload;
    const lists = list({ path: '/campaigns', search: false, extra: r => { reload = r; }, columns: r => [['ID', 'id'], ['Title', 'title'], ['Target', 'segment'], ['Channels', 'channels'], ['Status', 'status'], ['Scheduled', c => date(c.scheduled_at)], ['Sent', c => `${c.sent} / ${c.total}`], ['Failed', 'failed'], ['Skipped', 'skipped'],
      ['', c => h('div', { class: 'toolbar' },
        ['draft', 'scheduled'].includes(c.status) && button('Edit', () => openModal('Edit campaign', campaignForm(c, () => { $('#modal').close(); r(); }))),
        ['draft', 'scheduled', 'sending'].includes(c.status) && button('Cancel', async () => { await api(`/campaigns/${c.id}/cancel`, {}); r(); }, 'danger'),
        (c.failed > 0 || c.skipped > 0) && button('Problems', async () => openModal('Not delivered', table([['Customer', 'email'], ['Channel', 'channel'], ['Status', 'status'], ['Attempts', 'attempts'], ['Error', 'error']], (await api(`/campaigns/${c.id}/failures`)).items))))]] });
    return [h('div', { class: 'card' }, h('h3', {}, 'New campaign'), h('p', { class: 'muted' }, 'Only customers with notifications on receive promotions. Email also needs their opt-in and a verified address.'), campaignForm({ channels: 'inapp' }, () => reload())), ...lists];
  }],

  integration: ['Provider Sync', 'integration.manage', async () => {
    const d = await api('/integration');
    const yes = v => v ? 'configured' : 'not configured';
    return [h('div', { class: 'card' }, h('h3', {}, 'API Connection'),
      h('p', {}, `Service integration: ${yes(d.configured)} · Available services: ${d.services}`),
      h('p', { class: 'muted' }, 'Credentials are set only in the server environment variables.'),
      h('div', { class: 'toolbar' }, button('Check connection status', async () => { const r = await api('/integration/check', {}); toast(r.connected ? `Connected · provider balance ${r.balance || 'n/a'} ${r.currency || ''}` : 'Not connected: ' + r.reason, !r.connected); }),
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
      card('Currency and deposits', h('p', { class: 'muted' }, 'Selling prices are managed under Pricing Management.'), save([['cost_to_usd_rate', 'Cost currency → USD rate (if not USD)', 'text', s.cost_to_usd_rate], ['min_deposit', 'Minimum deposit USD', 'text', s.min_deposit], ['max_deposit', 'Maximum deposit USD', 'text', s.max_deposit]])),
      card('Order rules and bot welcome', save([['order_rules', 'Rules shown under Confirm order (one per line)', 'textarea', s.order_rules], ['bot_welcome', 'Bot welcome message', 'textarea', s.bot_welcome]])),
      card('Referral rules', h('p', { class: 'muted' }, 'Percent above 0: the inviter earns that share of every completed purchase by a friend. Percent 0: one fixed reward per friend.'), save([['referral_enabled', 'Enabled', 'checkbox', s.referral_enabled], ['referral_percent', 'Percent of friend’s spending', 'text', s.referral_percent], ['referral_reward', 'Reward USD', 'text', s.referral_reward], ['referral_min_order', 'Minimum completed order USD', 'text', s.referral_min_order], ['referral_max_rewards', 'Maximum rewards per referrer', 'number', s.referral_max_rewards]])),
      card('Loyalty rules', save([['loyalty_enabled', 'Enabled', 'checkbox', s.loyalty_enabled], ['loyalty_points_per_usd', 'Points earned per USD', 'text', s.loyalty_points_per_usd], ['loyalty_points_per_usd_redeem', 'Points that equal $1', 'number', s.loyalty_points_per_usd_redeem], ['loyalty_min_redeem', 'Minimum redemption', 'number', s.loyalty_min_redeem], ['loyalty_daily_redeem_limit', 'Daily redemption limit', 'number', s.loyalty_daily_redeem_limit], ['loyalty_expiry_days', 'Expiry days (0 = never)', 'number', s.loyalty_expiry_days]]),
        h('p', { class: 'muted' }, 'Tiers: one per line as Name:lifetime points'),
        form([['tiers', 'Tiers', 'textarea', s.loyalty_tiers.map(t => `${t.name}:${t.min_points}`).join('\n')]], 'Save tiers', v => api('/settings', { loyalty_tiers: v.tiers.split('\n').filter(Boolean).map(l => { const [name, min] = l.split(':'); return { name, min_points: (min || '').trim() }; }) }))),
      card('App content', save([['about', 'About', 'textarea', s.about], ['privacy_policy', 'Privacy policy', 'textarea', s.privacy_policy], ['terms', 'Terms and conditions', 'textarea', s.terms]])),
    ];
  }],

  admins: ['Roles & Admins', 'admins.manage', async () => {
    const d = await api('/admins');
    const edit = a => openModal(a ? a.email : 'New administrator', form(
      [...(a ? [] : [['email', 'Email', 'email']]), ['password', a ? 'New password (blank keeps)' : 'Password (12+ characters)', 'password'], ['role', 'Role', 'select', a?.role || 'support_manager', d.roles.map(r => [r, ROLES[r] || r])],
        ['active', 'Active', 'checkbox', a ? a.active : true], ...(a?.totp_enabled ? [['reset_2fa', 'Turn off their two-step sign-in (lost phone)', 'checkbox']] : [])],
      'Save', async v => { await api('/admins', a ? { ...v, id: a.id } : v); $('#modal').close(); render(); }));
    const badge = (on, yes, no) => h('span', { class: 'badge ' + (on ? 'good' : 'bad') }, on ? yes : no);
    return [h('div', { class: 'toolbar between' }, h('p', { class: 'muted' }, `${d.items.length} administrators · ${d.items.filter(a => a.active).length} active · ${d.items.filter(a => a.totp_enabled).length} with two-step sign-in`), button('New administrator', () => edit(), 'primary')),
      h('div', { class: 'people' }, d.items.map(a => h('div', { class: 'card person' },
        h('div', { class: 'avatar', 'aria-hidden': 'true' }, a.email.charAt(0).toUpperCase()),
        h('h3', {}, a.email), h('p', { class: 'muted' }, ROLES[a.role] || a.role),
        h('div', { class: 'toolbar' }, badge(a.active, 'Active', 'Disabled'), badge(a.totp_enabled, '2-step on', '2-step off')),
        h('small', { class: 'muted' }, 'Last sign-in: ' + date(a.last_login)),
        button('Edit', () => edit(a)))))];
  }],

  logs: ['Audit Logs', 'logs.view', () => list({ path: '/logs', columns: () => [['When', r => date(r.created_at)], ['Actor', r => `${r.actor_kind} ${r.actor_id ?? ''}`], ['Action', 'action'], ['Target', 'target'], ['Detail', 'detail'], ['IP', 'ip']] })],

  pricing: ['Pricing Management', 'pricing.manage', async () => pricingPage()],

  apilogs: ['API Logs', 'resellers.manage', () => list({ path: '/api-logs', filters: [['errors', [['', 'All requests'], ['true', 'Errors only']]]],
    columns: () => [['When', r => date(r.created_at)], ['Reseller', 'email'], ['Action', 'action'], ['Result', r => h('span', { class: 'badge ' + (r.ok ? 'good' : 'bad') }, r.ok ? 'OK' : r.code)], ['IP', 'ip']] })],

  reports: ['Reports', null, () => [h('p', { class: 'muted' }, 'CSV files open in Excel and Google Sheets. Each export holds the newest 10,000 records.'),
    h('div', { class: 'stats' }, [['Orders', 'orders', 'orders.view'], ['Deposits', 'deposits', 'deposits.view'], ['Customers', 'customers', 'customers.view']].filter(x => can(x[2]))
      .map(([label, kind]) => h('div', { class: 'card' }, h('h3', {}, label + ' report'), button('Download CSV', async () => {
        const d = await api('/export/' + kind);
        if (!d.rows) return toast('There is nothing to export yet.');
        saveBlob(new Blob(['\ufeff' + d.csv], { type: 'text/csv' }), d.filename);
        toast(`Exported ${d.rows} rows`);
      }, 'primary'))))]],

  health: ['System Health', 'logs.view', async () => {
    const d = await api('/system-health');
    return [h('div', { class: 'toolbar' }, button('Check again', render)), table([['Check', 'name'], ['State', c => h('span', { class: 'badge ' + (c.ok ? 'good' : 'bad') }, c.ok ? 'OK' : 'Attention')], ['Detail', 'detail']], d.checks)];
  }],

  account: ['My account', null, async () => { me = await api('/me'); return [h('div', { class: 'card' }, h('p', {}, `${me.email} · ${ROLES[me.role] || me.role}`), form([['current_password', 'Current password', 'password'], ['new_password', 'New password', 'password']], 'Change password', v => api('/password', v))), adminTwoStep()]; }],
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
  const groups = can('pricing.manage') ? (await api('/pricing/groups')).items : null;
  openModal(r.name,
    h('p', {}, `${r.email} · ${r.status} · Balance ${cash(r.balance)}`), h('p', { class: 'muted' }, [r.website, r.description].filter(Boolean).join(' · ')),
    h('div', { class: 'toolbar' },
      r.status !== 'active' && button(r.status === 'suspended' ? 'Activate' : 'Approve', () => update({ status: 'active' }), 'primary'),
      r.status === 'pending' && button('Reject', () => update({ status: 'rejected' }), 'danger'),
      r.status === 'active' && button('Suspend', () => update({ status: 'suspended' }), 'danger')),
    form([['user_email', 'Linked customer email (portal sign-in)', 'email']], 'Link customer', update),
    groups && h('div', {}, h('h3', {}, 'Pricing group'), form([['group_id', 'Group', 'select', r.pricing_group_id || '', [['', 'None'], ...groups.map(g => [g.id, g.name])]]], 'Assign group', async v => { await api('/pricing/resellers/' + id, v); await refresh(); })),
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
    h('h3', {}, 'Ledger'), table([['Type', 'type'], ['Amount', x => usd(x.amount)], ['Balance', x => cash(x.balance_after)], ['Description', 'description'], ['When', x => date(x.created_at)]], r.ledger),
    h('h3', {}, 'Orders'), table([['ID', 'id'], ['Service', 'service_name'], ['Qty', 'quantity'], ['Charge', x => usd(x.charge)], ['Refunded', x => usd(x.refunded)], ['Status', 'status'], ['Problem', 'sync_problem']], r.orders),
    h('p', { class: 'muted' }, 'Reconcile or refund reseller orders from the Orders page.'),
    h('h3', {}, 'Deposits'), table([['ID', 'id'], ['Amount (USDT)', 'pay_amount'], ['Status', 'status'], ['Hash', 'tx_hash']], r.deposits),
    h('h3', {}, 'API usage'), table([['Day', 'day'], ['Action', 'action'], ['Calls', 'calls'], ['Errors', 'errors']], r.usage));
}

async function download(id, name) {
  const res = await fetch(BASE + '/api/admin/attachments/' + id, { headers: { Authorization: 'Bearer ' + access } });
  if (!res.ok) throw new Error('Download failed');
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}

const can = p => !p || me.permissions.includes(p);

const referralTag = tag => h('b', { class: tag === 'unique' ? 'tag-good' : 'tag-bad' }, { same_device: 'Same Device', same_ip: 'Same IP', same_email: 'Same Email', unique: 'Unique' }[tag] || tag);

async function customerModal(id, reload) {
  const u = await api('/customers/' + id);
  const update = async body => { await api('/customers/' + id, body); reload(); await customerModal(id, reload); };
  const requestId = crypto.randomUUID().slice(0, 36);
  openModal(u.email,
    h('p', {}, `Balance ${cash(u.balance)} · ${u.status} · referral code ${u.referral_code}`),
    can('customers.manage') && h('div', { class: 'toolbar' },
      button(u.status === 'active' ? 'Suspend' : u.status === 'banned' ? 'Unban' : 'Reactivate', () => update({ status: u.status === 'active' ? 'suspended' : 'active' }), 'danger'),
      u.status !== 'banned' && button('Ban', async () => { if (confirm(`Ban ${u.email}? They cannot sign in or use the API.`)) await update({ status: 'banned' }); }, 'danger'),
      u.totp_enabled && button('Reset two-step sign-in', async () => { if (confirm('Only after you have confirmed who is asking. Continue?')) await update({ reset_2fa: true }); }),
      button(u.can_order ? 'Block ordering' : 'Allow ordering', () => update({ can_order: !u.can_order })),
      button(u.can_deposit ? 'Block deposits' : 'Allow deposits', () => update({ can_deposit: !u.can_deposit }))),
    can('wallet.manage') && h('div', {}, h('h3', {}, 'Wallet adjustment'), form([['kind', 'Type', 'select', 'admin_adjustment', [['admin_adjustment', 'Correction (+/-)'], ['refund', 'Refund'], ['promo_credit', 'Promotional credit']]], ['amount', 'Amount USD', 'number'], ['reason', 'Reason']], 'Apply', async v => {
      if (!confirm(`Apply ${v.amount} USD to ${u.email}?`)) return;
      await api(`/customers/${id}/adjust`, { ...v, request_id: requestId }); reload(); await customerModal(id, reload);
    })),
    can('customers.manage') && form([['name', 'Name', 'text', u.name]], 'Save name', update),
    h('p', {}, 'API access: ', u.api_access ? `reseller #${u.api_access.id} (${u.api_access.status})` : 'none'),
    can('pricing.manage') && await userPricing(id),
    h('h3', {}, 'Ledger'), table([['Type', 'type'], ['Amount', x => usd(x.amount)], ['Balance', x => cash(x.balance_after)], ['Description', 'description'], ['Admin', 'admin_id'], ['When', r => date(r.created_at)]], u.ledger),
    h('h3', {}, 'Orders'), table([['ID', 'id'], ['Service', 'service_name'], ['Charge', x => usd(x.charge)], ['Status', 'status']], u.orders),
    h('h3', {}, 'Deposits'), table([['ID', 'id'], ['Amount (USDT)', 'pay_amount'], ['Status', 'status'], ['Hash', 'tx_hash']], u.deposits),
    h('h3', {}, 'Referred customers'), table([['Email', 'email'], ['Name', 'name'], ['Label', r => referralTag(r.tag)], ['Flag', 'flag'], ['Blocked', r => r.blocked ? 'Yes' : 'No']], u.referred),
    h('h3', {}, 'Sign-in history'), table([['Result', r => r.ok ? 'Signed in' : 'Failed'], ['Method', 'method'], ['IP', 'ip'], ['Device', 'agent'], ['When', r => date(r.created_at)]], u.logins),
    h('h3', {}, 'Activity'), table([['Action', 'action'], ['Target', 'target'], ['IP', 'ip'], ['When', r => date(r.created_at)]], u.activity));
  anyStep();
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

const anyStep = () => document.querySelectorAll('#modal input[type=number], #view input[type=number]').forEach(i => i.setAttribute('step', 'any'));

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob), a = h('a', { href: url, download: name });
  document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}

function qrImage(rows) {
  const ns = 'http://www.w3.org/2000/svg', size = rows.length + 8, svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', `0 0 ${size} ${size}`); svg.setAttribute('class', 'qr'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Authenticator setup QR code');
  path.setAttribute('d', rows.map((row, y) => [...row].map((c, x) => c === '1' ? `M${x + 4} ${y + 4}h1v1h-1z` : '').join('')).join(''));
  svg.append(path);
  return svg;
}

function adminTwoStep() {
  const card = h('div', { class: 'card' }, h('h3', {}, 'Two-step sign-in (Google Authenticator)'));
  if (me.totp_enabled) {
    card.append(h('p', {}, 'On'), form([['password', 'Password', 'password'], ['code', 'Authenticator or recovery code']], 'Turn off', async v => { await api('/2fa/disable', v); render(); }));
    return card;
  }
  card.append(h('p', { class: 'muted' }, 'Strongly recommended for every administrator.'), form([['password', 'Password', 'password']], 'Set up', async v => {
    const setup = await api('/2fa/setup', v);
    card.replaceChildren(h('h3', {}, 'Scan with Google Authenticator'), qrImage(setup.rows), h('p', { class: 'secret' }, setup.secret),
      form([['code', '6-digit code']], 'Turn on', async x => {
        const r = await api('/2fa/enable', x);
        card.replaceChildren(h('h3', {}, 'Recovery codes, shown only now'), h('p', { class: 'secret' }, r.recovery_codes.join('  ')), button('I have saved them', render, 'primary'));
      }));
  }));
  return card;
}

async function userPricing(id) {
  const holder = h('div', { class: 'stack' });
  const paint = p => {
    holder.replaceChildren(h('h3', {}, 'Pricing assignment'),
      form([['group_id', 'Pricing group', 'select', p.pricing_group_id || '', [['', 'None (default prices)'], ...p.groups.map(g => [g.id, g.name])]]], 'Assign group', async v => paint(await api('/pricing/users/' + id, v))),
      form([['service_id', 'Service ID', 'number'], ['price', 'Individual price per 1000 (blank removes)', 'text']], 'Set individual price', async v => paint(await api('/pricing/users/' + id, v))),
      table([['Service', 'service_id'], ['Name', 'display_name'], ['Price/1000', x => usd(x.price)]], p.prices));
  };
  paint(await api('/pricing/users/' + id));
  return holder;
}

async function pricingPage() {
  const tabs = { Services: priceServices, Rules: priceRules, Groups: priceGroups, Preview: pricePreview, History: priceHistory };
  const body = h('div', { class: 'stack' }), bar = h('div', { class: 'tabs', role: 'tablist' });
  const open = async name => {
    for (const b of bar.children) b.setAttribute('aria-selected', String(b.textContent === name));
    body.replaceChildren(skeleton());
    body.replaceChildren(...await tabs[name]());
    anyStep();
  };
  bar.append(...Object.keys(tabs).map(name => h('button', { type: 'button', role: 'tab', onclick: () => run(() => open(name)) }, name)));
  await open('Services');
  return [h('p', { class: 'muted' }, 'Price priority: 1. individual customer price, 2. pricing group, 3. default selling price. Synchronising never changes a selling price.'), bar, body];
}

/** Every id that matches the list's current search and filters, across all pages. */
async function allIds(path, state) {
  const ids = [];
  for (let page = 1; page <= 100; page++) {
    const qs = new URLSearchParams(Object.entries({ ...state, page, limit: 100 }).filter(([, v]) => v !== ''));
    const { items } = await api(path + '?' + qs);
    ids.push(...items.map(r => r.id));
    if (items.length < 100) break;
  }
  return ids;
}
/** The bulk endpoints take up to 500 services a call. */
async function inBatches(ids, send) { for (let i = 0; i < ids.length; i += 500) await send(ids.slice(i, i + 500)); }
const selectButtons = (path, selected, reload, state) => [
  button('Select all', async () => { (await allIds(path, state)).forEach(id => selected.add(id)); toast(`${selected.size} services selected`); reload(); }),
  button('Clear selection', () => { selected.clear(); reload(); })];
const pageBox = selected => h('input', { type: 'checkbox', 'aria-label': 'Select this page', onchange: e =>
  e.target.closest('table').querySelectorAll('tbody input[type=checkbox]').forEach(box => { if (box.checked !== e.target.checked) box.click(); }) });

async function priceServices() {
  const selected = new Set();
  const note = h('p', { class: 'error' });
  const parts = list({ path: '/pricing', filters: [['below_cost', [['', 'All services'], ['true', 'Selling below cost']]]],
    extra: (reload, state) => [...selectButtons('/pricing', selected, reload, state), button('Bulk edit', () => {
      if (!selected.size) return toast('Select at least one service first.', true);
      openModal(`Edit ${selected.size} prices`, form([['change', 'Change', 'select', 'markup', [['markup', 'Set markup % over cost'], ['adjust', 'Raise or lower current price by %']]], ['value', 'Percent', 'number']], 'Apply', async v => {
        await inBatches([...selected], ids => api('/pricing/bulk', { ...v, ids })); selected.clear(); $('#modal').close(); reload();
      })); anyStep();
    })],
    columns: reload => [[pageBox(selected), r => h('input', { type: 'checkbox', 'aria-label': 'Select service ' + r.id, checked: selected.has(r.id), onchange: e => e.target.checked ? selected.add(r.id) : selected.delete(r.id) })],
      ['ID', 'id'], ['Service', 'name'], ['Category', 'category'], ['Cost/1000', r => usd(r.cost)], ['Selling', r => usd(r.price)], ['Profit', r => usd(r.profit)], ['Margin', r => r.margin == null ? '—' : r.margin + '%'],
      ['Mode', r => h('span', {}, r.mode === 'manual' ? 'Manual' : 'Markup', r.below_cost ? h('span', { class: 'badge bad' }, 'Below cost') : r.outdated && r.mode !== 'manual' ? h('span', { class: 'badge' }, 'Rule gives ' + usd(r.rule_price)) : null)],
      ['', r => button('Set price', () => priceModal(r, reload))]] });
  api('/pricing?limit=1').then(d => { if (d.below_cost) note.textContent = `${d.below_cost} enabled service(s) now sell below provider cost. Orders are still accepted, so review these prices.`; }).catch(() => {});
  return [note, ...parts];
}

function priceModal(r, reload) {
  openModal(r.name, h('p', { class: 'muted' }, `Provider cost ${usd(r.cost)} per 1000 · current selling price ${usd(r.price)}`),
    form([['mode', 'Pricing mode', 'select', r.mode, [['manual', 'Manual selling price'], ['markup', 'Markup over cost']]], ['price', 'Selling price per 1000 (manual)', 'number', r.price],
      ['markup_percent', 'Markup % (blank = category/default)', 'number', r.markup_percent], ['markup_fixed', 'Fixed markup per 1000', 'number', r.markup_fixed]], 'Save price', async v => {
      await api('/pricing/services/' + r.id, v); $('#modal').close(); reload();
    }));
  anyStep();
}

async function priceRules() {
  const d = await api('/pricing?limit=1');
  const result = h('div', { class: 'stack' });
  const recalc = async (category_id, apply) => {
    const r = await api('/pricing/recalculate', { category_id, apply });
    result.replaceChildren(h('p', {}, r.applied ? `Updated ${r.count} prices.` : `${r.count} prices would change. Manual prices are left alone.`),
      table([['ID', 'id'], ['Service', 'name'], ['Cost', x => usd(x.cost)], ['Old', x => usd(x.old)], ['New', x => usd(x.new)]], r.changes),
      !r.applied && r.count ? button('Apply these prices', async () => { if (confirm(`Change ${r.count} selling prices?`)) await recalc(category_id, true); }, 'primary') : '');
  };
  return [h('div', { class: 'card' }, h('h3', {}, 'Global default markup'), h('p', { class: 'muted' }, 'Used for newly synchronised services and on recalculation. Saving it does not change existing prices.'),
      form([['markup_percent', 'Default markup %', 'number', d.default_markup_percent]], 'Save default', v => api('/pricing/default', v))),
    h('div', { class: 'card' }, h('h3', {}, 'Category markup'), table([['Category', 'name'], ['Markup %', c => form([['markup_percent', 'Blank = default', 'number', c.markup_percent]], 'Save', v => api('/pricing/categories/' + c.id, v))]], d.categories)),
    h('div', { class: 'card' }, h('h3', {}, 'Recalculate selling prices'), h('p', { class: 'muted' }, 'Preview first. Nothing changes until you confirm.'),
      form([['category_id', 'Scope', 'select', '', [['', 'All categories'], ...d.categories.map(c => [c.id, c.name])]]], 'Preview', v => recalc(v.category_id, false)), result)];
}

async function priceGroups() {
  const holder = h('div', { class: 'stack' });
  const paint = d => holder.replaceChildren(
    h('div', {}, button('New group', () => edit({}), 'primary')),
    table([['Group', 'name'], ['Discount %', 'discount_percent'], ['Customers', 'users'], ['Resellers', 'resellers'], ['', g => h('div', { class: 'toolbar' }, button('Edit', () => edit(g)), button('Prices', () => prices(g)))]], d.items));
  const edit = g => { openModal(g.id ? 'Edit group' : 'New pricing group', form([['name', 'Name', 'text', g.name], ['discount_percent', 'Discount % off default price', 'number', g.discount_percent || 0]], 'Save group', async v => { paint(await api('/pricing/groups', { ...v, id: g.id })); $('#modal').close(); })); anyStep(); };
  const prices = async g => {
    const show = p => { openModal(g.name + ' prices', form([['service_id', 'Service ID', 'number'], ['price', 'Price per 1000 (blank removes)', 'text']], 'Set group price', async v => show(await api(`/pricing/groups/${g.id}/prices`, v))),
      table([['Service', 'service_id'], ['Name', 'display_name'], ['Price/1000', x => usd(x.price)]], p.prices)); };
    show(await api('/pricing/groups/' + g.id));
  };
  paint(await api('/pricing/groups'));
  return [h('p', { class: 'muted' }, 'A price set for a service in a group wins over the group discount. Assign groups from a customer or reseller.'), holder];
}

async function pricePreview() {
  const result = h('div');
  return [h('div', { class: 'card' }, h('h3', {}, 'What would this customer pay?'),
    form([['service_id', 'Service ID', 'number'], ['user_id', 'Customer ID (optional)', 'number'], ['reseller_id', 'Reseller ID (optional)', 'number']], 'Preview price', async v => {
      const p = await api('/pricing/preview?' + new URLSearchParams(Object.entries(v).filter(x => x[1])));
      result.replaceChildren(table([['Service', 'service'], ['Cost', x => usd(x.cost)], ['Default', x => usd(x.default_price)], ['Pays', x => usd(x.price)], ['Profit/1000', x => usd(x.profit)]], [p]));
    }), result)];
}

async function priceHistory() {
  return list({ path: '/pricing/history', search: false, columns: () => [['When', r => date(r.created_at)], ['Scope', 'scope'], ['Customer/Group', 'subject_id'], ['Service', r => r.display_name || r.service_id], ['Old', r => usd(r.old_price)], ['New', r => usd(r.new_price)], ['Admin', 'admin']] });
}

/** Resizes an image in the browser so the stored logo stays small. */
async function shrink(file, size = 96) {
  const image = await createImageBitmap(file), canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const scale = Math.min(size / image.width, size / image.height), w = image.width * scale, h2 = image.height * scale;
  canvas.getContext('2d').drawImage(image, (size - w) / 2, (size - h2) / 2, w, h2);
  return canvas.toDataURL('image/png');
}

/* Sidebar sections; a page appears only if the admin's role allows it. */
const SECTIONS = [['Overview', ['dashboard', 'customers', 'orders']], ['Commerce', ['services', 'logos', 'integration', 'pricing', 'deposits', 'promos']],
  ['Reseller', ['resellers', 'apilogs', 'apidocs']], ['Management', ['forcejoin', 'referrals', 'loyalty', 'tickets', 'notifications', 'campaigns', 'reports']],
  ['System', ['settings', 'admins', 'logs', 'health', 'account']]];

async function render() {
  let key = location.hash.slice(1);
  const allowed = SECTIONS.flatMap(s => s[1]).filter(k => pages[k] && can(pages[k][1]));
  if (!allowed.includes(key)) key = allowed[0];
  const [title, , build] = pages[key];
  $('#title').textContent = title;
  $('#side').classList.remove('open');
  const link = k => h('a', { href: '#' + k, class: k === key ? 'active' : null, title: pages[k][0], 'aria-current': k === key ? 'page' : null }, icon(k), h('span', {}, pages[k][0]));
  $('#nav').replaceChildren(...SECTIONS.flatMap(([label, keys]) => {
    const links = keys.map(k => k === 'apidocs' ? h('a', { href: (BASE || '') + '/#api-docs', target: '_blank', rel: 'noopener', title: 'API Documentation' }, icon('docs'), h('span', {}, 'API Documentation')) : allowed.includes(k) ? link(k) : null).filter(Boolean);
    return links.length ? [h('p', { class: 'section' }, label), ...links] : [];
  }));
  $('#view').replaceChildren(skeleton());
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
    $('#otp-row').hidden = true;
    await start();
  } catch (err) {
    if (err.code === 'otp_required') { $('#otp-row').hidden = false; $('#otp-row input').focus(); }
    $('#login-error').textContent = err.message;
  }
});
$('#logout').addEventListener('click', () => run(async () => { try { await api('/logout', {}); } finally { setTokens(null); showLogin(); } }));
$('#menu').addEventListener('click', () => $('#side').classList.toggle('open'));
const collapse = on => { document.body.classList.toggle('collapsed', on); $('#collapse').setAttribute('aria-expanded', String(!on)); };
try { collapse(localStorage.getItem('admin-collapsed') === '1'); } catch { /* unavailable */ }
$('#collapse').addEventListener('click', () => { const on = !document.body.classList.contains('collapsed'); collapse(on); try { localStorage.setItem('admin-collapsed', on ? '1' : ''); } catch { /* unavailable */ } });
addEventListener('keydown', e => { if (e.key === 'Escape') $('#side').classList.remove('open'); });
addEventListener('hashchange', () => { if (me && access) render(); });
$('#menu').append(icon('menu'));
$('#collapse').append(icon('chevron'));
// A tap outside the open mobile drawer only closes it.
addEventListener('click', e => {
  const side = $('#side');
  if (side.classList.contains('open') && !side.contains(e.target) && !$('#menu').contains(e.target)) { e.preventDefault(); e.stopPropagation(); side.classList.remove('open'); }
}, true);

let theme = 'light';
try { theme = localStorage.getItem('theme') || 'light'; } catch { /* unavailable */ }
document.documentElement.dataset.theme = $('#theme').value = theme;
$('#theme').addEventListener('change', e => { document.documentElement.dataset.theme = e.target.value; try { localStorage.setItem('theme', e.target.value); } catch { /* unavailable */ } });

start();
