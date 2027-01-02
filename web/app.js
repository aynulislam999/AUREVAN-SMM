'use strict';
/* AUREVAN SMM customer app: browser and Telegram Mini App. Text is only ever inserted as text. */
const $ = s => document.querySelector(s);
const tg = window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData ? window.Telegram.WebApp : null;
// Sessions are kept apart per Telegram account. This ID only names a storage slot; the server never trusts it.
const slot = tg && tg.initDataUnsafe && tg.initDataUnsafe.user ? 'tg' + tg.initDataUnsafe.user.id + ':' : '';

const memory = {};
const store = {
  get(k) { try { return localStorage.getItem(slot + k) ?? ''; } catch { return memory[k] || ''; } },
  set(k, v) { memory[k] = v; try { v ? localStorage.setItem(slot + k, v) : localStorage.removeItem(slot + k); } catch { /* private mode */ } },
};

class ApiError extends Error {
  constructor(code, message, status) { super(message); this.code = code; this.status = status; }
}

/* ---------- API ---------- */
let refreshing = null;
function setSession(t) { store.set('access', t.access_token); store.set('refresh', t.refresh_token); store.set('signedOut', ''); }
function clearSession() { store.set('access', ''); store.set('refresh', ''); }

async function request(path, { json, form, key, token } = {}) {
  const headers = {};
  if (token) headers.Authorization = 'Bearer ' + token;
  if (key) headers['Idempotency-Key'] = key;
  if (json !== undefined) headers['Content-Type'] = 'application/json';
  const body = json !== undefined ? JSON.stringify(json) : form;
  try {
    return await fetch('/api/v1' + path, { method: body === undefined ? 'GET' : 'POST', headers, body });
  } catch { throw new ApiError('network', 'No connection. Check your internet and try again.', 0); }
}

async function refresh(stale) {
  const run = async () => {
    if (store.get('access') !== stale) return; // Another tab already refreshed.
    const res = await request('/auth/refresh', { json: { refresh_token: store.get('refresh') } });
    if (res.ok) setSession(await res.json());
    else if (res.status === 401) clearSession();
    else throw new ApiError('server', 'Could not renew your session. Try again.', res.status);
  };
  // Refresh tokens are single use: one refresh at a time, across tabs where supported.
  refreshing = refreshing || (navigator.locks ? navigator.locks.request(slot + 'refresh', run) : run()).finally(() => { refreshing = null; });
  return refreshing;
}

async function api(path, options = {}) {
  const open = path.startsWith('/auth/') && path !== '/auth/logout';
  const token = open ? '' : store.get('access');
  let res = await request(path, { ...options, token });
  if (res.status === 401 && !open) {
    await refresh(token);
    if (store.get('access')) res = await request(path, { ...options, token: store.get('access') });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && !open) { clearSession(); render(); }
    if (data.error?.code === 'join_required') checkGate(true);
    throw new ApiError(data.error?.code || 'server', data.error?.message || 'Something went wrong. Please try again.', res.status);
  }
  return data;
}
const post = (path, json = {}, key) => api(path, { json, key });

/* ---------- DOM ---------- */
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  el.append(...children.flat(Infinity).filter(c => c !== null && c !== undefined && c !== false && c !== ''));
  return el;
}
const card = (...c) => h('div', { class: 'card' }, ...c);
const linkCard = (href, ...c) => h('a', { class: 'card', href }, ...c);
const muted = t => h('p', { class: 'muted' }, t);
/** Instructions, point by point. Goes after the buttons it explains. */
const rules = (items, heading = 'Please note') => items.filter(Boolean).length > 0 && h('div', { class: 'rules' }, h('h4', {}, heading), h('ul', {}, items.filter(Boolean).map(t => h('li', {}, t))));
const title = t => h('h3', {}, t);
const line = (a, b) => h('div', { class: 'line' }, h('span', {}, a), h('b', {}, String(b)));
const errorText = t => h('p', { class: 'error' }, t);
const empty = t => h('p', { class: 'muted center' }, t);
const skeleton = () => h('div', { class: 'stack', 'aria-busy': 'true', 'aria-label': 'Loading' }, [1, 2, 3].map(() => h('div', { class: 'skeleton' })));
const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
/** A figure that counts up once; the exact value is always what remains on screen. */
function figure(value, format = String, cls) {
  const el = h('b', { class: cls }, format(value)), target = Number(value);
  if (still() || !target) return el;
  let start;
  const tick = time => {
    start = start || time;
    const done = Math.min(1, (time - start) / 600);
    el.textContent = done < 1 ? format(Number((target * done).toFixed(Number.isInteger(target) ? 0 : 2))) : format(value);
    if (done < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  return el;
}
/** Bar chart of [label, value] pairs, drawn as SVG. */
function chart(label, points) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
  const max = Math.max(...points.map(p => Number(p[1])), 0);
  svg.setAttribute('viewBox', `0 0 ${points.length * 10} 60`); svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('class', 'chart'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label);
  points.forEach(([name, value], i) => {
    const height = max ? Math.max(1, Number(value) / max * 56) : 1;
    const bar = document.createElementNS(ns, 'rect'), tip = document.createElementNS(ns, 'title');
    for (const [k, v] of Object.entries({ x: i * 10 + 2, y: 60 - height, width: 6, height, rx: 1.5 })) bar.setAttribute(k, v);
    tip.textContent = `${name}: ${value}`; bar.append(tip); svg.append(bar);
  });
  return card(h('div', { class: 'line' }, h('span', {}, label), h('b', {}, points.length ? `${points[0][0]} to ${points[points.length - 1][0]}` : '')), svg);
}
/** Balances and totals: always two decimals, cut rather than rounded so a balance is never overstated. */
function cash(v) {
  if (v === null || v === undefined || v === '' || isNaN(Number(v))) return '—';
  const n = Number(v), fixed = Math.abs(n).toFixed(6).slice(0, -4);
  return (n < 0 && fixed !== '0.00' ? '-$' : '$') + fixed;
}
function usd(v) {
  if (v === null || v === undefined || v === '' || isNaN(Number(v))) return '—';
  const n = Number(v), fixed = Math.abs(n).toFixed(6).replace(/(\.\d\d\d*?)0+$/, '$1');
  return (n < 0 ? '-$' : '$') + fixed;
}
const date = v => v ? new Date(v).toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
const uuid = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');

function field(label, props = {}) {
  const input = h(props.type === 'textarea' ? 'textarea' : 'input', props.type === 'textarea' ? { rows: 4, ...props, type: null } : props);
  if (props.value != null) input.value = props.value;
  return { input, el: h('label', {}, label, input), get value() { return input.value.trim(); }, set value(v) { input.value = v; } };
}

/** A button that runs one async action at a time and shows its error underneath. */
function action(label, fn, cls) {
  const message = h('p', { class: 'error', hidden: true });
  const button = h('button', { type: 'button', class: cls }, label);
  button.addEventListener('click', async () => {
    button.disabled = true; message.hidden = true;
    try { await fn(); } catch (e) {
      message.textContent = e instanceof ApiError ? e.message : 'Something went wrong. Please try again.';
      message.hidden = false;
      if (!(e instanceof ApiError)) console.error(e);
    } finally { button.disabled = false; }
  });
  return h('div', { class: 'stack' }, button, message);
}

/** Loads one resource with loading, error and retry states. */
function load(path, render) {
  const box = h('div', { class: 'stack' }, skeleton());
  const run = async () => {
    try {
      const data = await api(path);
      box.replaceChildren(...[render(data, run)].flat(Infinity).filter(Boolean));
    } catch (e) { box.replaceChildren(errorText(e.message), h('button', { class: 'secondary', onclick: run }, 'Retry')); }
  };
  run();
  return box;
}

/** Runs `tick` every few seconds while `el` is on screen and the app is visible. */
function live(el, tick, ms = 8000) {
  let shown = false, busy = false;
  const timer = setInterval(async () => {
    if (el.isConnected) shown = true; else { if (shown) clearInterval(timer); return; }
    if (busy || document.hidden || $('#dialog').open) return;
    busy = true;
    try { await tick(); } catch { /* keep what is on screen and try again */ }
    busy = false;
  }, ms);
}
/** Like load(), but redraws by itself when the server has something new. */
function watch(path, render) {
  const box = h('div', { class: 'stack' }, skeleton());
  let seen = '';
  const draw = data => { seen = JSON.stringify(data); box.replaceChildren(...[render(data, run)].flat(Infinity).filter(Boolean)); };
  const run = async () => {
    try { draw(await api(path)); } catch (e) { box.replaceChildren(errorText(e.message), h('button', { class: 'secondary', onclick: run }, 'Retry')); }
  };
  run();
  live(box, async () => { const data = await api(path); if (JSON.stringify(data) !== seen) draw(data); });
  return box;
}

/** A paginated list with "Load more". `path` may be a function so that filters can change it. */
function paged(path, emptyText, row) {
  const rows = h('div', { class: 'stack' }), foot = h('div', { class: 'stack' });
  let page = 1, generation = 0;
  async function fetchPage() {
    const mine = ++generation, base = typeof path === 'function' ? path() : path;
    foot.replaceChildren(empty('Loading…'));
    try {
      const { items } = await api(`${base}${base.includes('?') ? '&' : '?'}page=${page}&limit=20`);
      if (mine !== generation) return;
      if (page === 1) rows.replaceChildren();
      rows.append(...items.map(row));
      foot.replaceChildren(...(page === 1 && !items.length ? [empty(emptyText)] : items.length === 20 ? [h('button', { class: 'secondary', onclick: () => { page++; fetchPage(); } }, 'Load more')] : []));
    } catch (e) { if (mine === generation) foot.replaceChildren(errorText(e.message), h('button', { class: 'secondary', onclick: fetchPage }, 'Retry')); }
  }
  fetchPage();
  const el = h('div', { class: 'stack' }, rows, foot);
  let seen = '';
  /** Re-reads the pages already shown and redraws only if something changed. */
  async function refresh() {
    const mine = generation, base = typeof path === 'function' ? path() : path, all = [];
    for (let n = 1; n <= page; n++) all.push(...(await api(`${base}${base.includes('?') ? '&' : '?'}page=${n}&limit=20`)).items);
    const next = JSON.stringify(all);
    if (mine !== generation || next === seen) return;
    seen = next;
    rows.replaceChildren(...all.map(row));
    if (!all.length) foot.replaceChildren(empty(emptyText)); else if (page === 1 && all.length < 20) foot.replaceChildren();
  }
  return { el, refresh, reload() { page = 1; seen = ''; rows.replaceChildren(); fetchPage(); } };
}

function chips(options, selected, onSelect) {
  const box = h('div', { class: 'chips' });
  const draw = value => box.replaceChildren(...options.map(([v, label]) =>
    h('button', { type: 'button', class: 'chip' + (v === value ? ' on' : ''), onclick: () => { draw(v); onSelect(v); } }, label)));
  draw(selected);
  return box;
}

function dialog(...content) {
  const d = $('#dialog');
  d.replaceChildren(h('div', { class: 'stack' }, ...content));
  if (!d.open) d.showModal();
}
const closeDialog = () => $('#dialog').close();

async function copy(value, button) {
  try { await navigator.clipboard.writeText(value); } catch {
    const t = h('textarea', {}); t.value = value; document.body.append(t); t.select(); document.execCommand('copy'); t.remove();
  }
  button.textContent = 'Copied';
}
const copyButton = (label, value) => h('button', { type: 'button', class: 'secondary', onclick: e => copy(value, e.target) }, label);

/* ---------- Icons and badges ---------- */
const ICONS = {
  refresh: 'M20 11a8 8 0 00-14-4L4 9M4 4v5h5M4 13a8 8 0 0014 4l2-2M20 20v-5h-5',
  p_telegram: 'M21 4L3 11l6 2 2 7 3-4 5 4zM9 13l12-9', p_facebook: 'M9 11a3 3 0 100-6 3 3 0 000 6zM3 20a6 6 0 0112 0M16 5a3 3 0 010 6M18 14a5 5 0 013 6',
  p_instagram: 'M4 8h4l2-3h4l2 3h4v11H4zM12 16a3 3 0 100-6 3 3 0 000 6z', p_youtube: 'M3 6h18v12H3zM10 9l5 3-5 3z', p_tiktok: 'M9 18a3 3 0 11-3-3h3V4l11 3v3M9 8l11 3',
  p_twitter: 'M4 5h16v11h-8l-5 4v-4H4zM8 9h8M8 12h5', p_whatsapp: 'M6 3h4l2 5-3 2a12 12 0 005 5l2-3 5 2v4c-9 2-17-6-15-15z', p_spotify: 'M4 15v-3a8 8 0 0116 0v3M4 14h4v6H4zM16 14h4v6h-4z',
  p_linkedin: 'M4 8h16v11H4zM9 8V5h6v3M4 13h16', p_snapchat: 'M12 21a9 9 0 100-18 9 9 0 000 18zM8 14a5 5 0 008 0M9 9h.01M15 9h.01', p_threads: 'M12 16a4 4 0 100-8 4 4 0 000 8zM16 8v6a3 3 0 005-2 9 9 0 10-4 8',
  p_discord: 'M7 8h10a5 5 0 014 9l-2 1-3-3H8l-3 3-2-1a5 5 0 014-9zM8 11v3M6.500 12.500h3M16 12h.01', p_twitch: 'M3 6h13v12H3zM16 10l5-3v10l-5-3', p_website: 'M12 21a9 9 0 100-18 9 9 0 000 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18', p_other: 'M5 12h.01M12 12h.01M19 12h.01',
  search: 'M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4',
  code: 'M8 9l-5 3 5 3M16 9l5 3-5 3M14 5l-4 14', shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z', panel: 'M4 5h16v14H4zM9 5v14', back: 'M15 5l-7 7 7 7',
  sun: 'M12 16a4 4 0 100-8 4 4 0 000 8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19',
  home: 'M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10', grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z', plus: 'M12 5v14M5 12h14',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01', wallet: 'M3 7h15a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2V6a2 2 0 012-2h11M16 13.5h.01',
  bell: 'M6 16V11a6 6 0 1112 0v5l2 2H4zM10 21h4', user: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0', help: 'M4 5h16v11H9l-5 4z',
  swap: 'M7 4L3 8l4 4M3 8h14M17 12l4 4-4 4M21 16H7', gift: 'M4 11h16v10H4zM3 7h18v4H3zM12 7v14M12 7S10 3 8 4s0 3 4 3zm0 0s2-4 4-3 0 3-4 3z',
  star: 'M12 3l2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.300l-5.6 2.9 1.1-6.2L3 9.600l6.2-.9z', cog: 'M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', ICONS[name]); svg.append(path);
  return svg;
}
const TONE = { Completed: 'good', Confirmed: 'good', Failed: 'bad', Rejected: 'bad', Canceled: 'bad', Partial: 'warn', Pending: 'warn', Verifying: 'warn' };
const badge = status => h('span', { class: 'badge ' + (TONE[status] || '') }, status);
const menu = items => h('div', { class: 'menu' }, items.map(([to, label, name]) => h('a', { href: '#' + to }, icon(name), label)));

/* ---------- Theme ---------- */
function applyTheme() {
  const mode = store.get('theme') || 'light';
  const system = tg ? tg.colorScheme : (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
  document.documentElement.dataset.theme = mode === 'system' ? system : mode;
  document.querySelector('meta[name=theme-color]').content = document.documentElement.dataset.theme === 'dark' ? '#151c27' : '#ffffff';
}

/* ---------- Auth ---------- */
let authMode = 'login', authNote = '', authEmail = '';
// Set to 'otp' when Telegram sign-in also needs the customer's second step.
let telegramState = '';
const refCode = (new URLSearchParams(location.search).get('ref') || '').replace(/[^A-Za-z0-9]/g, '').slice(0, 20);
if (refCode) authMode = 'register';

function switchAuth(mode, note = '') { authMode = mode; authNote = note; render(); }

function deviceId() {
  try {
    let id = localStorage.getItem('aurevan_device') || store.get('device');
    if (!id) id = uuid();
    localStorage.setItem('aurevan_device', id);
    return id;
  } catch { return memory.device || (memory.device = uuid()); }
}

/* ---------- Force join ---------- */
const gate = h('dialog', { class: 'gate', 'aria-label': 'Join required' });
gate.addEventListener('cancel', e => e.preventDefault());
function showGate(missing) {
  if (!gate.isConnected) document.body.append(gate);
  if (!missing.length) { if (gate.open) { gate.close(); render(); } return; }
  gate.replaceChildren(h('div', { class: 'stack' }, h('h3', {}, 'You left our channel'), h('p', {}, 'Join again to keep using AUREVAN SMM.'),
    missing.map(c => h('div', { class: 'joinrow' }, h('b', {}, c.title),
      h('a', { class: 'button', href: c.url, target: '_blank', rel: 'noopener', onclick: e => { if (tg) { e.preventDefault(); tg.openTelegramLink(c.url); } } }, 'Join'))),
    action('I have joined', () => checkGate(true), 'secondary')));
  if (!gate.open) { if ($('#dialog').open) closeDialog(); gate.showModal(); }
}
async function checkGate(fresh) {
  if (!store.get('refresh') || !config.telegram_enabled) return;
  try { showGate((await api(`/telegram/membership?device=${encodeURIComponent(deviceId())}${fresh ? '&fresh=true' : ''}`)).missing); } catch { /* the next check tries again */ }
}

async function signedIn(tokens) {
  setSession(tokens);
  authNote = '';
  location.hash = '#home';
  render();
  checkGate();
}

/** Telegram's signed identity is the login; a first visit creates the account behind the scenes. */
async function telegramSignIn(otp, referral) {
  try { return await post('/auth/telegram', { init_data: tg.initData, otp, device_id: deviceId() }); } catch (e) {
    if (e.code !== 'not_linked') throw e;
    return post('/auth/telegram/register', { init_data: tg.initData, referral_code: referral || refCode, device_id: deviceId() });
  }
}

function authScreen() {
  const name = field('Name', { maxlength: 80, autocomplete: 'name' });
  const email = field('Email', { type: 'email', autocomplete: 'email', value: authEmail });
  const code = field('8-digit code', { inputmode: 'numeric', maxlength: 8 });
  const password = field(authMode === 'reset' ? 'New password' : 'Password', { type: 'password', autocomplete: authMode === 'login' ? 'current-password' : 'new-password' });
  const referral = field('Referral code (optional)', { maxlength: 20, value: refCode });
  const heading = { login: 'Sign in', register: 'Create your account', forgot: 'Forgot password', reset: 'Set a new password', verify: 'Verify your email' }[authMode];
  const submitLabel = { login: 'Sign in', register: 'Create account', forgot: 'Send code', reset: 'Save password', verify: 'Verify' }[authMode];

  const otp = field('Authenticator or recovery code', { inputmode: 'text', autocomplete: 'one-time-code', maxlength: 20 });
  otp.el.hidden = telegramState !== 'otp';
  const askOtp = e => { if (e.code !== 'otp_required') throw e; otp.el.hidden = false; otp.input.focus(); };

  async function submit() {
    authEmail = email.value;
    const mail = email.value;
    if (authMode === 'login') {
      try { await signedIn(await post('/auth/login', { email: mail, password: password.input.value, otp: otp.value, device_id: deviceId() })); } catch (e) {
        if (e.code === 'otp_required') return askOtp(e);
        if (e.code !== 'unverified') throw e;
        await post('/auth/resend-verification', { email: mail });
        switchAuth('verify', 'We sent a verification code to your email.');
      }
    } else if (authMode === 'register') {
      const r = await post('/auth/register', { name: name.value, email: mail, password: password.input.value, referral_code: referral.value, device_id: deviceId() });
      if (r.verification_required) switchAuth('verify', 'We sent a verification code to your email.');
      else await signedIn(r);
    } else if (authMode === 'forgot') {
      await post('/auth/forgot-password', { email: mail });
      switchAuth('reset', 'If that account exists, a code has been sent.');
    } else if (authMode === 'reset') {
      await post('/auth/reset-password', { email: mail, code: code.value, password: password.input.value });
      switchAuth('login', 'Password changed. Sign in with the new password.');
    } else await signedIn(await post('/auth/verify-email', { email: mail, code: code.value }));
  }

  const button = action(submitLabel, submit);
  const telegramButton = tg && config.telegram_enabled && action('Continue with Telegram', async () => {
    try { await signedIn(await telegramSignIn(otp.value, referral.value)); } catch (e) { askOtp(e); }
  }, 'secondary');
  const link = (label, mode, cls = '') => h('button', { type: 'button', class: 'textlink ' + cls, onclick: () => switchAuth(mode) }, label);
  const under = (question, label, mode) => h('p', { class: 'authswitch' }, question, ' ', link(label, mode));
  const form = h('form', { class: 'auth', onsubmit: e => { e.preventDefault(); button.querySelector('button').click(); } },
    h('img', { src: 'aurevan-logo.png', alt: 'AUREVAN SMM', class: 'logo mid' }),
    h('h2', {}, heading),
    authNote && h('p', { class: 'note' }, authNote),
    authMode === 'register' && name.el,
    email.el,
    ['reset', 'verify'].includes(authMode) && code.el,
    authMode === 'login' && link('Forgot password?', 'forgot', 'forgot'),
    ['login', 'register', 'reset'].includes(authMode) && password.el,
    authMode === 'login' && otp.el,
    authMode === 'register' && referral.el,
    button,
    h('input', { type: 'submit', hidden: true }),
    ['login', 'register'].includes(authMode) && telegramButton,
    authMode === 'login' ? under('Don\'t have an account?', 'Create account', 'register')
      : authMode === 'register' ? under('Already have an account?', 'Sign in', 'login')
        : under('', 'Back to sign in', 'login'));
  return form;
}

function onboarding() {
  const pages = [
    ['Welcome to AUREVAN SMM', 'Browse social media marketing services and see the price before you order.'],
    ['Track every order', 'Follow status, request refills and cancellations where a service supports them.'],
    ['Add funds with USDT', 'Deposit USDT on BNB Smart Chain (BEP20). Payments are verified on the blockchain.'],
  ];
  let i = 0;
  const box = h('div', { class: 'center' });
  const done = () => { store.set('onboarded', '1'); render(); };
  const draw = () => box.replaceChildren(h('img', { src: 'aurevan-logo.png', alt: 'AUREVAN SMM', class: 'logo big' }), h('h2', {}, pages[i][0]), muted(pages[i][1]),
    h('button', { onclick: () => { if (i === pages.length - 1) done(); else { i++; draw(); } } }, i === pages.length - 1 ? 'Get started' : 'Next'),
    h('button', { class: 'secondary', onclick: done }, 'Skip'));
  draw();
  return box;
}

/* ---------- Screens ---------- */
let config = {};

const TAGS = { same_device: 'Same Device', same_ip: 'Same IP', same_email: 'Same Email', unique: 'Unique' };
const tagBadge = (tag, blocked) => h('span', { class: 'badge ' + (tag !== 'unique' ? 'bad' : blocked ? 'warn' : 'good') }, tag === 'unique' && blocked ? 'Blocked' : TAGS[tag] || tag);
const OPEN = ['Pending', 'Processing', 'In Progress'];
/** How much of an order has been delivered, from the provider's "remaining" count. */
function progress(o) {
  const done = o.status === 'Completed' ? o.quantity : o.remains === null || o.remains === '' || o.remains === undefined ? null : Math.max(0, o.quantity - Number(o.remains));
  if (done === null || ['Canceled', 'Failed'].includes(o.status)) return null;
  const percent = Math.min(100, Math.floor(done * 100 / o.quantity));
  const level = percent >= 100 ? 'full' : percent >= 66 ? 'high' : percent >= 33 ? 'mid' : 'low';
  return h('div', { class: 'progress ' + level }, h('progress', { max: o.quantity, value: done, 'aria-label': 'Delivered' }),
    h('div', { class: 'line' }, h('span', {}, `${done} of ${o.quantity} delivered`), h('b', {}, percent + '%')));
}
const orderRow = o => linkCard('#order/' + o.id,
  h('div', { class: 'line' }, h('span', { class: 'muted' }, `#${o.id} · ${date(o.created_at)}`), badge(o.status)),
  title(o.service_name), muted(o.target), line('Quantity ' + o.quantity, usd(o.charge)), OPEN.includes(o.status) && progress(o));
const serviceRow = s => linkCard('#service/' + s.id, muted(s.category), title(s.name), line(`${usd(s.price_per_1000)} per 1000`, `${s.min}–${s.max}`));

function telegramPrompt() {
  return load('/profile', (p, reload) => p.telegram_linked ? [] : card(title('Link this Telegram account'),
    muted('Sign in automatically next time and receive order updates as bot messages.'),
    action('Link Telegram', async () => {
      await post('/telegram/link', { init_data: tg.initData });
      if (tg.isVersionAtLeast && tg.isVersionAtLeast('6.9')) tg.requestWriteAccess();
      await reload();
    })));
}

function serviceDetail(s, reload) {
  return [
    muted(s.category), h('h2', {}, s.name),
    card(line('Price per 1000', usd(s.price_per_1000)), line('Minimum', s.min), line('Maximum', s.max), line('Refill', s.refill ? 'Eligible' : 'Not available'), line('Cancellation', s.cancel ? 'Eligible' : 'Not available')),
    s.description && card(title('Description'), h('p', {}, s.description)),
    s.delivery_info && card(title('Delivery'), h('p', {}, s.delivery_info)),
    h('a', { class: 'button', href: '#new/' + s.id }, 'Order this service'),
    action(s.favorite ? 'Remove from favorites' : 'Add to favorites', async () => { await post('/favorites/' + s.id, { on: !s.favorite }); await reload(); }, 'secondary'),
  ];
}

/* ---------- Category and service pickers ---------- */
const picked = { platform: '' }; // kept while moving between screens
async function allServices(query) {
  const all = [];
  for (let page = 1; page <= 30; page++) {
    const { items } = await api(`/services?limit=100&page=${page}${query}`);
    all.push(...items);
    if (items.length < 100) break;
  }
  return all;
}
/** One button per platform, four in a row; the chosen platform's services are listed underneath. */
function platformPicker() {
  const box = h('div', { class: 'stack' }, skeleton()), grid = h('div', { class: 'platforms' }), below = h('div', { class: 'stack' });
  let platforms = [];
  async function show() {
    const platform = platforms.find(p => p.key === picked.platform);
    grid.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.key === picked.platform)));
    if (!platform) return below.replaceChildren();
    below.replaceChildren(skeleton());
    try {
      const services = await allServices('&platform=' + platform.key);
      if (picked.platform !== platform.key) return;
      const list = h('div', { class: 'picklist open' });
      const draw = q => {
        const shown = services.filter(s => (s.name + ' ' + s.category).toLowerCase().includes(q));
        let category = null;
        list.replaceChildren(...(shown.length ? shown.flatMap(s => {
          const head = s.category !== category ? h('h4', { class: 'pickhead' }, category = s.category) : null;
          return [head, h('a', { class: 'pick', href: '#new/' + s.id }, h('span', {}, s.name),
            h('small', {}, `${usd(s.price_per_1000)} per 1000 · ${s.min}–${s.max}`))].filter(Boolean);
        }) : [empty('Nothing matches.')]));
      };
      draw('');
      below.replaceChildren(h('h3', { class: 'section' }, `${platform.name} · ${services.length} services`),
        h('input', { type: 'search', placeholder: 'Search a service', 'aria-label': 'Search a service', oninput: e => draw(e.target.value.trim().toLowerCase()) }), list);
    } catch (e) { below.replaceChildren(errorText(e.message), h('button', { class: 'secondary', onclick: show }, 'Retry')); }
  }
  async function start() {
    try { platforms = (await api('/platforms')).items; } catch (e) { return box.replaceChildren(errorText(e.message), h('button', { class: 'secondary', onclick: start }, 'Retry')); }
    if (!platforms.length) return box.replaceChildren(empty('Services will appear here soon.'));
    grid.replaceChildren(...platforms.map(p => h('button', { type: 'button', class: 'platform p-' + p.key, 'data-key': p.key, 'aria-pressed': 'false', onclick: () => { picked.platform = p.key; show(); } },
      h('i', {}, p.logo ? h('img', { src: p.logo, alt: '' }) : icon('p_' + p.key)), h('span', {}, p.name))));
    box.replaceChildren(grid, below);
    show();
  }
  start();
  return box;
}

const screens = {
  home: ['AUREVAN SMM', () => {
    return [
    tg && config.telegram_enabled && telegramPrompt(),
    watch('/dashboard', d => [
      h('div', { class: 'card hero' }, muted('Available balance'), figure(d.balance, cash, 'money'),
        h('div', { class: 'actions' }, h('a', { class: 'button', href: '#funds' }, 'Add funds'), h('a', { class: 'button secondary', href: '#new' }, 'New order'))),
      h('div', { class: 'stats' }, [['Total deposits', d.total_deposits, cash], ['Total spending', d.total_spending, cash], ['Today’s orders', d.today_orders], ['Total orders', d.total_orders],
        ['Pending', d.pending], ['Active', d.processing], ['Completed', d.completed]].map(([k, v, format]) => card(figure(v, format), muted(k)))),
      h('div', { class: 'quick' }, [['support', 'Support', 'help'], ['transactions', 'History', 'swap'], ['referrals', 'Referrals', 'gift'], ['api', 'API', 'code']]
        .map(([to, t, name]) => h('a', { href: '#' + to }, icon(name), t))),
      chart('Spending, last 14 days (USD)', d.daily_spending.map(x => [x.day, Number(x.amount)])),
      h('h3', { class: 'section' }, 'Popular services'), d.popular_services.length ? d.popular_services.map(serviceRow) : empty('Services will appear here soon.'),
    ]),
  ];
  }],

  services: ['Services', () => platformPicker()],

  service: ['Service', id => load('/services/' + id, serviceDetail)],

  new: ['New order', id => {
    return id ? load('/services/' + id, orderForm) : platformPicker();
  }],

  orders: ['My orders', () => {
    let q = '', status = '', timer;
    const list = paged(() => `/orders?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}`, 'No orders found.', orderRow);
    const search = field('Search by ID, service or link', { type: 'search', oninput: () => { clearTimeout(timer); timer = setTimeout(() => { q = search.value; list.reload(); }, 350); } });
    live(list.el, list.refresh);
    return [search.el, chips([['', 'All'], ...['Pending', 'Processing', 'In Progress', 'Completed', 'Partial', 'Canceled', 'Failed'].map(s => [s, s])], '', v => { status = v; list.reload(); }), list.el];
  }],

  order: ['Order', id => watch('/orders/' + id, (o, reload) => {
    const act = (label, kind) => action(label, async () => { await post(`/orders/${id}/${kind}`); await reload(); }, 'secondary');
    return [
      h('div', { class: 'card track' },
        h('div', { class: 'line' }, h('span', {}, OPEN.includes(o.status) ? h('span', { class: 'livedot' }, 'Live') : 'Final status'), badge(o.status)),
        !['Canceled', 'Failed'].includes(o.status) && h('ol', { class: 'steps' }, ['Placed', 'Processing', 'In progress', o.status === 'Partial' ? 'Partial' : 'Completed'].map((name, i) =>
          h('li', { class: i <= ({ Pending: 0, Processing: 1, 'In Progress': 2 }[o.status] ?? 3) ? 'done' : null }, name))),
        progress(o),
        null),
      card(title(o.service_name), muted(o.target), line('Order ID', '#' + id), line('Status', o.status), line('Quantity', o.quantity), line('Amount', usd(o.charge)),
        Number(o.refunded) > 0 && line('Refunded', usd(o.refunded)), o.start_count !== null && o.start_count !== '' && line('Start count', o.start_count),
        o.remains !== null && o.remains !== '' && line('Remaining', o.remains), line('Created', date(o.created_at)), o.cancel_status && line('Cancellation request', o.cancel_status)),
      o.can_refill && act('Request refill', 'refill'), o.can_cancel && act('Request cancellation', 'cancel'),
      o.refills?.length > 0 && card(title('Refill requests'), o.refills.map(r => line(date(r.created_at), r.status))),
      card(title('Timeline'), o.history.map(x => line(date(x.created_at), x.status))),
      rules(OPEN.includes(o.status) ? ['This page updates by itself.', 'Keep the link public until the order finishes.'] : []),
    ];
  })],

  wallet: ['Wallet', () => load('/wallet', w => [
    h('div', { class: 'card hero' }, muted('Available balance'), h('div', { class: 'money' }, cash(w.balance)), h('a', { class: 'button', href: '#funds' }, 'Add funds')),
    card(line('Total deposits', cash(w.total_deposits)), line('Total spending', cash(w.total_spending))),
    menu([['transactions', 'Transaction history', 'swap'], ['rewards', 'Rewards', 'star']]),
  ])],

  transactions: ['Transactions', () => paged('/transactions', 'No transactions yet.', t => card(
    line(t.type.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase()), usd(t.amount)), h('p', {}, t.description),
    muted(`#${t.id} · ${t.status} · ${date(t.created_at)} · balance ${cash(t.balance_after)}`))).el],

  funds: ['Add funds', id => {
    if (id) return depositDetail(id);
    const amount = field('Amount in USD', { inputmode: 'decimal' });
    return [card(title('Deposit USDT (BEP20)'),
      config.deposits_available === false ? errorText('Deposits are temporarily unavailable.')
        : [amount.el, action('Continue', async () => { const d = await post('/deposits', { amount: amount.value }); location.hash = '#funds/' + d.id; })]),
      title('Your deposits'),
      paged('/deposits', 'No deposits yet.', d => linkCard('#funds/' + d.id, h('div', { class: 'line' }, h('span', {}, `#${d.id} · ${d.pay_amount} USDT`), badge(d.status)), muted(date(d.created_at)))).el,
      rules(['USDT on BNB Smart Chain (BEP20) only.', `Minimum deposit ${usd(config.min_deposit)}.`])];
  }],

  notifications: ['Notifications', () => {
    const list = paged('/notifications', 'No notifications yet.', n => card(h('h3', {}, !n.read && h('span', { class: 'dot', role: 'img', 'aria-label': 'Unread' }), n.title), h('p', {}, n.body), muted(date(n.created_at))));
    setTimeout(() => { if (location.hash === '#notifications') post('/notifications/read').catch(() => {}); }, 1500);
    return [list.el];
  }],

  support: ['Support', () => {
    let category = 'Other';
    const subject = field('Subject', { maxlength: 120 }), message = field('How can we help?', { type: 'textarea', maxlength: 2000 });
    const categories = config.support_categories?.length ? config.support_categories : ['Order', 'Deposit', 'Account', 'Other'];
    return [card(title('New ticket'), chips(categories.map(c => [c, c]), category, v => { category = v; }), subject.el, message.el,
      action('Send', async () => { const r = await post('/tickets', { category, subject: subject.value, message: message.value }); location.hash = '#ticket/' + r.id; })),
      title('Your tickets'),
      paged('/tickets', 'No tickets yet.', t => linkCard('#ticket/' + t.id, line(t.subject, t.status), muted(`${t.category} · ${date(t.updated_at)}`))).el];
  }],

  ticket: ['Ticket', id => load('/tickets/' + id, (t, reload) => {
    const reply = field('Reply', { type: 'textarea', maxlength: 2000 });
    const file = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,application/pdf' });
    return [title(t.subject), muted(`${t.category} · ${t.status}`),
      t.messages.map(m => card(muted(m.from_support ? 'AUREVAN Support' : 'You'), h('p', {}, m.body), muted(date(m.created_at)))),
      t.attachments.map(a => attachment(a)),
      t.status !== 'Closed' && [
        card(h('label', {}, 'Attach screenshot or PDF (2 MB max)', file), action('Upload file', async () => {
          const f = file.files[0];
          if (!f) throw new ApiError('invalid', 'Choose a file first');
          if (f.size > 2 * 1024 * 1024) throw new ApiError('too_large', 'Files must be 2 MB or smaller');
          const form = new FormData(); form.append('file', f);
          await api(`/tickets/${id}/attachments`, { form });
          await reload();
        }, 'secondary')),
        reply.el, action('Send reply', async () => { await post(`/tickets/${id}/reply`, { message: reply.value }); await reload(); })]];
  })],

  settings: ['Settings', () => [
    card(title('App theme'), chips([['light', 'Light'], ['dark', 'Dark'], ['system', 'System default']], store.get('theme') || 'light', v => { store.set('theme', v); applyTheme(); })),
    load('/profile', (p, reload) => [
      card(title('Notifications'), muted('Promotional messages. Order and payment updates always appear in the app.'),
        action(p.notifications_enabled ? 'Turn promotions off' : 'Turn promotions on', async () => { await post('/profile', { notifications_enabled: !p.notifications_enabled }); await reload(); }, 'secondary'),
        action(p.marketing_email ? 'Turn offer emails off' : 'Turn offer emails on', async () => { await post('/profile', { marketing_email: !p.marketing_email }); await reload(); }, 'secondary')),
      config.telegram_enabled && card(title('Telegram'), muted(p.telegram_linked ? 'Linked. Order updates are sent to you by the bot.' : 'Not linked. Open this app from our Telegram bot to link it.'),
        p.telegram_linked && action('Unlink Telegram', async () => { await post('/telegram/unlink'); await reload(); }, 'secondary'),
        !p.telegram_linked && tg && action('Link Telegram', async () => { await post('/telegram/link', { init_data: tg.initData }); await reload(); })),
    ]),
    [['privacy_policy', 'Privacy policy'], ['terms', 'Terms and conditions'], ['about', 'About AUREVAN SMM']].map(([k, t]) => h('a', { class: 'button secondary', href: '#page/' + k }, t)),
    action('Sign out', signOut, 'secondary'),
  ]],

  referrals: ['Referrals', () => load('/referrals', r => {
    const link = r.referral_link || location.origin;
    const text = `Join me on AUREVAN SMM: ${link}`;
    const percent = Number(r.percent);
    return [card(muted('Your code'), h('h2', {}, r.referral_code), h('p', { class: 'address' }, link), copyButton('Copy link', link),
      h('button', { onclick: async e => {
        if (tg) tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent('Join me on AUREVAN SMM')}`);
        else if (navigator.share) navigator.share({ text }).catch(() => {});
        else await copy(text, e.target);
      } }, 'Share')),
      card(line('Friends invited', r.invited), line('Friends who earned you money', r.rewarded), line('Total earned', usd(r.earned))),
      r.history.length > 0 && card(title('Your friends'), r.history.map(x => h('div', { class: 'friend' },
        h('div', { class: 'line' }, h('b', {}, x.name || 'Friend'), tagBadge(x.tag, x.blocked)),
        h('div', { class: 'line muted' }, h('span', {}, date(x.joined_at)), h('span', {}, x.amount === null ? 'Nothing yet' : usd(x.amount)))))),
      rules([
        !r.enabled && 'Referral rewards are not active right now.',
        r.enabled && (percent > 0 ? `You earn ${percent}% of what an invited friend spends.` : `You earn ${usd(r.reward)} when a friend completes an eligible order.`),
        'A friend on the same device or the same internet connection as you is counted, but earns no reward.',
        'Green “Unique” friends earn you rewards.',
      ])];
  })],

  rewards: ['Rewards', () => load('/loyalty', (l, reload) => {
    let requestId = uuid();
    const points = field('Points to redeem', { inputmode: 'numeric', oninput: () => { requestId = uuid(); } });
    return [card(muted('Reward points'), h('div', { class: 'money' }, String(l.points)), l.tier && line('Tier', l.tier)),
      l.enabled ? card(muted(`${l.points_per_usd_redeem} points = $1. Minimum ${l.min_redeem} points.`), points.el,
        action('Redeem to wallet', async () => { await post('/loyalty/redeem', { points: points.value, request_id: requestId }); await reload(); }))
        : muted('The rewards programme is not active right now.'),
      l.history.map(x => card(line(x.description, x.points), muted(date(x.created_at))))];
  })],

  page: ['Information', key => [h('p', {}, (['privacy_policy', 'terms', 'about'].includes(key) && config[key]) || 'This information has not been published yet.')]],
};

const duration = m => m < 60 ? `${m} minutes` : m < 2880 ? `${Math.round(m / 60)} hours` : `${Math.round(m / 1440)} days`;

function orderForm(service) {
  const fields = service.fields.map(f => [f.name, field(f.label, { type: f.type === 'textarea' ? 'textarea' : 'text', inputmode: f.type === 'number' ? 'numeric' : null, oninput: () => estimate() })]);
  const promo = field('Promo code (optional)', { maxlength: 30 });
  const cost = h('div', { class: 'line', hidden: true });
  const value = name => fields.find(f => f[0] === name)?.[1].value || '';
  function estimate() {
    const total = Number(value('quantity')) * Number(value('runs') || 1);
    cost.hidden = !total;
    cost.replaceChildren(h('span', {}, 'Estimated cost'), h('b', {}, usd(total * Number(service.price_per_1000) / 1000)));
  }
  const payload = () => {
    const out = { service_id: service.id };
    if (promo.value) out.promo_code = promo.value;
    for (const [name, f] of fields) out[name] = f.value;
    return out;
  };

  async function review() {
    const order = payload();
    const q = await post('/orders/quote', order);
    dialog(title('Confirm order'), h('p', {}, service.name), muted(order.link || ''), line('Quantity', order.quantity || ''),
      order.runs && line('Drip-feed', `${order.runs} runs, every ${order.interval || ''} min`),
      line('Subtotal', usd(q.subtotal)), line('Discount', usd(q.discount)), line('Total', usd(q.total)), line('Wallet balance', cash(q.balance)),
      q.sufficient ? action('Place order', () => place(order)) : [errorText('Insufficient balance.'), h('button', { onclick: () => { closeDialog(); location.hash = '#funds'; } }, 'Add funds')],
      h('button', { class: 'secondary', onclick: closeDialog }, 'Back'),
      h('div', { class: 'rules' }, h('h4', {}, 'Delivery time'), h('p', {}, q.delivery_info || (q.recent_minutes ? `Recent orders of this service finished in about ${duration(q.recent_minutes)}.` : 'Depends on the service and current demand.'))),
      q.description && h('div', { class: 'rules' }, h('h4', {}, 'About this service'), h('p', {}, q.description)),
      rules(String(q.rules || '').split('\n').map(x => x.trim()), 'Rules'));
  }

  async function place(order) {
    // The same order keeps the same key until the server answers, so a retry cannot charge twice.
    const signature = JSON.stringify(order);
    const [saved, ...rest] = store.get('pending').split('\n');
    const key = rest.join('\n') === signature ? saved : uuid();
    store.set('pending', key + '\n' + signature);
    let placed;
    try { placed = await post('/orders', order, key); } catch (e) {
      if (e.status >= 400 && e.status < 500) store.set('pending', '');
      throw e;
    }
    store.set('pending', '');
    const failed = placed.status === 'Failed';
    dialog(title(failed ? 'Order not placed' : 'Order received'),
      h('p', {}, failed ? 'The order could not be placed. Your payment was returned to your wallet.' : `Order #${placed.id} is ${placed.status.toLowerCase()}.`),
      h('button', { onclick: () => { closeDialog(); location.hash = '#order/' + placed.id; } }, 'View order'));
  }

  return [muted(service.category), title(service.name), muted(`${usd(service.price_per_1000)} per 1000 · ${service.min}–${service.max}`),
    fields.map(f => f[1].el), promo.el, cost, action('Review order', review)];
}

function qr(rows) {
  const ns = 'http://www.w3.org/2000/svg', size = rows.length + 8;
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${size} ${size}`); svg.setAttribute('class', 'qr'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Receiving address QR code');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', rows.map((row, y) => [...row].map((c, x) => c === '1' ? `M${x + 4} ${y + 4}h1v1h-1z` : '').join('')).join(''));
  svg.append(path);
  return svg;
}

const step = (n, text) => h('div', { class: 'step' }, h('b', {}, String(n)), h('h3', {}, text));

function depositDetail(id, base = '/deposits', back = '#funds') {
  return [load(base + '/' + id, (d, reload) => {
    const hash = field('Transaction hash (0x…) or BscScan link', { autocomplete: 'off', maxlength: 200 });
    const open = ['Pending', 'Rejected', 'Failed'].includes(d.status);
    if (d.status === 'Verifying') {
      // Check again by itself while this screen stays open.
      setTimeout(() => { if (location.hash === `${back}/${id}` && $('#view').isConnected) reload(); }, 10000);
    }
    return [
      d.reason && errorText(d.reason),
      d.status === 'Confirmed' && card(h('div', { class: 'line' }, badge(d.status), h('b', {}, usd(d.credited_amount) + ' added to your wallet')), muted(d.tx_hash)),
      d.status === 'Verifying' && card(h('div', { class: 'line' }, h('span', {}, 'Checking your payment'), badge(d.status)), muted(d.tx_hash)),
      open && [
        h('div', { class: 'card compact' }, step(1, 'Send this exact amount'), h('div', { class: 'amount' }, `${d.pay_amount} USDT`), copyButton('Copy amount', d.pay_amount)),
        card(step(2, 'To this address'), load(`${base}/${id}/qr`, q => qr(q.rows)), h('p', { class: 'address' }, d.receiving_address), copyButton('Copy address', d.receiving_address)),
        card(step(3, 'Paste the transaction hash'), hash.el, action('Verify payment', async () => {
          if (!/0x[0-9a-fA-F]{64}/.test(hash.value)) throw new ApiError('invalid', 'Enter the full transaction hash (66 characters, starting with 0x)');
          await post(`${base}/${id}/submit`, { tx_hash: hash.value }); await reload();
        }))],
      rules(open ? [
        'Send USDT on BNB Smart Chain (BEP20) only.',
        'The address must receive exactly the amount shown, including every decimal.',
        'If your exchange takes a fee, add it on top.',
        'After sending, paste the transaction hash above and tap Verify payment.',
      ] : d.status === 'Verifying' ? ['Verification continues by itself.', 'Your wallet is credited once the payment has enough confirmations.'] : [])];
  })];
}

function attachment(a) {
  const preview = h('div', { class: 'stack' });
  return card(muted(`${a.filename} · ${Math.ceil(a.size / 1024)} KB`), action('Download ' + a.filename, async () => {
    if (tg) {
      // Telegram's web views cannot save blobs, so they get a short-lived link instead.
      const url = location.origin + (await api(`/attachments/${a.id}/link`)).path;
      if (tg.isVersionAtLeast('8.0')) tg.downloadFile({ url, file_name: a.filename });
      else tg.openLink(url);
      return;
    }
    let res = await request('/attachments/' + a.id, { token: store.get('access') });
    if (res.status === 401) { await refresh(store.get('access')); res = await request('/attachments/' + a.id, { token: store.get('access') }); }
    if (!res.ok) throw new ApiError('server', 'Download failed', res.status);
    const url = URL.createObjectURL(await res.blob());
    if (a.mime.startsWith('image/')) preview.replaceChildren(h('img', { src: url, alt: a.filename, class: 'preview' }));
    const link = h('a', { href: url, download: a.filename }); document.body.append(link); link.click(); link.remove();
  }, 'secondary'), preview);
}

async function signOut() {
  try { await post('/auth/logout'); } catch { /* the local session is removed regardless */ }
  clearSession();
  store.set('signedOut', '1');
  authMode = 'login'; authNote = '';
  location.hash = '';
  render();
}

/* ---------- Router ---------- */
const TABS = ['home', 'services', 'new', 'orders', 'profile'];
let booted = false;

function render() {
  if (!booted) return;
  if ($('#dialog').open) closeDialog();
  const view = $('#view');
  const [name, arg] = location.hash.slice(1).split('/');
  const chrome = show => { $('#top').hidden = !show; $('#tabs').hidden = true; if (tg) tg.BackButton.hide(); };
  if (config.maintenance) {
    chrome(false);
    view.replaceChildren(h('div', { class: 'center' }, h('img', { src: 'aurevan-logo.png', alt: 'AUREVAN SMM', class: 'logo' }), h('h2', {}, 'Under maintenance'),
      h('p', {}, config.maintenance_message), h('button', { class: 'secondary', onclick: loadConfig }, 'Check again')));
    return;
  }
  if (!store.get('refresh')) {
    chrome(false);
    view.replaceChildren(store.get('onboarded') || refCode ? authScreen() : onboarding());
    return;
  }
  const key = Object.hasOwn(screens, name) ? name : 'home';
  const [heading, build] = screens[key];
  const id = key === 'page' ? arg : /^\d{1,15}$/.test(arg || '') ? arg : '';
  if (['service', 'order', 'ticket', 'api-deposit'].includes(key) && !id) { location.hash = '#home'; return; }
  const isTab = TABS.includes(key) && !id;
  $('#top').hidden = false;
  $('#title').textContent = heading;
  $('#back').hidden = isTab || !!tg;
  $('#tabs').hidden = false;
  $('#tabs').classList.toggle('sub', !isTab);
  if (tg) { if (isTab) tg.BackButton.hide(); else tg.BackButton.show(); }
  document.querySelectorAll('#tabs a').forEach(a => a.classList.toggle('on', a.hash === '#' + key));
  view.replaceChildren(h('div', { class: 'stack' }, build(id)));
  window.scrollTo(0, 0);
}

async function loadConfig() {
  try {
    const next = await api('/config');
    const changed = !!next.maintenance !== !!config.maintenance;
    config = next;
    if (changed && booted) render();
  } catch { /* screens report their own connection errors */ }
}

async function boot() {
  $('#theme-toggle').addEventListener('click', () => { store.set('theme', document.documentElement.dataset.theme === 'light' ? 'dark' : 'light'); applyTheme(); });
  const collapse = on => document.body.classList.toggle('collapsed', on);
  collapse(store.get('collapsed') === '1');
  $('#collapse').addEventListener('click', () => { const on = !document.body.classList.contains('collapsed'); collapse(on); store.set('collapsed', on ? '1' : ''); });
  document.querySelectorAll('[data-icon]').forEach(el => el.prepend(icon(el.dataset.icon)));
  // Telegram passes launch data in the URL fragment; the SDK has read it by now.
  if (location.hash.startsWith('#tgWebApp')) history.replaceState(null, '', location.pathname + location.search);
  applyTheme();
  if (tg) { tg.ready(); tg.expand(); tg.BackButton.onClick(() => history.back()); }
  $('#back').addEventListener('click', () => history.back());
  $('#dialog').addEventListener('cancel', e => { e.preventDefault(); if (!$('#dialog button:disabled')) closeDialog(); });
  await Promise.all([loadConfig(), new Promise(r => setTimeout(r, 900))]);
  if (tg && config.telegram_enabled && !store.get('refresh') && !store.get('signedOut')) {
    try { setSession(await telegramSignIn()); store.set('onboarded', '1'); } catch (e) {
      if (e.code === 'otp_required') { telegramState = 'otp'; authNote = e.message; }
      else authNote = 'Telegram sign-in did not work: ' + e.message;
    }
  }
  booted = true;
  window.addEventListener('hashchange', render);
  render();
  checkGate();
  setInterval(() => { if (!document.hidden) checkGate(); }, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkGate(gate.open); });
  // Picks up maintenance mode while the app is open.
  setInterval(loadConfig, 60000);
}

boot();
