/* Profile, account security and sign-in history. Uses the helpers in app.js. */

let photo = null; // { user, url } for this session
/** The initial, replaced by the Telegram photo when the account is linked and has one. */
function avatar(p) {
  const el = h('div', { class: 'avatar', 'aria-hidden': 'true' }, (p.name || p.email || 'A').trim().charAt(0).toUpperCase());
  if (!p.telegram_linked) return el;
  const show = url => el.replaceChildren(h('img', { src: url, alt: '' }));
  if (photo?.user === p.referral_code) { show(photo.url); return el; }
  request('/profile/photo', { token: store.get('access') }).then(async res => {
    if (!res.ok) return;
    photo = { user: p.referral_code, url: URL.createObjectURL(await res.blob()) };
    show(photo.url);
  }).catch(() => {});
  return el;
}
const yesNo = on => h('span', { class: 'badge ' + (on ? 'good' : 'warn') }, on ? '2-step on' : '2-step off');

function showRecovery(codes, done) {
  dialog(h('h3', {}, 'Save your recovery codes'), h('p', { class: 'warning' }, 'Each code works once if you lose your phone. They are shown only now.'),
    h('p', { class: 'address' }, codes.join('  ')), copyButton('Copy codes', codes.join('\n')),
    h('button', { class: 'secondary', onclick: () => { closeDialog(); done(); } }, 'I have saved them'));
}

function twoStep(s, reload) {
  const password = field('Account password', { type: 'password', autocomplete: 'current-password' });
  const code = field('6-digit code', { inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 12 });
  if (s.totp_enabled) {
    return card(h('div', { class: 'line' }, h('span', {}, 'Google Authenticator'), yesNo(true)), muted(`${s.recovery_codes_left} recovery codes left.`),
      password.el, code.el, action('Turn off two-step sign-in', async () => { await post('/security/2fa/disable', { password: password.input.value, code: code.value }); await reload(); }, 'secondary'));
  }
  const box = h('div', { class: 'stack' }, password.el, action('Set up authenticator', async () => {
    const setup = await post('/security/2fa/setup', { password: password.input.value });
    const picture = qr(setup.rows); picture.setAttribute('aria-label', 'Authenticator setup QR code');
    box.replaceChildren(muted('Scan with Google Authenticator, or enter this key by hand.'), picture, h('p', { class: 'address' }, setup.secret), copyButton('Copy key', setup.secret),
      code.el, action('Turn on', async () => { const r = await post('/security/2fa/enable', { code: code.value }); showRecovery(r.recovery_codes, reload); }));
  }));
  return card(h('div', { class: 'line' }, h('span', {}, 'Google Authenticator'), yesNo(false)), muted('Asks for a code from your phone each time you sign in.'), box);
}

function credentialsCard(reload) {
  const email = field('Email', { type: 'email', autocomplete: 'email' }), password = field('New password (8+ characters)', { type: 'password', autocomplete: 'new-password' });
  return card(title('Add email and password'), muted('Your account was created with Telegram. Add these to sign in on the web and recover the account.'),
    email.el, password.el, action('Save sign-in details', async () => { await post('/security/credentials', { email: email.value, password: password.input.value }); await reload(); }));
}

Object.assign(screens, {
  security: ['Security', () => load('/security', (s, reload) => [
    s.password_set ? twoStep(s, reload) : credentialsCard(reload),
    h('a', { class: 'button secondary', href: '#sessions' }, 'Active sessions'),
    h('h3', { class: 'section' }, 'Sign-in history'),
    s.logins.length ? s.logins.map(x => card(h('div', { class: 'line' }, h('span', {}, date(x.created_at)), h('span', { class: 'badge ' + (x.ok ? 'good' : 'bad') }, x.ok ? 'Signed in' : 'Failed')),
      muted(`${x.method === 'telegram' ? 'Telegram' : 'Password'} · ${x.ip || 'unknown address'}`), muted(String(x.agent || '').slice(0, 90)))) : empty('No sign-ins recorded yet.'),
  ])],

  profile: ['Profile', () => load('/profile', (p, reload) => {
    const saved = async () => { closeDialog(); await reload(); };
    const popup = (heading, ...content) => dialog(h('div', { class: 'sheethead' }, h('h3', {}, heading), h('button', { type: 'button', class: 'secondary', onclick: closeDialog }, 'Close')), ...content);
    const details = () => {
      const name = field('Display name', { value: p.name, maxlength: 80 });
      popup('Account details', name.el, action('Save name', async () => { await post('/profile', { name: name.value }); await saved(); }),
        p.email && line('Email', p.email), line('Referral code', p.referral_code), copyButton('Copy referral code', p.referral_code));
    };
    const password = () => {
      const current = field('Current password', { type: 'password', autocomplete: 'current-password' }), next = field('New password', { type: 'password', autocomplete: 'new-password' });
      const done = h('p', { class: 'note', hidden: true }, 'Password changed.');
      popup('Change password', current.el, next.el, action('Change password', async () => {
        await post('/profile/password', { current_password: current.input.value, new_password: next.input.value });
        current.value = ''; next.value = ''; done.hidden = false;
      }), done);
    };
    const telegram = () => popup('Telegram', line('Name', p.name || '—'), line('Username', p.telegram.username ? '@' + p.telegram.username : 'Not set'), line('Telegram ID', p.telegram.id));
    const option = (label, name, onclick) => h('button', { type: 'button', class: 'option', onclick }, icon(name), h('span', {}, label));
    const handle = p.telegram?.username ? '@' + p.telegram.username : '';
    return [
      h('div', { class: 'card hero profile' }, avatar(p),
        h('h2', {}, p.name || 'Your account'), muted(p.email || handle || 'Signed in with Telegram'),
        p.telegram && muted((p.email && handle ? handle + ' · ' : '') + 'Telegram ID ' + p.telegram.id),
        h('div', { class: 'chips' }, yesNo(p.totp_enabled), p.telegram_linked ? h('span', { class: 'badge' }, 'Telegram linked') : null),
        muted('Member since ' + date(p.created_at))),
      h('div', { class: 'quick' }, [['wallet', 'Wallet', 'wallet'], ['security', 'Security', 'shield'], ['referrals', 'Referrals', 'gift'], ['rewards', 'Rewards', 'star'],
        ['support', 'Support', 'help'], ['notifications', 'Alerts', 'bell'], ['api', 'API', 'code'], ['settings', 'Settings', 'cog']].map(([to, t, i]) => h('a', { href: '#' + to }, icon(i), t))),
      h('div', { class: 'menu' },
        option('Account details', 'user', details),
        p.password_set ? option('Change password', 'shield', password) : option('Add email and password', 'shield', () => popup('Email and password', credentialsCard(saved))),
        p.telegram && option('Telegram details', 'user', telegram),
        !p.password_set && tg && option('I already have an account', 'swap', signOut)),
      menu([['transactions', 'Transaction history', 'swap'], ['help', 'Help center', 'help']]),
      action('Sign out', signOut, 'secondary')];
  })],
});
