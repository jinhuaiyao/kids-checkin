'use strict';
/* 星星打卡 前端：原生 JS，无依赖。所有点击通过 data-a 分发，表单通过 data-f 分发。 */

const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const DAYS = '一二三四五六日'.split('');
const LEVELS = ['星星学徒','打卡小能手','自律小达人','坚持之星','超级小学霸','传奇星星王'];
const LV = [0,300,1000,2000,3500,5500];
const AVATARS = ['🐯','🐼','🐰','🦊','🐱','🐶','🐨','🦁','🐸','🐵','🐧','🦄'];
const COLORS = ['#FFE3CC','#E3EDFF','#F3E3FF','#DDF5E8','#E0F7FA','#FFF1D6'];
const REJECT_QUICK = ['还没做完哦','再认真一点','字迹太潦草了','时间不够'];

const store = {
  get(k, d) { try { const v = localStorage.getItem('sc_' + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('sc_' + k, JSON.stringify(v)); } catch (e) {} },
};

const S = {
  state: null, me: null, kidId: store.get('kid', null),
  tab: 'today', ptab: 'review',
  kview: store.get('kview', 'grid'), pview: store.get('pview', 'list'),
  gOff: 0, rv: {mode: 'week', off: 0}, pendingN: 0, seq: 0,
  home: null, grid: null, recap: null, tasks: [], rewards: [], kids: [],
};

// ---------------------------------------------------------------- 网络
async function api(path, body, method) {
  method = method || (body === undefined ? 'GET' : 'POST');
  const opt = {method, credentials: 'same-origin', headers: {}};
  if (method !== 'GET') { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body || {}); }
  let r;
  try { r = await fetch('/api' + path, opt); } catch (e) { throw new Error('连不上服务器，请检查网络'); }
  let d = {};
  try { d = await r.json(); } catch (e) {}
  if (r.status === 401 && !path.startsWith('/login')) { closeSheet(); setTimeout(boot, 0); throw new Error(d.error || '请重新登录'); }
  if (!r.ok) throw new Error(d.error || '出错了');
  return d;
}
const put = (p, b) => api(p, b, 'PUT');
const del = p => api(p, {}, 'DELETE');

async function run(fn) { try { await fn(); } catch (e) { toast(e.message); } }

// ---------------------------------------------------------------- 事件分发
const A = {};   // 点击动作
const F = {};   // 表单提交
document.addEventListener('click', e => {
  if (e.target.id === 'mask') return closeSheet();
  const el = e.target.closest('[data-a]');
  if (!el || el.disabled) return;
  const fn = A[el.dataset.a];
  if (fn) { e.preventDefault(); run(() => fn(el.dataset, el)); }
});
document.addEventListener('submit', e => {
  const f = F[e.target.dataset.f];
  if (!f) return;
  e.preventDefault();
  const btn = e.target.querySelector('[type=submit]');
  if (btn) btn.disabled = true;
  run(() => f(e.target)).finally(() => { if (btn) btn.disabled = false; });
});

// ---------------------------------------------------------------- 启动 / 渲染
async function boot() {
  const st = await api('/state');
  S.state = st; S.me = st.me; S.kids = st.kids;
  if (st.setup_needed) return renderSetup();
  if (!st.me) return renderLogin();
  if (st.me.role === 'kid') S.kidId = st.me.kid_id;
  else if (!st.kids.some(k => k.id === S.kidId)) S.kidId = st.kids[0] && st.kids[0].id;
  render();
}

const isKid = () => S.me && S.me.role === 'kid';
const curKid = () => S.kids.find(k => k.id === S.kidId) || {name: '', avatar: '🐯'};

async function render() {
  const seq = ++S.seq;
  renderTop();
  let html;
  try { html = await (isKid() ? KV[S.tab] : PV[S.ptab])(); }
  catch (e) { html = `<div class="wrap"><div class="card empty"><div>😵</div>${esc(e.message)}</div></div>`; }
  if (seq !== S.seq) return;
  $('#view').innerHTML = html;
  if (!isKid()) { try { S.pendingN = (await api('/pending')).count; } catch (e) {} }
  if (seq !== S.seq) return;
  renderTabs();
  const tc = document.querySelector('.gwrap th.tdc');
  if (tc) tc.closest('.gwrap').scrollLeft = tc.offsetLeft - 170;
}

function renderTop() {
  const k = curKid();
  $('#topbar').innerHTML = `<div class="logo">⭐ 星星打卡</div>` + (isKid()
    ? `<button class="who" data-a="logout">${esc(k.avatar)} ${esc(k.name)} · 切换</button>`
    : `<button class="who" data-a="logout">👨‍👩‍👧 退出家长</button>`);
  $('#kidbar').innerHTML = !isKid() && S.kids.length > 1
    ? S.kids.map(x => `<button class="${x.id === S.kidId ? 'on' : ''}" data-a="pickKid" data-id="${x.id}">${esc(x.avatar)} ${esc(x.name)}</button>`).join('')
    : '';
}

function renderTabs() {
  const tabs = isKid()
    ? [['today','📅','今日打卡'],['shop','🎁','奖励商店'],['recap','📊','成长回顾'],['me','🏅','我的成就']]
    : [['review','✅','审核'],['recap','📊','回顾'],['tasks','📝','任务'],['rewards','🎁','奖励'],['settings','⚙️','设置']];
  const cur = isKid() ? S.tab : S.ptab;
  const tb = $('#tabbar');
  tb.hidden = false;
  tb.innerHTML = tabs.map(([k, i, l]) => `<button class="${cur === k ? 'on' : ''}" data-a="tab" data-k="${k}"><span>${i}</span>${l}${
    k === 'review' && S.pendingN ? `<em class="num">${S.pendingN}</em>` : ''}</button>`).join('');
}

A.tab = d => { isKid() ? S.tab = d.k : S.ptab = d.k; scrollTo(0, 0); return render(); };
A.pickKid = d => { S.kidId = +d.id; store.set('kid', S.kidId); S.gOff = 0; S.rv.off = 0; return render(); };
A.setView = d => {
  if (isKid()) { S.kview = d.v; store.set('kview', d.v); } else { S.pview = d.v; store.set('pview', d.v); }
  return render();
};
A.gMove = d => { S.gOff = Math.max(-60, Math.min(1, S.gOff + +d.d)); return render(); };
A.logout = async () => { await api('/logout', {}); S.me = null; S.tab = 'today'; S.ptab = 'review'; await boot(); };

// ---------------------------------------------------------------- 初始化 & 登录
function plainScreen(html) {
  $('#topbar').innerHTML = '<div class="logo">⭐ 星星打卡</div>';
  $('#kidbar').innerHTML = '';
  $('#tabbar').hidden = true;
  $('#view').innerHTML = html;
}
const avatarPicker = sel => `<div class="avs">${AVATARS.map(a =>
  `<button type="button" class="av ${a === sel ? 'on' : ''}" data-a="pickAv" data-v="${a}">${a}</button>`).join('')}</div>
  <input type="hidden" name="avatar" value="${sel}">`;
A.pickAv = (d, el) => {
  const f = el.closest('form');
  f.avatar.value = d.v;
  f.querySelectorAll('.av').forEach(b => b.classList.toggle('on', b === el));
};

function renderSetup() {
  plainScreen(`<div class="login"><div class="big-logo">⭐</div><h1>欢迎使用星星打卡</h1>
    <p>先做两件事：设置家长密码、添加孩子。<br>以后孩子打卡后，要家长确认才算数。</p>
    <form class="card" data-f="setup" style="margin-top:20px;text-align:left">
      <label class="field">家长密码（至少 6 位，用来审核和管理）<input name="pw" type="password" autocomplete="new-password" required minlength="6"></label>
      <label class="field">再输入一次<input name="pw2" type="password" autocomplete="new-password" required></label>
      <label class="field">孩子的名字<input name="kid" maxlength="12" required placeholder="例如：乐乐"></label>
      <div class="field">选一个头像${avatarPicker('🐯')}</div>
      <label class="check"><input type="checkbox" name="def" checked> 使用纸质表里的 19 个项目作为初始任务</label>
      <button class="btn btn-go btn-full" type="submit">开始使用</button>
    </form></div>`);
}
F.setup = async f => {
  if (f.pw.value !== f.pw2.value) throw new Error('两次密码不一样');
  await api('/setup', {password: f.pw.value, kid_name: f.kid.value, avatar: f.avatar.value, default_tasks: f.def.checked});
  toast('设置完成 🎉'); await boot();
};

function renderLogin() {
  const st = S.state;
  plainScreen(`<div class="login"><div class="big-logo">⭐</div><h1>星星打卡</h1>` + (st.trusted
    ? `<p>你是谁呀？</p><div class="kids">${st.kids.map(k =>
        `<button class="kidcard" data-a="kidLogin" data-id="${k.id}"><span>${esc(k.avatar)}</span>${esc(k.name)}${k.has_pin ? '<small>🔒 需要密码</small>' : ''}</button>`).join('')}</div>`
    : `<p style="margin:20px 0">这台设备还没有被授权。<br>请家长先登录一次，之后孩子就能在这台设备上直接打卡。</p>`) +
    `<button class="btn btn-ghost btn-full" data-a="parentLogin">👨‍👩‍👧 家长登录</button></div>`);
}
A.parentLogin = () => sheet(`<h3>🔒 家长登录</h3><p>登录后可以审核打卡、管理任务和奖励</p>
  <form data-f="parentLogin"><input name="pw" type="password" autocomplete="current-password" placeholder="家长密码" required>
  <label class="check" style="margin-top:12px"><input type="checkbox" name="remember"> 这是我自己的手机，30 天内保持登录</label>
  <button class="btn btn-go btn-full" type="submit">登录</button></form>
  <p class="hint" style="margin-top:12px">不勾选的话，${'2'} 小时不操作会自动退出，防止孩子在共用设备上自己审核。</p>`, 'input');
F.parentLogin = async f => {
  await api('/login/parent', {password: f.pw.value, remember: f.remember.checked});
  closeSheet(); S.ptab = 'review'; await boot();
};
A.kidLogin = async d => {
  const k = S.state.kids.find(x => x.id === +d.id);
  if (k.has_pin) {
    return sheet(`<h3>${esc(k.avatar)} ${esc(k.name)}</h3><p>输入你的密码</p>
      <form data-f="kidLogin" data-id="${k.id}"><input name="pin" class="pin" inputmode="numeric" maxlength="6" autocomplete="off" required>
      <button class="btn btn-go btn-full" style="margin-top:14px" type="submit">进入</button></form>`, 'input');
  }
  await api('/login/kid', {kid_id: k.id}); S.tab = 'today'; await boot();
};
F.kidLogin = async f => {
  await api('/login/kid', {kid_id: +f.dataset.id, pin: f.pin.value});
  closeSheet(); S.tab = 'today'; await boot();
};

// ---------------------------------------------------------------- 公共片段
function levelInfo(t) {
  let i = LV.length - 1;
  while (t < LV[i]) i--;
  const nx = LV[i + 1];
  return {i, name: LEVELS[i], need: nx ? nx - t : 0, pct: nx ? (t - LV[i]) / (nx - LV[i]) * 100 : 100};
}

function hero(h) {
  const k = h.kid, L = levelInfo(h.earned);
  return `<div class="wrap"><div class="hero">
    <div class="hero-row"><div class="avatar">${esc(k.avatar)}</div>
      <div><h2>${esc(k.name)}，今天也要加油！</h2><div class="sub">Lv.${L.i + 1} ${L.name} · 累计 ⭐${h.earned}</div></div></div>
    <div class="stats">
      <div class="stat"><b>⭐ ${h.balance}</b><span>可用星星</span></div>
      <div class="stat"><b>🔥 ${h.streak}</b><span>连续打卡天</span></div>
      <div class="stat"><b>🏆 ${h.badges.filter(b => b.got).length}</b><span>获得勋章</span></div>
    </div>
    <div class="lv">${L.need ? `距离下一级还差 ${L.need} 颗星` : '已经是最高等级啦！'}<div class="bar"><i style="width:${L.pct}%"></i></div></div>
  </div>`;
}

function parentHero(h) {
  const must = h.tasks.filter(t => t.must), ok = must.filter(t => t.status === 'approved').length;
  return `<div class="wrap"><div class="hero parent">
    <div class="hero-row"><div class="avatar">${esc(h.kid.avatar)}</div>
      <div><h2>${esc(h.kid.name)} 的今日情况</h2><div class="sub">必做已确认 ${ok}/${must.length} 项 · 待处理 ${S.pendingN} 条</div></div></div>
    <div class="stats">
      <div class="stat"><b>⭐ ${h.balance}</b><span>可用星星</span></div>
      <div class="stat"><b>🔥 ${h.streak}</b><span>连续天数</span></div>
      <div class="stat"><b>${h.earned}</b><span>累计获得</span></div>
    </div></div>`;
}

function viewToggle() {
  const v = isKid() ? S.kview : S.pview;
  return `<div class="seg" style="margin-top:14px"><button class="${v === 'list' ? 'on' : ''}" data-a="setView" data-v="list">${isKid() ? '📋 今日清单' : '✅ 审核列表'}</button><button class="${v === 'grid' ? 'on' : ''}" data-a="setView" data-v="grid">📅 两周打卡表</button></div>`;
}

const colorOf = id => COLORS[id % COLORS.length];
const timeOf = s => (s || '').slice(11, 16);
function daysLabel(m) {
  if (m === 127) return '每天';
  if (m === 31) return '周一到周五';
  if (m === 96) return '周末';
  return '每周' + DAYS.filter((_, i) => m >> i & 1).join('、');
}

// ---------------------------------------------------------------- 孩子端
const KV = {};

KV.today = async () => {
  const h = S.home = await api(`/kids/${S.kidId}/home`);
  let out = hero(h) + viewToggle();
  out += S.kview === 'grid' ? await gridHtml(false) : todayList(h);
  return out + '</div>';
};

function todayList(h) {
  const must = h.tasks.filter(t => t.must), opts = h.tasks.filter(t => !t.must);
  if (!h.tasks.length) return `<div class="card empty" style="margin-top:14px"><div>🎈</div>今天没有安排任务，休息一下吧</div>`;
  const total = must.length, ok = must.filter(t => t.status === 'approved').length,
    pend = must.filter(t => t.status === 'pending').length, opt = opts.filter(t => t.status === 'approved').length;
  const C = 2 * Math.PI * 30, okLen = total ? C * ok / total : 0, pLen = total ? C * pend / total : 0;
  const d = new Date(h.today + 'T00:00');
  let out = `<div class="card progress-card">
    <div class="ring"><svg width="74" height="74"><circle cx="37" cy="37" r="30" stroke="#F4EEE4" stroke-width="9" fill="none"/>
      <circle cx="37" cy="37" r="30" stroke="var(--wait)" stroke-width="9" fill="none" stroke-linecap="round" stroke-dasharray="${okLen + pLen} ${C}"/>
      <circle cx="37" cy="37" r="30" stroke="var(--ok)" stroke-width="9" fill="none" stroke-linecap="round" stroke-dasharray="${okLen} ${C}"/></svg>
      <b>${ok}/${total}</b></div>
    <div class="legend"><b style="font-size:15px">${d.getMonth() + 1}月${d.getDate()}日 星期${DAYS[(d.getDay() + 6) % 7]}</b><br>
      <span class="dot" style="background:var(--ok)"></span>必做已确认 ${ok}/${total} 项<br>
      <span class="dot" style="background:var(--wait)"></span>等待家长确认 ${pend} 项<br>
      <span class="dot" style="background:var(--blue)"></span>选做已完成 ${opt} 项</div></div>`;
  if (must.length) out += `<div class="sec-title"><h3>必做任务</h3><small>全部通过额外奖励 ⭐×${h.settings.full_bonus}</small></div>` + must.map(taskCard).join('');
  if (opts.length) out += `<div class="sec-title"><h3>选做任务</h3><small>做了也能拿星星</small></div>` + opts.map(taskCard).join('');
  return out;
}

function taskCard(t) {
  const right = {
    todo: `<button class="btn btn-go" data-a="checkin" data-id="${t.id}">去打卡</button>`,
    pending: `<span class="tag pending">⏳ 等家长确认</span>`,
    approved: `<span class="tag approved">✓ 已获得</span>`,
    rejected: `<button class="btn btn-go" data-a="checkin" data-id="${t.id}">重新打卡</button>`,
  }[t.status];
  return `<div class="card task ${t.status}">
    <div class="ticon" style="background:${colorOf(t.id)}">${esc(t.icon)}</div>
    <div class="tinfo"><b>${esc(t.name)}</b><div class="meta">⭐ × ${t.stars}${t.time ? ` · ${t.time} 打卡` : ''}</div>
      ${t.status === 'rejected' ? `<div class="reason">💬 家长说：${esc(t.reason)}</div>` : ''}</div>${right}</div>`;
}

function openCheckin(t) {
  sheet(`<h3>${esc(t.icon)} ${esc(t.name)}</h3><p>完成后提交，家长确认就能拿到 ⭐×${t.stars}</p>
    <form data-f="checkin" data-id="${t.id}"><textarea name="note" rows="3" maxlength="200" placeholder="说说你做了什么（可以不写）"></textarea>
    <button class="btn btn-go btn-full" style="margin-top:14px" type="submit">我完成啦！提交给家长</button></form>`);
}
A.checkin = d => openCheckin(S.home.tasks.find(t => t.id === +d.id));
F.checkin = async f => {
  await api('/checkins', {task_id: +f.dataset.id, note: f.note.value});
  closeSheet(); toast('已提交，等家长确认 ⏳'); await render();
};

KV.shop = async () => {
  const [h, rw, rd] = await Promise.all([api(`/kids/${S.kidId}/home`), api('/rewards'), api(`/kids/${S.kidId}/redemptions`)]);
  S.home = h; S.rewards = rw.rewards;
  let out = hero(h) + `<div class="sec-title"><h3>奖励商店</h3><small>兑换后需家长确认</small></div>`;
  out += rw.rewards.length ? `<div class="grid2">` + rw.rewards.map(r => {
    const can = h.balance >= r.cost;
    return `<div class="card reward"><div class="ri">${esc(r.icon)}</div><b>${esc(r.name)}</b><div class="cost">⭐ ${r.cost}</div>
      <button class="btn btn-go" ${can ? '' : 'disabled'} data-a="redeem" data-id="${r.id}">${can ? '兑换' : `还差 ${r.cost - h.balance} 星`}</button></div>`;
  }).join('') + `</div>` : `<div class="card empty"><div>🧺</div>家长还没有添加奖励</div>`;
  out += `<div class="sec-title"><h3>兑换记录</h3></div><div class="card">`;
  out += rd.redemptions.length ? rd.redemptions.map(x => {
    const tag = {pending: '<span class="tag pending">⏳ 等家长确认</span>', approved: '<span class="tag approved">✓ 已兑现</span>',
      rejected: '<span class="tag rejected">已退回星星</span>'}[x.status];
    return `<div class="list-row"><span style="font-size:24px">${esc(x.icon)}</span><div class="tinfo"><b>${esc(x.name)}</b><div class="meta">${x.created_at.slice(5, 16)} · -${x.cost}⭐</div></div>${tag}</div>`;
  }).join('') : `<div class="empty">还没有兑换过</div>`;
  return out + `</div></div>`;
};
A.redeem = d => {
  const r = S.rewards.find(x => x.id === +d.id);
  sheet(`<h3>${esc(r.icon)} 兑换「${esc(r.name)}」</h3><p>将花费 ⭐${r.cost}，家长同意后就能兑现。如果家长不同意，星星会退回。</p>
    <button class="btn btn-go btn-full" data-a="doRedeem" data-id="${r.id}">确定兑换</button>`);
};
A.doRedeem = async d => { await api('/redeem', {reward_id: +d.id}); closeSheet(); toast('已申请，等家长同意 🎁'); await render(); };

KV.recap = () => recapHtml(false);

KV.me = async () => {
  const h = S.home = await api(`/kids/${S.kidId}/home`), st = h.settings;
  let out = hero(h) + `<div class="sec-title"><h3>本周打卡</h3><small>绿色 = 必做全部完成</small></div><div class="card"><div class="week">`;
  out += h.week.map((s, i) => {
    const c = s.future || s.none ? '' : s.full ? 'full' : (s.ok + s.extra) > 0 ? 'part' : '';
    return `<div class="day">周${DAYS[i]}<i class="${c} ${s.today ? 'today' : ''}">${c === 'full' ? '✓' : c === 'part' ? '½' : ''}</i></div>`;
  }).join('');
  out += `</div></div><div class="sec-title"><h3>我的勋章</h3><small>${h.badges.filter(b => b.got).length}/${h.badges.length}</small></div>
    <div class="grid2" style="grid-template-columns:repeat(3,1fr)">${h.badges.map(b =>
      `<div class="card badge ${b.got ? '' : 'locked'}"><div class="bi">${b.i}</div><b>${b.n}</b><small>${b.d}</small></div>`).join('')}</div>
    <div class="sec-title"><h3>星星规则</h3></div><div class="card rule">
    ⭐ 每完成一项任务，家长确认后获得对应星星<br>
    ${st.full_bonus ? `💯 当天必做任务全部通过，额外奖励 ${st.full_bonus} 颗星<br>` : ''}
    🌈 选做任务做了也能拿星星<br>
    ${st.streak_bonus && st.streak_days ? `🔥 每连续打卡 ${st.streak_days} 天，额外奖励 ${st.streak_bonus} 颗星<br>` : ''}
    🎁 星星可以在奖励商店兑换奖励<br>📈 累计星星越多，等级越高</div></div>`;
  return out;
};

// ---------------------------------------------------------------- 两周打卡表
async function gridHtml(isParent) {
  const g = S.grid = await api(`/kids/${S.kidId}/grid?off=${S.gOff}`);
  const md = d => `${d.m}/${d.d}`, col = d => `${d.today ? 'tdc' : ''} ${d.wd >= 5 ? 'we' : ''}`;
  const D = g.days;
  let h = `<div class="pnav"><button data-a="gMove" data-d="-1" ${S.gOff <= -60 ? 'disabled' : ''}>‹</button>
    <div><b>${md(D[0])} – ${md(D[13])}</b><small>${S.gOff === 0 ? '上周 + 本周' : S.gOff > 0 ? '接下来两周 · 可打印空白表' : '历史记录'}</small></div>
    <button data-a="gMove" data-d="1" ${S.gOff >= 1 ? 'disabled' : ''}>›</button></div>`;
  if (!g.tasks.length) return h + `<div class="card empty"><div>📝</div>这两周没有任务${isParent ? '，去「任务」里添加吧' : ''}</div>`;
  h += `<div class="gwrap"><table class="grid"><thead><tr><th class="tn">项目</th>${D.map(d =>
    `<th class="${col(d)}">${d.today ? '今天' : DAYS[d.wd]}<small>${md(d)}</small></th>`).join('')}</tr></thead><tbody>`;
  g.tasks.forEach((t, ti) => {
    h += `<tr><td class="tn">${esc(t.icon)} ${esc(t.name)}${t.must ? '<i class="must">必</i>' : ''}</td>`;
    t.cells.forEach((c, i) => {
      const map = {approved: ['ok', '✓'], pending: ['pend', '✓'], rejected: ['rej', '✗']};
      let [cls, mark] = map[c.st] || ['', ''];
      if (c.st === 'todo' && D[i].today) cls = 'can';
      const off = c.st === 'off' || c.st === 'na';
      h += `<td class="${col(D[i])} ${off ? 'offc' : ''}" data-a="cell" data-t="${ti}" data-d="${i}"><span class="ck ${cls}">${mark}</span></td>`;
    });
    h += '</tr>';
  });
  h += `<tr class="sumrow"><td class="tn">⭐ 当天星星</td>${D.map(d => `<td class="${col(d)}">${d.stars || ''}</td>`).join('')}</tr></tbody></table></div>
    <div class="legend2"><span><b class="ck ok sm">✓</b>家长已确认</span><span><b class="ck pend sm">✓</b>等家长确认</span><span><b class="ck rej sm">✗</b>被退回</span><span><b class="ck can sm"></b>今天可打卡</span><span>斜纹 = 这天不用做</span></div>`;
  if (isParent) h += `<div class="grid2" style="margin-top:14px"><button class="btn btn-ghost btn-full" data-a="print" data-blank="1">🖨️ 打印空白表</button><button class="btn btn-go btn-full" data-a="print" data-blank="0">🖨️ 打印带记录</button></div>
    <p class="demo-note">点黄色 ✓ 审核 · 点空格 = 孩子在纸上打了勾，直接替他确认（可补记以前的日子）· 点绿色 ✓ 可撤销</p>`;
  else h += `<p class="demo-note">点今天这一列的格子就能打卡，家长确认后变成绿色 ✓</p>`;
  return h;
}

A.cell = async d => {
  const t = S.grid.tasks[+d.t], day = S.grid.days[+d.d], c = t.cells[+d.d];
  if (c.st === 'na') return toast('这一天这项任务还没开始');
  if (day.future) return toast('还没到这一天哦');
  if (isKid()) {
    if (!day.today) return toast('只能给今天打卡哦');
    if (c.st === 'todo' || c.st === 'rejected') return openCheckin(t);
    if (c.st === 'off') return toast('今天不用做这一项');
    return toast(c.st === 'pending' ? '已提交，等家长确认 ⏳' : '这项已经完成啦 ✓');
  }
  if (c.st === 'pending') return openDecide(c.cid, t);
  if (c.st === 'approved') return openRevoke(c.cid, t);
  const r = await api(`/kids/${S.kidId}/mark`, {task_id: t.id, date: day.date});
  bonusToast(r); await render();
};

A.print = d => {
  const g = S.grid, D = g.days, f = x => `${String(x.m).padStart(2, '0')}/${String(x.d).padStart(2, '0')}/${x.y}`, blank = d.blank === '1';
  let h = `<h2>${esc(g.kid.name)}的打卡表　${f(D[0])} - ${f(D[13])}</h2><table><tr><th class="no"></th><th class="pn">项目</th>${D.map(x =>
    `<th>${DAYS[x.wd]}<small>${x.m}/${x.d}</small></th>`).join('')}</tr>`;
  g.tasks.forEach((t, i) => {
    h += `<tr><td class="no">${i + 1}</td><td class="pn">${esc(t.name)}${t.must ? ' ★' : ''}</td>${t.cells.map(c =>
      `<td class="${c.st === 'off' || c.st === 'na' ? 'x' : ''}">${!blank && c.st === 'approved' ? '✓' : ''}</td>`).join('')}</tr>`;
  });
  $('#printSheet').innerHTML = h + `</table><p class="pfoot">★ 为必做项目　　灰色格子 = 这天不用做　　完成后打 ✓　　家长签字：______________</p>`;
  window.print();
};

// ---------------------------------------------------------------- 审核相关弹窗
function bonusToast(r) {
  burst(); toast(`已通过，发放 ⭐×${r.stars}`);
  (r.bonuses || []).forEach((b, i) => setTimeout(() => {
    burst(); toast(b.kind === 'full' ? `💯 必做全部完成！额外 ⭐×${b.stars}` : `🔥 连续打卡 ${b.days} 天！额外 ⭐×${b.stars}`);
  }, 1500 * (i + 1)));
}
function openDecide(cid, t, extra = '') {
  sheet(`<h3>${esc(t.icon)} ${esc(t.name)}</h3><p>${extra}通过可得 ⭐×${t.stars}</p>
    <div class="grid2"><button class="btn btn-no btn-full" data-a="reject" data-id="${cid}">退回</button><button class="btn btn-ok btn-full" data-a="approve" data-id="${cid}">✓ 通过</button></div>`);
}
function openRevoke(cid, t) {
  sheet(`<h3>撤销「${esc(t.name)}」？</h3><p>会扣回这项的 ⭐${t.stars}；如果因此不再全勤，全勤奖也会扣回。孩子可以重新打卡。</p>
    <form data-f="reject" data-id="${cid}"><textarea name="reason" rows="2" maxlength="100" placeholder="告诉孩子原因"></textarea>
    <button class="btn btn-full" style="background:var(--no);color:#fff;margin-top:12px" type="submit">确认撤销</button></form>`);
}
A.approve = async d => { const r = await api(`/checkins/${d.id}/approve`, {}); closeSheet(); bonusToast(r); await render(); };
A.reject = d => sheet(`<h3>退回这次打卡</h3><p>告诉孩子原因，孩子可以重新打卡</p>
  <form data-f="reject" data-id="${d.id}"><textarea name="reason" rows="3" maxlength="100" placeholder="例如：字写得有点潦草，再认真检查一遍吧"></textarea>
  <div class="quick">${REJECT_QUICK.map(s => `<button type="button" data-a="quickReason" data-v="${s}">${s}</button>`).join('')}</div>
  <button class="btn btn-full" style="background:var(--no);color:#fff;margin-top:14px" type="submit">确认退回</button></form>`);
A.quickReason = (d, el) => { el.closest('form').reason.value = d.v; };
F.reject = async f => { await api(`/checkins/${f.dataset.id}/reject`, {reason: f.reason.value}); closeSheet(); toast('已退回'); await render(); };
A.approveAll = async () => {
  const p = await api('/pending'); let sum = 0;
  for (const c of p.checkins) sum += (await api(`/checkins/${c.id}/approve`, {})).stars;
  burst(); toast(`全部通过，发放 ⭐×${sum}`); await render();
};
A.redOk = async d => { await api(`/redemptions/${d.id}/approve`, {}); toast('已同意兑现 🎉'); await render(); };
A.redNo = async d => { await api(`/redemptions/${d.id}/reject`, {}); toast('已拒绝，星星已退回'); await render(); };

// ---------------------------------------------------------------- 家长端
const PV = {};

PV.review = async () => {
  const [h, p] = await Promise.all([api(`/kids/${S.kidId}/home`), api(`/pending?kid=${S.kidId}`)]);
  S.home = h; S.pendingN = p.count;
  let out = parentHero(h) + viewToggle();
  if (S.pview === 'grid') return out + await gridHtml(true) + '</div>';
  const multi = S.kids.length > 1;
  out += `<div class="sec-title"><h3>打卡审核</h3>${p.checkins.length > 1 ? `<button class="btn btn-ok" data-a="approveAll">全部通过</button>` : '<small>确认后才会发放星星</small>'}</div>`;
  if (!p.checkins.length) out += `<div class="card empty"><div>🎉</div>没有待审核的打卡</div>`;
  out += p.checkins.map(c => `<div class="card review"><div class="top"><div class="ticon" style="background:${colorOf(c.id)}">${esc(c.icon)}</div>
    <div class="tinfo"><b>${esc(c.name)}${multi ? `<span class="kidtag">${esc(c.avatar)} ${esc(c.kid_name)}</span>` : ''}</b>
    <div class="meta">${c.date === h.today ? '今天' : c.date.slice(5)} ${timeOf(c.submitted_at)} 提交 · 通过可得 ⭐×${c.stars}</div>
    ${c.note ? `<div class="note">“${esc(c.note)}”</div>` : ''}</div></div>
    <div class="acts"><button class="btn btn-no" data-a="reject" data-id="${c.id}">退回</button><button class="btn btn-ok" data-a="approve" data-id="${c.id}">✓ 通过</button></div></div>`).join('');
  out += `<div class="sec-title"><h3>兑换申请</h3><small>不同意会退回星星</small></div>`;
  if (!p.redemptions.length) out += `<div class="card empty"><div>🧺</div>没有待处理的兑换</div>`;
  out += p.redemptions.map(x => `<div class="card review"><div class="top"><div class="ticon">${esc(x.icon)}</div>
    <div class="tinfo"><b>${esc(x.name)}${multi ? `<span class="kidtag">${esc(x.avatar)} ${esc(x.kid_name)}</span>` : ''}</b><div class="meta">${x.created_at.slice(5, 16)} 申请 · 花费 ⭐${x.cost}</div></div></div>
    <div class="acts"><button class="btn btn-no" data-a="redNo" data-id="${x.id}">暂不同意</button><button class="btn btn-ok" data-a="redOk" data-id="${x.id}">✓ 同意兑现</button></div></div>`).join('');
  out += `<div class="sec-title"><h3>${esc(h.kid.name)} 今日已处理</h3></div><div class="card">`;
  out += p.done.length ? p.done.map(c => `<div class="list-row"><span style="font-size:22px">${esc(c.icon)}</span><div class="tinfo"><b>${esc(c.name)}</b>
    <div class="meta">${c.status === 'approved' ? `已通过 +${c.stars}⭐${c.by_parent ? ' · 家长代记' : ''}` : '已退回：' + esc(c.reason)}</div></div>
    <span class="tag ${c.status}">${c.status === 'approved' ? '通过' : '退回'}</span></div>`).join('') : `<div class="empty">暂无</div>`;
  return out + `</div></div>`;
};

PV.recap = () => recapHtml(true);

// ----- 任务设置
PV.tasks = async () => {
  const r = await api(`/kids/${S.kidId}/tasks`), k = curKid();
  S.tasks = r.tasks;
  const nm = r.tasks.filter(t => t.must).length;
  let out = `<div class="wrap"><div class="sec-title"><h3>${esc(k.avatar)} ${esc(k.name)} 的任务</h3><small>${nm} 项必做 · ${r.tasks.length - nm} 项选做</small></div>
    <div class="card"><p class="hint" style="margin-bottom:4px">必做决定完成率和全勤奖，选做做了也有星星。可以设置每项在星期几出现。</p>`;
  out += r.tasks.map((t, i) => `<div class="list-row"><div class="ticon" style="background:${colorOf(t.id)};width:38px;height:38px;font-size:20px">${esc(t.icon)}</div>
    <div class="tinfo"><b>${esc(t.name)}${t.must ? '<i class="must">必做</i>' : ''}</b><div class="meta">⭐×${t.stars} · ${daysLabel(t.days)}</div></div>
    <button class="iconbtn" data-a="taskMove" data-id="${t.id}" data-dir="-1" ${i ? '' : 'disabled'}>↑</button>
    <button class="iconbtn" data-a="taskMove" data-id="${t.id}" data-dir="1" ${i < r.tasks.length - 1 ? '' : 'disabled'}>↓</button>
    <button class="iconbtn" data-a="taskEdit" data-id="${t.id}">✎</button></div>`).join('') || `<div class="empty">还没有任务</div>`;
  out += `<button class="btn btn-go btn-full" style="margin-top:12px" data-a="taskEdit">+ 添加任务</button></div>
    <div class="sec-title"><h3>奖励规则</h3></div><div class="card rule">
    必做全部通过额外奖励：<b>⭐ ${S.state.settings.full_bonus}</b><br>每连续 ${S.state.settings.streak_days} 天额外奖励：<b>⭐ ${S.state.settings.streak_bonus}</b><br>
    <span class="hint">在「设置」里可以修改</span></div></div>`;
  return out;
};
A.taskMove = async d => { await api(`/tasks/${d.id}/move`, {dir: +d.dir}); await render(); };
A.taskEdit = d => {
  const t = d.id ? S.tasks.find(x => x.id === +d.id) : {icon: '🎯', name: '', stars: 2, must: 0, days: 127, start_date: S.state.today};
  sheet(`<h3>${d.id ? '编辑任务' : '添加任务'}</h3><p>${d.id ? '修改后立即生效' : '从开始日期起出现在打卡表里'}</p>
    <form data-f="task" data-id="${d.id || ''}">
      <div class="row2"><label class="field sm">图标<input name="icon" value="${esc(t.icon)}" maxlength="8"></label>
        <label class="field">名称<input name="name" value="${esc(t.name)}" maxlength="30" required placeholder="例如：背单词"></label></div>
      <div class="row2"><label class="field">星星数<input name="stars" type="number" min="0" max="50" value="${t.stars}" required></label>
        <label class="field">开始日期<input name="start" type="date" value="${t.start_date}" max="${S.state.today > t.start_date ? S.state.today : t.start_date}"></label></div>
      <div class="field">类型<div class="chips">
        <button type="button" class="dchip ${t.must ? 'on' : ''}" data-a="mustChip" data-v="1">必做</button>
        <button type="button" class="dchip ${t.must ? '' : 'on'}" data-a="mustChip" data-v="0">选做</button></div>
        <input type="hidden" name="must" value="${t.must ? 1 : 0}"></div>
      <div class="field">哪几天要做<div class="chips">${DAYS.map((x, i) =>
        `<button type="button" class="dchip day ${t.days >> i & 1 ? 'on' : ''}" data-a="dayChip">${x}</button>`).join('')}</div>
        <div class="quick"><button type="button" data-a="dayPreset" data-m="127">每天</button><button type="button" data-a="dayPreset" data-m="31">周一到周五</button><button type="button" data-a="dayPreset" data-m="96">周末</button></div></div>
      <button class="btn btn-go btn-full" type="submit">保存</button>
      ${d.id ? `<button type="button" class="btn btn-no btn-full" data-a="taskDel" data-id="${d.id}">删除这个任务</button>` : ''}
    </form>`);
};
A.mustChip = (d, el) => {
  const f = el.closest('form'); f.must.value = d.v;
  el.parentNode.querySelectorAll('.dchip').forEach(b => b.classList.toggle('on', b === el));
};
A.dayChip = (d, el) => el.classList.toggle('on');
A.dayPreset = (d, el) => el.closest('.field').querySelectorAll('.dchip.day').forEach((b, i) => b.classList.toggle('on', !!(+d.m >> i & 1)));
F.task = async f => {
  let days = 0;
  f.querySelectorAll('.dchip.day').forEach((b, i) => { if (b.classList.contains('on')) days |= 1 << i; });
  if (!days) throw new Error('至少选一天');
  const body = {icon: f.icon.value, name: f.name.value, stars: +f.stars.value, must: f.must.value === '1', days, start_date: f.start.value};
  if (f.dataset.id) await put(`/tasks/${f.dataset.id}`, body); else await api(`/kids/${S.kidId}/tasks`, body);
  closeSheet(); toast('已保存'); await render();
};
A.taskDel = async d => {
  if (!confirm('确定删除这个任务吗？已有的打卡记录会保留在回顾里。')) return;
  await del(`/tasks/${d.id}`); closeSheet(); toast('已删除'); await render();
};

// ----- 奖励 & 星星
PV.rewards = async () => {
  const [rw, lg, h] = await Promise.all([api('/rewards'), api(`/kids/${S.kidId}/ledger`), api(`/kids/${S.kidId}/home`)]);
  S.rewards = rw.rewards;
  const kinds = {task: '完成任务', revoke: '撤销', full: '全勤奖', streak: '连续奖', redeem: '兑换', refund: '兑换退回', adjust: '家长调整'};
  let out = `<div class="wrap"><div class="sec-title"><h3>奖励商店</h3><small>所有孩子共用</small></div><div class="card">`;
  out += rw.rewards.map(r => `<div class="list-row"><span style="font-size:26px">${esc(r.icon)}</span><div class="tinfo"><b>${esc(r.name)}</b><div class="meta">需要 ⭐${r.cost}</div></div>
    <button class="iconbtn" data-a="rewardEdit" data-id="${r.id}">✎</button></div>`).join('') || `<div class="empty">还没有奖励</div>`;
  out += `<button class="btn btn-go btn-full" style="margin-top:12px" data-a="rewardEdit">+ 添加奖励</button></div>
    <div class="sec-title"><h3>${esc(h.kid.name)} 的星星</h3><small>可用 ⭐${h.balance}</small></div>
    <div class="card"><form data-f="adjust"><p class="hint">表现特别好可以奖励，需要时也可以扣除（负数）</p>
      <div class="row2"><label class="field sm">数量<input name="amount" type="number" placeholder="10 / -5" required></label>
      <label class="field">原因<input name="note" maxlength="50" placeholder="例如：主动帮忙做家务"></label></div>
      <button class="btn btn-go btn-full" type="submit">确定</button></form></div>
    <div class="sec-title"><h3>星星明细</h3><small>最近 50 条</small></div><div class="card">`;
  out += lg.ledger.map(x => `<div class="list-row"><div class="tinfo"><b>${kinds[x.kind] || x.kind}${x.note ? ' · ' + esc(x.note) : ''}</b>
    <div class="meta">${x.date}</div></div><span class="${x.amount > 0 ? 'amt-plus' : 'amt-minus'}">${x.amount > 0 ? '+' : ''}${x.amount}</span></div>`).join('') || `<div class="empty">还没有记录</div>`;
  return out + `</div></div>`;
};
A.rewardEdit = d => {
  const r = d.id ? S.rewards.find(x => x.id === +d.id) : {icon: '🎁', name: '', cost: 30};
  sheet(`<h3>${d.id ? '编辑奖励' : '添加奖励'}</h3><p>孩子用星星兑换，兑换时需要你同意</p>
    <form data-f="reward" data-id="${d.id || ''}">
      <div class="row2"><label class="field sm">图标<input name="icon" value="${esc(r.icon)}" maxlength="8"></label>
      <label class="field">名称<input name="name" value="${esc(r.name)}" maxlength="30" required placeholder="例如：去公园玩"></label></div>
      <label class="field">需要多少星星<input name="cost" type="number" min="1" value="${r.cost}" required></label>
      <button class="btn btn-go btn-full" type="submit">保存</button>
      ${d.id ? `<button type="button" class="btn btn-no btn-full" data-a="rewardDel" data-id="${d.id}">下架这个奖励</button>` : ''}</form>`);
};
F.reward = async f => {
  const body = {icon: f.icon.value, name: f.name.value, cost: +f.cost.value};
  if (f.dataset.id) await put(`/rewards/${f.dataset.id}`, body); else await api('/rewards', body);
  closeSheet(); toast('已保存'); await render();
};
A.rewardDel = async d => { await del(`/rewards/${d.id}`); closeSheet(); toast('已下架'); await render(); };
F.adjust = async f => {
  const r = await api(`/kids/${S.kidId}/adjust`, {amount: +f.amount.value, note: f.note.value});
  toast(r.amount > 0 ? `奖励 ⭐×${r.amount}` : `扣除 ⭐×${-r.amount}`); await render();
};

// ----- 设置
PV.settings = async () => {
  const r = await api('/settings'), st = r.settings;
  S.kids = r.kids; S.state.settings = st;
  return `<div class="wrap"><div class="sec-title"><h3>孩子</h3><small>${r.kids.length} 个</small></div><div class="card">
    ${r.kids.map(k => `<div class="list-row"><span style="font-size:30px">${esc(k.avatar)}</span><div class="tinfo"><b>${esc(k.name)}</b>
      <div class="meta">${k.has_pin ? '🔒 登录需要密码' : '点头像直接进入'}</div></div><button class="iconbtn" data-a="kidEdit" data-id="${k.id}">✎</button></div>`).join('')}
    <button class="btn btn-ghost btn-full" style="margin-top:12px" data-a="kidAdd">+ 添加孩子</button></div>
  <div class="sec-title"><h3>奖励规则</h3></div><form class="card" data-f="rules">
    <label class="field">必做全部通过，额外奖励几颗星（0 = 不奖励）<input name="full_bonus" type="number" min="0" max="1000" value="${st.full_bonus}"></label>
    <div class="row2"><label class="field">每连续几天<input name="streak_days" type="number" min="0" max="365" value="${st.streak_days}"></label>
    <label class="field">额外奖励几颗星<input name="streak_bonus" type="number" min="0" max="1000" value="${st.streak_bonus}"></label></div>
    <button class="btn btn-go btn-full" type="submit">保存规则</button></form>
  <div class="sec-title"><h3>修改家长密码</h3></div><form class="card" data-f="password">
    <label class="field">原密码<input name="old" type="password" autocomplete="current-password" required></label>
    <label class="field">新密码（至少 6 位）<input name="new" type="password" autocomplete="new-password" minlength="6" required></label>
    <button class="btn btn-go btn-full" type="submit">修改密码</button></form>
  <div class="sec-title"><h3>设备与数据</h3></div><div class="card stack">
    <p class="hint">家长在哪台设备上登录过，那台设备就被授权，孩子可以在上面直接打卡。设备丢了或想收回授权，点下面的按钮。</p>
    <button class="btn btn-ghost btn-full" data-a="clearDevices">让其他所有设备退出登录</button>
    <button class="btn btn-ghost btn-full" data-a="export">⬇️ 下载数据备份（JSON）</button></div></div>`;
};
F.rules = async f => {
  await put('/settings', {full_bonus: +f.full_bonus.value, streak_days: +f.streak_days.value, streak_bonus: +f.streak_bonus.value});
  toast('规则已保存'); await render();
};
F.password = async f => { await api('/password', {old: f.old.value, new: f.new.value}); f.reset(); toast('密码已修改，其他设备上的家长登录已失效'); };
A.clearDevices = async () => {
  if (!confirm('其他所有设备（包括孩子的）都需要家长重新登录一次才能使用，确定吗？')) return;
  await api('/devices/clear', {}); toast('已完成');
};
A.export = async () => {
  const data = await api('/export');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], {type: 'application/json'}));
  a.download = `星星打卡备份-${S.state.today}.json`;
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
A.kidEdit = d => {
  const k = S.kids.find(x => x.id === +d.id);
  sheet(`<h3>编辑孩子</h3><p>孩子密码是可选的，用来防止兄弟姐妹互相代打卡</p><form data-f="kidEdit" data-id="${k.id}">
    <label class="field">名字<input name="name" value="${esc(k.name)}" maxlength="12" required></label>
    <div class="field">头像${avatarPicker(k.avatar)}</div>
    <label class="field">${k.has_pin ? '改成新密码（留空 = 不改）' : '设置登录密码（4~6 位数字，留空 = 不要密码）'}<input name="pin" inputmode="numeric" maxlength="6" autocomplete="off"></label>
    ${k.has_pin ? `<label class="check"><input type="checkbox" name="nopin"> 取消密码</label>` : ''}
    <button class="btn btn-go btn-full" type="submit">保存</button>
    ${S.kids.length > 1 ? `<button type="button" class="btn btn-no btn-full" data-a="kidDel" data-id="${k.id}">删除这个孩子</button>` : ''}</form>`);
};
F.kidEdit = async f => {
  const pin = f.nopin && f.nopin.checked ? '' : (f.pin.value.trim() || null);
  await put(`/kids/${f.dataset.id}`, {name: f.name.value, avatar: f.avatar.value, pin});
  closeSheet(); toast('已保存'); await refreshKids(); await render();
};
A.kidDel = async d => {
  if (!confirm('删除后这个孩子不能再登录，数据会保留在备份里。确定吗？')) return;
  await del(`/kids/${d.id}`); closeSheet(); await refreshKids(); S.kidId = S.kids[0].id; await render();
};
A.kidAdd = () => sheet(`<h3>添加孩子</h3><p>每个孩子有自己的任务、星星和回顾</p><form data-f="kidAdd">
  <label class="field">名字<input name="name" maxlength="12" required></label>
  <div class="field">头像${avatarPicker('🐼')}</div>
  <label class="field">初始任务<select name="tasks"><option value="default">纸质表里的 19 个项目</option>
    ${S.kids.map(k => `<option value="copy:${k.id}">复制 ${esc(k.name)} 的任务</option>`).join('')}<option value="none">先不加，稍后自己添加</option></select></label>
  <button class="btn btn-go btn-full" type="submit">添加</button></form>`);
F.kidAdd = async f => {
  const r = await api('/kids', {name: f.name.value, avatar: f.avatar.value, tasks: f.tasks.value});
  closeSheet(); toast('已添加'); await refreshKids(); S.kidId = r.id; store.set('kid', r.id); await render();
};
async function refreshKids() { const st = await api('/state'); S.state = st; S.kids = st.kids; }

// ---------------------------------------------------------------- 周 / 月回顾
A.setRv = d => { S.rv = {mode: d.m, off: 0}; return render(); };
A.moveRv = d => { S.rv.off = Math.min(0, S.rv.off + +d.d); return render(); };
F.note = async f => { await put(`/kids/${S.kidId}/notes`, {key: f.dataset.key, text: f.text.value}); toast('已保存，孩子在回顾页能看到 💌'); };
const delta = (n, unit = '') => n === 0 ? '持平' : `${n > 0 ? '↑' : '↓'} ${Math.abs(n)}${unit}`;
const lvl = s => s.future || s.none ? '' : s.full ? 'l3' : s.total && s.ok / s.total >= .5 ? 'l2' : (s.ok + (s.extra || 0)) > 0 ? 'l1' : '';

async function recapHtml(isParent) {
  const {mode, off} = S.rv;
  const r = S.recap = await api(`/kids/${S.kidId}/recap?mode=${mode}&off=${off}`);
  const p = r.period, c = r.cur, pv = r.prev, u = mode === 'week' ? '周' : '月';
  let h = `<div class="wrap">
    <div class="seg"><button class="${mode === 'week' ? 'on' : ''}" data-a="setRv" data-m="week">📅 周回顾</button><button class="${mode === 'month' ? 'on' : ''}" data-a="setRv" data-m="month">🗓️ 月回顾</button></div>
    <div class="pnav"><button data-a="moveRv" data-d="-1" ${p.can_prev ? '' : 'disabled'}>‹</button>
      <div><b>${p.label}${isParent ? '回顾' : '的我'}</b><small>${p.range}${off === 0 ? ' · 进行中，统计到今天' : ''}</small></div>
      <button data-a="moveRv" data-d="1" ${p.can_next ? '' : 'disabled'}>›</button></div>`;
  if (!c.days) return h + `<div class="card empty"><div>📭</div>这段时间还没有打卡记录</div></div>`;
  const praise = c.rate >= 90 ? '太厉害了！你是超级自律小明星 🌟' : c.rate >= 75 ? '很棒！大部分任务都坚持下来了 💪' : c.rate >= 50 ? '不错哦，再加把劲会更好 🚀' : '没关系，我们一起慢慢进步 🌱';
  h += `<div class="sum"><div class="sum-top"><div><small>必做完成率</small><div class="big">${c.rate}<em>%</em></div></div>
      ${pv.days ? `<div class="chip">比上${u} ${delta(c.rate - pv.rate, '%')}</div>` : ''}</div>
    <div class="praise">${isParent ? `${c.days} 天里必做完成 ${c.ok}/${c.total} 项，选做 ${c.extra} 次` : praise}</div>
    <div class="stats">
      <div class="stat"><b>⭐${c.stars}</b><span>获得星星</span></div>
      <div class="stat"><b>${c.full}</b><span>全勤天数</span></div>
      <div class="stat"><b>${c.longest}</b><span>最长连续</span></div>
      <div class="stat"><b>${c.reds.length}</b><span>兑换奖励</span></div>
    </div></div>`;
  h += `<div class="sec-title"><h3>每日完成情况</h3><small>${mode === 'week' ? '柱子上方是当天获得的星星' : '颜色越深完成越多'}</small></div><div class="card">`;
  if (mode === 'week') {
    h += `<div class="bars">` + r.days.map(s => {
      const ratio = s.total ? s.ok / s.total : (s.extra ? .25 : 0);
      return `<div class="bcol"><small>${s.stars ? '⭐' + s.stars : ''}</small><div class="btrack"><i class="${lvl(s)}" style="height:${ratio * 100}%"></i></div><span class="${s.today ? 'td' : ''}">${s.today ? '今天' : '周' + DAYS[s.wd]}</span></div>`;
    }).join('') + `</div>`;
  } else {
    h += `<div class="cal">` + DAYS.map(x => `<div class="h">${x}</div>`).join('') + '<div></div>'.repeat(p.lead) +
      r.days.map(s => `<div class="c ${s.future || s.none ? 'fut' : lvl(s)} ${s.today ? 'td' : ''}" title="${s.total ? s.ok + '/' + s.total : ''}">${s.day}</div>`).join('') + `</div>`;
  }
  h += `<div class="legend2"><span><i></i>没打卡</span><span><i class="l1"></i>完成一点</span><span><i class="l2"></i>必做过半</span><span><i class="l3"></i>必做全完成</span></div></div>`;

  const best = r.must[0], worst = r.must[r.must.length - 1], top = r.opt[0];
  const pct = x => Math.round(x.ok * 100 / x.total);
  h += `<div class="sec-title"><h3>${isParent ? `本${u}亮点与问题` : `我的${u}小结`}</h3></div><div class="card">`;
  if (best) h += `<div class="hl"><span>🏆</span><div><b>${isParent ? '坚持得最好' : '我最棒的习惯'}：${esc(best.icon)} ${esc(best.name)}</b><small>完成 ${best.ok}/${best.total} 次（${pct(best)}%）</small></div></div>`;
  if (worst && worst !== best && pct(worst) < 85) h += `<div class="hl"><span>💪</span><div><b>${isParent ? '需要关注' : '下次要加油'}：${esc(worst.icon)} ${esc(worst.name)}</b><small>完成 ${worst.ok}/${worst.total} 次（${pct(worst)}%）${isParent ? ' · 可以考虑调整时间或难度' : ''}</small></div></div>`;
  if (top) h += `<div class="hl"><span>🌈</span><div><b>${isParent ? '最积极的选做' : '我最爱做的选做'}：${esc(top.icon)} ${esc(top.name)}</b><small>做了 ${top.ok} 次 · 选做一共完成 ${c.extra} 次</small></div></div>`;
  h += `<div class="hl"><span>⭐</span><div><b>星星收支：获得 ${c.stars}，花掉 ${c.spent}</b><small>本${u}净${c.stars - c.spent >= 0 ? '攒下' : '多花'} ${Math.abs(c.stars - c.spent)} 颗星${c.reds.length ? ' · 兑换了 ' + [...new Set(c.reds.map(x => x.icon))].map(esc).join('') : ''}</small></div></div>`;
  if (c.rej) h += `<div class="hl"><span>📝</span><div><b>被退回 ${c.rej} 次</b><small>${c.top_reason ? `最常见原因：「${esc(c.top_reason)}」` : ''}</small></div></div>`;
  if (isParent && pv.days) h += `<div class="hl"><span>📈</span><div><b>和上${u}比</b><small>完成率 ${delta(c.rate - pv.rate, '%')} · 星星 ${delta(c.stars - pv.stars)} · 全勤 ${delta(c.full - pv.full, ' 天')} · 退回 ${delta(c.rej - pv.rej, ' 次')}</small></div></div>`;
  h += `</div>`;

  if (r.must.length) h += `<div class="sec-title"><h3>必做任务完成率</h3></div><div class="card">` + r.must.map(x => {
    const v = pct(x), col = v >= 85 ? 'var(--ok)' : v >= 60 ? 'var(--wait)' : 'var(--no)';
    return `<div class="trow"><div class="tt"><span>${esc(x.icon)} ${esc(x.name)}</span><em>${x.ok}/${x.total} · ${v}%</em></div><div class="tbar"><i style="width:${v}%;background:${col}"></i></div></div>`;
  }).join('') + `</div>`;
  if (r.opt.length) h += `<div class="sec-title"><h3>选做任务</h3><small>${c.days} 天里做了几次</small></div><div class="card">` + r.opt.map(x =>
    `<div class="trow"><div class="tt"><span>${esc(x.icon)} ${esc(x.name)}</span><em>${x.ok} 次</em></div><div class="tbar"><i style="width:${Math.min(100, x.ok / c.days * 100)}%;background:var(--blue)"></i></div></div>`).join('') + `</div>`;

  if (isParent) h += `<div class="sec-title"><h3>💌 给孩子的${u}寄语</h3><small>孩子在回顾页能看到</small></div><form class="card" data-f="note" data-key="${p.key}">
    <textarea name="text" class="ta" rows="3" maxlength="500" placeholder="夸夸孩子这${u}做得好的地方，再说说下${u}的小目标">${esc(r.note)}</textarea>
    <button class="btn btn-go btn-full" type="submit">保存寄语</button></form>`;
  else if (r.note) h += `<div class="sec-title"><h3>💌 爸爸妈妈想对你说</h3></div><div class="card letter"><p>${esc(r.note)}</p></div>`;
  return h + `</div>`;
}

// ---------------------------------------------------------------- 小工具
function sheet(html, focusSel) {
  $('#sheet').innerHTML = html;
  $('#mask').classList.add('show');
  if (focusSel) setTimeout(() => { const el = $('#sheet ' + focusSel); if (el) el.focus(); }, 80);
}
function closeSheet() { $('#mask').classList.remove('show'); }
let toastTimer;
function toast(m) {
  const t = $('#toast'); t.textContent = m; t.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 2000);
}
function burst() {
  for (let i = 0; i < 16; i++) {
    const e = document.createElement('div');
    e.className = 'burst'; e.textContent = ['⭐', '✨', '🌟'][i % 3];
    e.style.left = innerWidth / 2 + 'px'; e.style.top = innerHeight / 2 + 'px';
    const a = Math.random() * Math.PI * 2, dd = 100 + Math.random() * 120;
    e.style.setProperty('--dx', Math.cos(a) * dd + 'px'); e.style.setProperty('--dy', Math.sin(a) * dd + 'px');
    document.body.appendChild(e); setTimeout(() => e.remove(), 1000);
  }
}
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeSheet(); });
// 回到页面时刷新（例如家长在另一台设备审核后，孩子切回来能看到最新状态）
document.addEventListener('visibilitychange', () => { if (!document.hidden && S.me && !$('#mask').classList.contains('show')) render(); });

boot().catch(e => { $('#view').innerHTML = `<div class="wrap"><div class="card empty"><div>😵</div>${esc(e.message)}</div></div>`; });
