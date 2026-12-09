#!/usr/bin/env python3
"""星星打卡 —— 小学生打卡系统后端。

只用 Python 标准库（3.10+）：http.server + sqlite3，不需要安装任何依赖。
运行：python3 server/app.py          备份：python3 server/app.py backup 目标文件.db
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import traceback
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).resolve().parent.parent
PUBLIC = (BASE / 'public').resolve()
DATA_DIR = Path(os.environ.get('DATA_DIR', BASE / 'data'))
DB_PATH = DATA_DIR / 'checkin.db'
HOST = os.environ.get('HOST', '0.0.0.0')
PORT = int(os.environ.get('PORT', '8080'))
TRUST_PROXY = os.environ.get('TRUST_PROXY', '0') == '1'      # 前面有 Caddy/Nginx 时设为 1
COOKIE_SECURE = os.environ.get('COOKIE_SECURE', 'auto')       # auto / 1 / 0
PARENT_IDLE = int(os.environ.get('PARENT_IDLE_MINUTES', '120')) * 60  # 家长不勾“记住我”时的空闲超时

WRITE_LOCK = threading.Lock()   # 单进程内串行化所有写操作，保证星星结算不会并发出错


# ---------------------------------------------------------------- 时间
def _tz():
    name = os.environ.get('TZ_NAME', 'Asia/Shanghai')
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=float(os.environ.get('TZ_OFFSET', '8'))))


TZ = _tz()
def now(): return datetime.now(TZ)
def today(): return now().date()
def ds(d): return d.isoformat()
def stamp(): return now().strftime('%Y-%m-%d %H:%M:%S')
def plus(d, n): return d + timedelta(days=n)


def parse_date(s):
    try:
        return date.fromisoformat(str(s))
    except Exception:
        err('日期格式不对')


# ---------------------------------------------------------------- 数据库
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kids(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, avatar TEXT NOT NULL DEFAULT '🐯',
  pin_hash TEXT, sort INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, kid_id INTEGER NOT NULL REFERENCES kids(id),
  icon TEXT NOT NULL, name TEXT NOT NULL, stars INTEGER NOT NULL DEFAULT 1,
  must INTEGER NOT NULL DEFAULT 0,          -- 1=必做（算完成率和全勤奖）
  days INTEGER NOT NULL DEFAULT 127,        -- 位掩码：bit0=周一 ... bit6=周日
  sort INTEGER NOT NULL DEFAULT 0,
  start_date TEXT NOT NULL, end_date TEXT); -- end_date 非空 = 已删除（保留历史）
CREATE TABLE IF NOT EXISTS checkins(
  id INTEGER PRIMARY KEY, kid_id INTEGER NOT NULL, task_id INTEGER NOT NULL REFERENCES tasks(id),
  date TEXT NOT NULL, status TEXT NOT NULL,  -- pending / approved / rejected
  note TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', rejects INTEGER NOT NULL DEFAULT 0,
  by_parent INTEGER NOT NULL DEFAULT 0, submitted_at TEXT, reviewed_at TEXT,
  UNIQUE(kid_id, task_id, date));
CREATE TABLE IF NOT EXISTS ledger(           -- 星星流水，余额 = SUM(amount)
  id INTEGER PRIMARY KEY, kid_id INTEGER NOT NULL, date TEXT NOT NULL, amount INTEGER NOT NULL,
  kind TEXT NOT NULL,                        -- task / revoke / full / streak / redeem / refund / adjust
  ref_id INTEGER, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rewards(
  id INTEGER PRIMARY KEY, icon TEXT NOT NULL, name TEXT NOT NULL, cost INTEGER NOT NULL,
  sort INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS redemptions(
  id INTEGER PRIMARY KEY, kid_id INTEGER NOT NULL, reward_id INTEGER, icon TEXT NOT NULL, name TEXT NOT NULL,
  cost INTEGER NOT NULL, status TEXT NOT NULL, date TEXT NOT NULL, created_at TEXT NOT NULL, decided_at TEXT);
CREATE TABLE IF NOT EXISTS notes(
  kid_id INTEGER NOT NULL, pkey TEXT NOT NULL, text TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY(kid_id, pkey));
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, role TEXT NOT NULL, kid_id INTEGER,
  expires REAL NOT NULL, idle INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices(token TEXT PRIMARY KEY, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_ck_kid_date ON checkins(kid_id, date);
CREATE INDEX IF NOT EXISTS ix_ck_status ON checkins(status);
CREATE INDEX IF NOT EXISTS ix_ledger_kid ON ledger(kid_id, date);
"""

DEFAULT_SETTINGS = {'full_bonus': '5', 'streak_bonus': '20', 'streak_days': '7'}

# 来自家长原来的纸质打卡表
DEFAULT_TASKS = [
    ('🏫', '学校作业', 5, 1), ('📖', '读绘本故事', 3, 1), ('⚽', '踢球', 3, 0), ('💪', '拉吊环', 2, 0),
    ('🪢', '跳绳', 2, 0), ('🦶', '单脚跳', 1, 0), ('🔤', '增加单词量', 3, 1), ('📜', '增加古诗量', 3, 1),
    ('🔢', '做数学题', 3, 1), ('🔠', '做沪学习英语题', 2, 0), ('📕', '做语文题', 2, 0), ('💡', '做火花思维题', 2, 0),
    ('🧩', '做迷宫题、数独', 2, 0), ('🎨', '画画', 2, 0), ('📺', '看《螺丝钉》', 1, 0), ('✂️', '折纸', 1, 0),
    ('🏸', '打羽毛球', 3, 0), ('🎤', '讲课', 3, 0), ('🏓', '乒乓球颠球', 2, 0),
]
DEFAULT_REWARDS = [('📺', '看动画片 30 分钟', 20), ('🎮', '玩游戏 30 分钟', 30), ('🍦', '吃一个冰淇淋', 25),
                   ('🛌', '晚睡 30 分钟', 40), ('📚', '买一本新书', 60), ('🎡', '周末去游乐园', 150)]


def connect():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    return c


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = connect()
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        c.execute('INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)', (k, v))
    c.commit()
    c.close()


def get_setting(c, key, default=None):
    r = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return r[0] if r else default


def set_setting(c, key, value):
    c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
              (key, str(value)))


def int_setting(c, key):
    return int(get_setting(c, key, DEFAULT_SETTINGS.get(key, '0')))


# ---------------------------------------------------------------- 密码
def hash_secret(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f'scrypt${salt.hex()}${h.hex()}'


def check_secret(pw, stored):
    try:
        _, salt, h = stored.split('$')
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


class RateLimit:
    """登录失败次数限制：每个 IP 10 分钟内最多失败 8 次。"""
    def __init__(self, limit=8, window=600):
        self.limit, self.window, self.fails, self.lock = limit, window, defaultdict(deque), threading.Lock()

    def check(self, ip):
        with self.lock:
            q = self.fails[ip]
            while q and q[0] < time.time() - self.window:
                q.popleft()
            if len(q) >= self.limit:
                err('尝试次数太多，请 10 分钟后再试', 429)

    def fail(self, ip):
        with self.lock:
            self.fails[ip].append(time.time())


LOGIN_LIMIT = RateLimit()


# ---------------------------------------------------------------- 业务逻辑
class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


def err(msg, status=400):
    raise ApiError(status, msg)


def alive(t, d):
    s = ds(d)
    return t['start_date'] <= s and (t['end_date'] is None or s <= t['end_date'])


def scheduled(t, d):
    return alive(t, d) and bool((t['days'] >> d.weekday()) & 1)


def kid_tasks(c, kid):
    rows = c.execute('SELECT * FROM tasks WHERE kid_id=? ORDER BY sort, id', (kid,)).fetchall()
    return [dict(r) for r in rows]


def display_order(tasks):
    return sorted(tasks, key=lambda t: (-t['must'], t['sort'], t['id']))


def range_data(c, kid, start, end):
    cks = c.execute('SELECT * FROM checkins WHERE kid_id=? AND date BETWEEN ? AND ?', (kid, ds(start), ds(end)))
    cmap = {(r['task_id'], r['date']): dict(r) for r in cks}
    led = c.execute("SELECT date, SUM(amount) s FROM ledger WHERE kid_id=? AND date BETWEEN ? AND ? "
                    "AND kind IN ('task','revoke','full','streak') GROUP BY date", (kid, ds(start), ds(end)))
    return cmap, {r['date']: r['s'] for r in led}


def day_stat(d, tasks, cmap, stars, td, kid_start):
    s = ds(d)
    base = {'date': s, 'day': d.day, 'wd': d.weekday(), 'today': d == td}
    if d > td:
        return {**base, 'future': True}
    if s < kid_start:
        return {**base, 'none': True}
    total = ok = extra = 0
    for t in tasks:
        ck = cmap.get((t['id'], s))
        appr = bool(ck and ck['status'] == 'approved')
        if t['must'] and scheduled(t, d):
            total += 1
            ok += appr
        elif appr:
            extra += 1
    return {**base, 'total': total, 'ok': ok, 'extra': extra, 'full': total > 0 and ok == total,
            'stars': stars.get(s, 0) or 0}


def kid_start(c, kid):
    k = c.execute('SELECT created_at FROM kids WHERE id=?', (kid,)).fetchone()
    t = c.execute('SELECT MIN(start_date) FROM tasks WHERE kid_id=?', (kid,)).fetchone()[0]
    first = k['created_at'][:10]
    return min(first, t) if t else first


def approved_dates(c, kid):
    return {r[0] for r in c.execute("SELECT DISTINCT date FROM checkins WHERE kid_id=? AND status='approved'", (kid,))}


def streak_ending(dates, d):
    n = 0
    while ds(d) in dates:
        n += 1
        d = plus(d, -1)
    return n


def current_streak(c, kid):
    dates, td = approved_dates(c, kid), today()
    return streak_ending(dates, td) or streak_ending(dates, plus(td, -1))


def longest_streak(dates):
    best = run = 0
    prev = None
    for s in sorted(dates):
        d = date.fromisoformat(s)
        run = run + 1 if prev and d == plus(prev, 1) else 1
        best, prev = max(best, run), d
    return best


def balances(c, kid):
    bal = c.execute('SELECT COALESCE(SUM(amount),0) FROM ledger WHERE kid_id=?', (kid,)).fetchone()[0]
    earned = c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE kid_id=? AND "
                       "(kind IN ('task','revoke','full','streak') OR (kind='adjust' AND amount>0))",
                       (kid,)).fetchone()[0]
    return bal, earned


def add_ledger(c, kid, d, amount, kind, ref=None, note=''):
    if amount:
        c.execute('INSERT INTO ledger(kid_id,date,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?,?)',
                  (kid, d, amount, kind, ref, note, stamp()))


def ledger_sum(c, kid, d, kind):
    return c.execute('SELECT COALESCE(SUM(amount),0) FROM ledger WHERE kid_id=? AND date=? AND kind=?',
                     (kid, d, kind)).fetchone()[0]


def must_all_done(c, kid, d):
    must = [t for t in kid_tasks(c, kid) if t['must'] and scheduled(t, d)]
    done = {r[0] for r in c.execute("SELECT task_id FROM checkins WHERE kid_id=? AND date=? AND status='approved'",
                                    (kid, ds(d)))}
    return bool(must) and all(t['id'] in done for t in must)


def approve_checkin(c, ck):
    """通过一条打卡：发星星，并检查当天全勤奖、连续打卡奖。返回额外奖励列表。"""
    kid, s = ck['kid_id'], ck['date']
    d = date.fromisoformat(s)
    task = c.execute('SELECT * FROM tasks WHERE id=?', (ck['task_id'],)).fetchone()
    first_of_day = not c.execute("SELECT 1 FROM checkins WHERE kid_id=? AND date=? AND status='approved'",
                                 (kid, s)).fetchone()
    c.execute("UPDATE checkins SET status='approved', reviewed_at=? WHERE id=?", (stamp(), ck['id']))
    add_ledger(c, kid, s, task['stars'], 'task', ck['id'], task['name'])
    bonuses = []
    fb = int_setting(c, 'full_bonus')
    if fb and ledger_sum(c, kid, s, 'full') <= 0 and must_all_done(c, kid, d):
        add_ledger(c, kid, s, fb, 'full', note='必做全部完成')
        bonuses.append({'kind': 'full', 'stars': fb})
    sd, sb = int_setting(c, 'streak_days'), int_setting(c, 'streak_bonus')
    if first_of_day and sd > 0 and sb:
        n = streak_ending(approved_dates(c, kid), d)
        if n and n % sd == 0 and ledger_sum(c, kid, s, 'streak') <= 0:
            add_ledger(c, kid, s, sb, 'streak', note=f'连续打卡 {n} 天')
            bonuses.append({'kind': 'streak', 'stars': sb, 'days': n})
    return bonuses


def revoke_checkin(c, ck, reason):
    """撤销已通过的打卡：扣回这条的星星；如果当天因此不再全勤，扣回全勤奖。"""
    kid, s = ck['kid_id'], ck['date']
    got = c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE ref_id=? AND kind IN ('task','revoke')",
                    (ck['id'],)).fetchone()[0]
    add_ledger(c, kid, s, -got, 'revoke', ck['id'], reason)
    c.execute("UPDATE checkins SET status='rejected', reason=?, rejects=rejects+1, reviewed_at=? WHERE id=?",
              (reason, stamp(), ck['id']))
    full = ledger_sum(c, kid, s, 'full')
    if full > 0 and not must_all_done(c, kid, date.fromisoformat(s)):
        add_ledger(c, kid, s, -full, 'full', note='撤销后不再全勤')


def compute_badges(c, kid, earned):
    longest = longest_streak(approved_dates(c, kid))
    napp = c.execute("SELECT COUNT(*) FROM checkins WHERE kid_id=? AND status='approved'", (kid,)).fetchone()[0]
    full = c.execute("SELECT 1 FROM ledger WHERE kid_id=? AND kind='full' GROUP BY date HAVING SUM(amount)>0 LIMIT 1",
                     (kid,)).fetchone()
    red = c.execute("SELECT 1 FROM redemptions WHERE kid_id=? AND status='approved' LIMIT 1", (kid,)).fetchone()
    return [
        {'i': '🌱', 'n': '第一次打卡', 'd': '完成首次打卡', 'got': napp >= 1},
        {'i': '🔥', 'n': '三天不断', 'd': '连续打卡 3 天', 'got': longest >= 3},
        {'i': '⚡', 'n': '一周坚持', 'd': '连续打卡 7 天', 'got': longest >= 7},
        {'i': '💯', 'n': '完美一天', 'd': '必做全部通过', 'got': bool(full)},
        {'i': '🌟', 'n': '百星达人', 'd': '累计获得 100 星', 'got': earned >= 100},
        {'i': '🎁', 'n': '第一次兑换', 'd': '兑换一个奖励', 'got': bool(red)},
        {'i': '🏅', 'n': '百次打卡', 'd': '累计通过 100 次', 'got': napp >= 100},
        {'i': '👑', 'n': '月度之星', 'd': '连续打卡 30 天', 'got': longest >= 30},
        {'i': '🚀', 'n': '五百星', 'd': '累计获得 500 星', 'got': earned >= 500},
    ]


def period(mode, off, td):
    if mode == 'week':
        mon = plus(td, -td.weekday() + 7 * off)
        days = [plus(mon, i) for i in range(7)]
        label = '本周' if off == 0 else '上周' if off == -1 else f'{mon.month}月{mon.day}日那周'
        rng = f'{mon.month}.{mon.day} – {days[-1].month}.{days[-1].day}'
        return {'mode': mode, 'key': 'w' + ds(mon), 'label': label, 'range': rng, 'days': days}
    y, m = td.year, td.month + off
    while m < 1:
        m, y = m + 12, y - 1
    while m > 12:
        m, y = m - 12, y + 1
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    days = [plus(first, i) for i in range((nxt - first).days)]
    label = '本月' if off == 0 else '上个月' if off == -1 else f'{y}年{m}月' if y != td.year else f'{m}月'
    return {'mode': mode, 'key': 'm' + ds(first), 'label': label, 'range': f'{y}年{m}月', 'days': days}


def summarize(c, kid, days, td, kstart, tasks):
    cmap, stars = range_data(c, kid, days[0], days[-1])
    stats = [day_stat(d, tasks, cmap, stars, td, kstart) for d in days]
    valid = [s for s in stats if not s.get('future') and not s.get('none')]
    vset = {s['date'] for s in valid}
    per, reasons = {}, defaultdict(int)
    rej = run = longest = 0
    for s in valid:
        run = run + 1 if (s['ok'] + s['extra']) > 0 else 0
        longest = max(longest, run)
        d = date.fromisoformat(s['date'])
        for t in tasks:
            ck = cmap.get((t['id'], s['date']))
            appr = bool(ck and ck['status'] == 'approved')
            sch = scheduled(t, d)
            if sch or appr:
                p = per.setdefault(t['id'], {'ok': 0, 'total': 0})
                p['total'] += sch
                p['ok'] += appr
    for ck in cmap.values():
        if ck['date'] in vset and ck['rejects']:
            rej += ck['rejects']
            if ck['reason']:
                reasons[ck['reason']] += ck['rejects']
    reds = [dict(r) for r in c.execute(
        "SELECT icon,name,cost FROM redemptions WHERE kid_id=? AND date BETWEEN ? AND ? AND status!='rejected'",
        (kid, ds(days[0]), ds(days[-1])))]
    total = sum(s['total'] for s in valid)
    ok = sum(s['ok'] for s in valid)
    return {
        'stats': stats, 'per': per,
        'days': len(valid), 'total': total, 'ok': ok, 'extra': sum(s['extra'] for s in valid),
        'rate': round(ok * 100 / total) if total else 0, 'stars': sum(s['stars'] for s in valid),
        'full': sum(1 for s in valid if s['full']), 'longest': longest, 'rej': rej,
        'top_reason': max(reasons, key=reasons.get) if reasons else None,
        'reds': reds, 'spent': sum(r['cost'] for r in reds),
    }


# ---------------------------------------------------------------- 路由
ROUTES = []


def route(method, pattern, auth=None):
    rx = re.compile('^' + re.sub(r'<(\w+)>', r'(?P<\1>[0-9]+)', pattern) + '$')

    def deco(fn):
        ROUTES.append((method, rx, auth, fn))
        return fn
    return deco


class Ctx:
    def __init__(self, handler, conn, body, query, params):
        self.h, self.c, self.b, self.q, self.p = handler, conn, body, query, params
        self.cookies, self.sess, self.sid, self.device = [], None, None, None
        self.ip = handler.client_ip()
        jar = SimpleCookie()
        try:
            jar.load(handler.headers.get('Cookie', ''))
        except Exception:
            pass
        self.sid = jar['sid'].value if 'sid' in jar else None
        dev = jar['dev'].value if 'dev' in jar else None
        if dev and conn.execute('SELECT 1 FROM devices WHERE token=?', (dev,)).fetchone():
            self.device = dev
        if self.sid:
            r = conn.execute('SELECT * FROM sessions WHERE token=? AND expires>?', (self.sid, time.time())).fetchone()
            if r:
                self.sess = dict(r)
                if r['idle'] and r['expires'] - time.time() < r['idle'] - 60:   # 滑动续期
                    conn.execute('UPDATE sessions SET expires=? WHERE token=?', (time.time() + r['idle'], self.sid))
                    conn.commit()

    def set_cookie(self, name, value, max_age):
        secure = COOKIE_SECURE == '1' or (COOKIE_SECURE == 'auto' and self.h.is_https())
        self.cookies.append(f'{name}={value}; Path=/; Max-Age={int(max_age)}; HttpOnly; SameSite=Lax'
                            + ('; Secure' if secure else ''))

    def int_(self, key, default=0, lo=None, hi=None, src=None):
        src = self.b if src is None else src
        v = src.get(key, default)
        if isinstance(v, list):
            v = v[0]
        try:
            v = int(v)
        except Exception:
            err(f'参数 {key} 不对')
        if lo is not None and v < lo or hi is not None and v > hi:
            err(f'参数 {key} 超出范围')
        return v

    def str_(self, key, maxlen=50, required=False):
        v = str(self.b.get(key) or '').strip()[:maxlen]
        if required and not v:
            err('请填写完整')
        return v

    def kid(self, kid_id=None):
        """取孩子并检查权限：家长可以看所有孩子，孩子只能看自己。"""
        kid_id = int(kid_id if kid_id is not None else self.p['kid'])
        if self.sess['role'] != 'parent' and self.sess['kid_id'] != kid_id:
            err('没有权限', 403)
        k = self.c.execute('SELECT * FROM kids WHERE id=? AND active=1', (kid_id,)).fetchone()
        if not k:
            err('找不到这个孩子', 404)
        return dict(k)

    def new_session(self, role, kid_id, ttl, idle=0):
        tok = secrets.token_urlsafe(32)
        self.c.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
        if self.sid:
            self.c.execute('DELETE FROM sessions WHERE token=?', (self.sid,))
        self.c.execute('INSERT INTO sessions VALUES(?,?,?,?,?)', (tok, role, kid_id, time.time() + (idle or ttl), idle))
        self.set_cookie('sid', tok, ttl)
        self.sess = {'role': role, 'kid_id': kid_id}

    def trust_device(self):
        if not self.device:
            tok = secrets.token_urlsafe(32)
            self.c.execute('INSERT INTO devices VALUES(?,?)', (tok, stamp()))
            self.set_cookie('dev', tok, 400 * 86400)
            self.device = tok


def kid_public(k):
    return {'id': k['id'], 'name': k['name'], 'avatar': k['avatar'], 'has_pin': bool(k['pin_hash'])}


def task_public(t):
    return {k: t[k] for k in ('id', 'icon', 'name', 'stars', 'must', 'days', 'sort', 'start_date', 'end_date')}


def list_kids(c):
    return [kid_public(k) for k in c.execute('SELECT * FROM kids WHERE active=1 ORDER BY sort, id')]


def settings_public(c):
    return {k: int_setting(c, k) for k in DEFAULT_SETTINGS}


def create_kid(c, name, avatar, task_src):
    cur = c.execute('INSERT INTO kids(name,avatar,created_at) VALUES(?,?,?)', (name, avatar, stamp()))
    kid = cur.lastrowid
    td = ds(today())
    if task_src == 'default':
        for i, (icon, n, stars, must) in enumerate(DEFAULT_TASKS):
            c.execute('INSERT INTO tasks(kid_id,icon,name,stars,must,sort,start_date) VALUES(?,?,?,?,?,?,?)',
                      (kid, icon, n, stars, must, i, td))
    elif task_src.startswith('copy:'):
        src = int(task_src[5:])
        for t in c.execute('SELECT * FROM tasks WHERE kid_id=? AND end_date IS NULL ORDER BY sort,id', (src,)).fetchall():
            c.execute('INSERT INTO tasks(kid_id,icon,name,stars,must,days,sort,start_date) VALUES(?,?,?,?,?,?,?,?)',
                      (kid, t['icon'], t['name'], t['stars'], t['must'], t['days'], t['sort'], td))
    return kid


# ----- 状态 / 登录
@route('GET', '/health')
def h_health(ctx):
    return {'ok': True}


@route('GET', '/state')
def h_state(ctx):
    c = ctx.c
    me = None
    if ctx.sess:
        me = {'role': ctx.sess['role'], 'kid_id': ctx.sess['kid_id']}
    trusted = bool(ctx.device) or bool(me)
    return {'setup_needed': get_setting(c, 'parent_hash') is None, 'me': me, 'trusted': trusted,
            'kids': list_kids(c) if trusted else [], 'today': ds(today()), 'settings': settings_public(c)}


@route('POST', '/setup')
def h_setup(ctx):
    c = ctx.c
    if get_setting(c, 'parent_hash') is not None:
        err('已经设置过了')
    pw = str(ctx.b.get('password') or '')
    if len(pw) < 6:
        err('家长密码至少 6 位')
    name = ctx.str_('kid_name', 12, required=True)
    set_setting(c, 'parent_hash', hash_secret(pw))
    create_kid(c, name, ctx.str_('avatar', 8) or '🐯', 'default' if ctx.b.get('default_tasks', True) else 'none')
    for i, (icon, n, cost) in enumerate(DEFAULT_REWARDS):
        c.execute('INSERT INTO rewards(icon,name,cost,sort) VALUES(?,?,?,?)', (icon, n, cost, i))
    ctx.trust_device()
    ctx.new_session('parent', None, 30 * 86400)
    return {'ok': True}


@route('POST', '/login/parent')
def h_login_parent(ctx):
    LOGIN_LIMIT.check(ctx.ip)
    stored = get_setting(ctx.c, 'parent_hash')
    if not stored or not check_secret(str(ctx.b.get('password') or ''), stored):
        LOGIN_LIMIT.fail(ctx.ip)
        err('密码不对')
    ctx.trust_device()
    if ctx.b.get('remember'):
        ctx.new_session('parent', None, 30 * 86400)
    else:
        ctx.new_session('parent', None, 30 * 86400, idle=PARENT_IDLE)
    return {'ok': True}


@route('POST', '/login/kid')
def h_login_kid(ctx):
    if not ctx.device:
        err('这台设备还没有被家长授权，请先用家长密码登录一次', 403)
    k = ctx.kid_row = ctx.c.execute('SELECT * FROM kids WHERE id=? AND active=1',
                                    (ctx.int_('kid_id'),)).fetchone()
    if not k:
        err('找不到这个孩子', 404)
    if k['pin_hash']:
        LOGIN_LIMIT.check(ctx.ip)
        if not check_secret(str(ctx.b.get('pin') or ''), k['pin_hash']):
            LOGIN_LIMIT.fail(ctx.ip)
            err('密码不对')
    ctx.new_session('kid', k['id'], 180 * 86400)
    return {'ok': True}


@route('POST', '/logout')
def h_logout(ctx):
    if ctx.sid:
        ctx.c.execute('DELETE FROM sessions WHERE token=?', (ctx.sid,))
    ctx.set_cookie('sid', '', 0)
    return {'ok': True}


# ----- 孩子首页 / 打卡表
@route('GET', '/kids/<kid>/home', 'any')
def h_home(ctx):
    k = ctx.kid()
    c, kid, td = ctx.c, k['id'], today()
    tasks = kid_tasks(c, kid)
    kstart = kid_start(c, kid)
    mon = plus(td, -td.weekday())
    cmap, stars = range_data(c, kid, mon, plus(mon, 6))
    items = []
    for t in display_order(tasks):
        if not scheduled(t, td):
            continue
        ck = cmap.get((t['id'], ds(td)))
        items.append({**task_public(t), 'status': ck['status'] if ck else 'todo', 'checkin_id': ck and ck['id'],
                      'note': ck['note'] if ck else '', 'reason': ck['reason'] if ck else '',
                      'time': (ck['submitted_at'] or '')[11:16] if ck else ''})
    bal, earned = balances(c, kid)
    return {'kid': kid_public(k), 'balance': bal, 'earned': earned, 'streak': current_streak(c, kid),
            'badges': compute_badges(c, kid, earned), 'today': ds(td), 'tasks': items,
            'week': [day_stat(plus(mon, i), tasks, cmap, stars, td, kstart) for i in range(7)],
            'settings': settings_public(c)}


@route('GET', '/kids/<kid>/grid', 'any')
def h_grid(ctx):
    k = ctx.kid()
    c, kid, td = ctx.c, k['id'], today()
    off = ctx.int_('off', 0, -60, 4, src=ctx.q)
    start = plus(td, -td.weekday() - 7 + 14 * off)
    end = plus(start, 13)
    days = [plus(start, i) for i in range(14)]
    tasks = [t for t in display_order(kid_tasks(c, kid))
             if t['start_date'] <= ds(end) and (t['end_date'] is None or t['end_date'] >= ds(start))]
    cmap, stars = range_data(c, kid, start, end)
    rows = []
    for t in tasks:
        cells = []
        for d in days:
            ck = cmap.get((t['id'], ds(d)))
            if ck:
                st = ck['status']
            elif not alive(t, d):
                st = 'na'
            elif d > td:
                st = 'future'
            else:
                st = 'todo' if scheduled(t, d) else 'off'
            cells.append({'st': st, 'cid': ck['id'] if ck else None})
        rows.append({'id': t['id'], 'icon': t['icon'], 'name': t['name'], 'must': t['must'], 'stars': t['stars'],
                     'cells': cells})
    return {'off': off, 'kid': kid_public(k), 'tasks': rows,
            'days': [{'date': ds(d), 'wd': d.weekday(), 'm': d.month, 'd': d.day, 'y': d.year,
                      'today': d == td, 'future': d > td, 'stars': stars.get(ds(d), 0) or 0} for d in days]}


# ----- 打卡 / 审核
@route('POST', '/checkins', 'any')
def h_checkin(ctx):
    if ctx.sess['role'] != 'kid':
        err('家长请在打卡表里点格子直接确认')
    c, kid, td = ctx.c, ctx.sess['kid_id'], today()
    t = c.execute('SELECT * FROM tasks WHERE id=? AND kid_id=?', (ctx.int_('task_id'), kid)).fetchone()
    if not t:
        err('找不到这个任务', 404)
    if not scheduled(t, td):
        err('今天没有安排这项任务')
    note = ctx.str_('note', 200)
    ck = c.execute('SELECT * FROM checkins WHERE kid_id=? AND task_id=? AND date=?', (kid, t['id'], ds(td))).fetchone()
    if ck and ck['status'] in ('pending', 'approved'):
        err('这项已经打过卡了')
    if ck:
        c.execute("UPDATE checkins SET status='pending', note=?, submitted_at=? WHERE id=?", (note, stamp(), ck['id']))
    else:
        c.execute("INSERT INTO checkins(kid_id,task_id,date,status,note,submitted_at) VALUES(?,?,?,'pending',?,?)",
                  (kid, t['id'], ds(td), note, stamp()))
    return {'ok': True}


def get_checkin(c, cid):
    ck = c.execute('SELECT * FROM checkins WHERE id=?', (cid,)).fetchone()
    if not ck:
        err('找不到这条打卡', 404)
    return dict(ck)


@route('POST', '/checkins/<id>/approve', 'parent')
def h_approve(ctx):
    ck = get_checkin(ctx.c, ctx.p['id'])
    if ck['status'] != 'pending':
        err('这条已经处理过了')
    stars = ctx.c.execute('SELECT stars FROM tasks WHERE id=?', (ck['task_id'],)).fetchone()[0]
    return {'stars': stars, 'bonuses': approve_checkin(ctx.c, ck)}


@route('POST', '/checkins/<id>/reject', 'parent')
def h_reject(ctx):
    c = ctx.c
    ck = get_checkin(c, ctx.p['id'])
    reason = ctx.str_('reason', 100) or '再试一次吧'
    if ck['status'] == 'pending':
        c.execute("UPDATE checkins SET status='rejected', reason=?, rejects=rejects+1, reviewed_at=? WHERE id=?",
                  (reason, stamp(), ck['id']))
    elif ck['status'] == 'approved':
        revoke_checkin(c, ck, reason)
    else:
        err('这条已经是退回状态了')
    return {'ok': True}


@route('POST', '/kids/<kid>/mark', 'parent')
def h_mark(ctx):
    """家长直接确认某天某项已完成（对应孩子在纸上打了勾），可以补记以前的日子。"""
    k = ctx.kid()
    c, kid = ctx.c, k['id']
    d = parse_date(ctx.b.get('date'))
    if d > today():
        err('还没到这一天')
    t = c.execute('SELECT * FROM tasks WHERE id=? AND kid_id=?', (ctx.int_('task_id'), kid)).fetchone()
    if not t:
        err('找不到这个任务', 404)
    if not alive(t, d):
        err('这一天这项任务还没开始（可以在任务设置里改开始日期）')
    ck = c.execute('SELECT * FROM checkins WHERE kid_id=? AND task_id=? AND date=?', (kid, t['id'], ds(d))).fetchone()
    if ck and ck['status'] == 'approved':
        err('这项已经通过了')
    if ck:
        c.execute("UPDATE checkins SET status='pending', by_parent=1 WHERE id=?", (ck['id'],))
        cid = ck['id']
    else:
        cid = c.execute("INSERT INTO checkins(kid_id,task_id,date,status,note,by_parent,submitted_at) "
                        "VALUES(?,?,?,'pending','家长代记',1,?)", (kid, t['id'], ds(d), stamp())).lastrowid
    return {'stars': t['stars'], 'bonuses': approve_checkin(c, get_checkin(c, cid))}


@route('GET', '/pending', 'parent')
def h_pending(ctx):
    c = ctx.c
    cks = [dict(r) for r in c.execute(
        "SELECT ck.id, ck.kid_id, ck.date, ck.note, ck.submitted_at, t.icon, t.name, t.stars, k.name kid_name, "
        "k.avatar FROM checkins ck JOIN tasks t ON t.id=ck.task_id JOIN kids k ON k.id=ck.kid_id "
        "WHERE ck.status='pending' AND k.active=1 ORDER BY ck.date, ck.submitted_at")]
    reds = [dict(r) for r in c.execute(
        "SELECT r.*, k.name kid_name, k.avatar FROM redemptions r JOIN kids k ON k.id=r.kid_id "
        "WHERE r.status='pending' AND k.active=1 ORDER BY r.created_at")]
    done = []
    kid = ctx.q.get('kid', [None])[0]
    if kid and kid.isdigit():
        done = [dict(r) for r in c.execute(
            "SELECT ck.id, ck.status, ck.reason, ck.by_parent, t.icon, t.name, t.stars FROM checkins ck "
            "JOIN tasks t ON t.id=ck.task_id WHERE ck.kid_id=? AND ck.date=? AND ck.status IN ('approved','rejected') "
            "ORDER BY ck.reviewed_at DESC", (int(kid), ds(today())))]
    return {'checkins': cks, 'redemptions': reds, 'done': done, 'count': len(cks) + len(reds)}


# ----- 任务设置
def task_input(ctx):
    days = ctx.int_('days', 127, 1, 127)
    start = parse_date(ctx.b.get('start_date') or ds(today()))
    return (ctx.str_('icon', 8) or '🎯', ctx.str_('name', 30, required=True), ctx.int_('stars', 1, 0, 50),
            1 if ctx.b.get('must') else 0, days, ds(start))


def get_task(c, tid):
    t = c.execute('SELECT * FROM tasks WHERE id=?', (tid,)).fetchone()
    if not t:
        err('找不到这个任务', 404)
    return dict(t)


@route('GET', '/kids/<kid>/tasks', 'parent')
def h_tasks(ctx):
    k = ctx.kid()
    return {'tasks': [task_public(t) for t in kid_tasks(ctx.c, k['id']) if t['end_date'] is None]}


@route('POST', '/kids/<kid>/tasks', 'parent')
def h_task_add(ctx):
    k = ctx.kid()
    icon, name, stars, must, days, start = task_input(ctx)
    srt = ctx.c.execute('SELECT COALESCE(MAX(sort),-1)+1 FROM tasks WHERE kid_id=?', (k['id'],)).fetchone()[0]
    ctx.c.execute('INSERT INTO tasks(kid_id,icon,name,stars,must,days,sort,start_date) VALUES(?,?,?,?,?,?,?,?)',
                  (k['id'], icon, name, stars, must, days, srt, start))
    return {'ok': True}


@route('PUT', '/tasks/<id>', 'parent')
def h_task_edit(ctx):
    t = get_task(ctx.c, ctx.p['id'])
    icon, name, stars, must, days, start = task_input(ctx)
    first = ctx.c.execute('SELECT MIN(date) FROM checkins WHERE task_id=?', (t['id'],)).fetchone()[0]
    if first and start > first:
        err(f'这项任务在 {first} 已经有打卡记录，开始日期不能晚于这一天')
    ctx.c.execute('UPDATE tasks SET icon=?,name=?,stars=?,must=?,days=?,start_date=? WHERE id=?',
                  (icon, name, stars, must, days, start, t['id']))
    return {'ok': True}


@route('DELETE', '/tasks/<id>', 'parent')
def h_task_del(ctx):
    """删除任务：有历史记录的只是“结束”，回顾里还能看到；没有记录的直接删掉。"""
    c = ctx.c
    t = get_task(c, ctx.p['id'])
    td = today()
    if not c.execute('SELECT 1 FROM checkins WHERE task_id=?', (t['id'],)).fetchone():
        c.execute('DELETE FROM tasks WHERE id=?', (t['id'],))
        return {'ok': True}
    has_today = c.execute('SELECT 1 FROM checkins WHERE task_id=? AND date=?', (t['id'], ds(td))).fetchone()
    end = ds(td) if has_today else ds(plus(td, -1))
    c.execute('UPDATE tasks SET end_date=? WHERE id=?', (max(end, t['start_date']), t['id']))
    return {'ok': True}


@route('POST', '/tasks/<id>/move', 'parent')
def h_task_move(ctx):
    c = ctx.c
    t = get_task(c, ctx.p['id'])
    ids = [r[0] for r in c.execute('SELECT id FROM tasks WHERE kid_id=? AND end_date IS NULL ORDER BY sort,id',
                                   (t['kid_id'],))]
    i = ids.index(t['id'])
    j = i + (1 if ctx.int_('dir', 1) > 0 else -1)
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
    for n, tid in enumerate(ids):
        c.execute('UPDATE tasks SET sort=? WHERE id=?', (n, tid))
    return {'ok': True}


# ----- 奖励 / 兑换 / 星星
@route('GET', '/rewards', 'any')
def h_rewards(ctx):
    return {'rewards': [dict(r) for r in ctx.c.execute('SELECT * FROM rewards WHERE active=1 ORDER BY cost, id')]}


def reward_input(ctx):
    return ctx.str_('icon', 8) or '🎁', ctx.str_('name', 30, required=True), ctx.int_('cost', 10, 1, 100000)


@route('POST', '/rewards', 'parent')
def h_reward_add(ctx):
    ctx.c.execute('INSERT INTO rewards(icon,name,cost) VALUES(?,?,?)', reward_input(ctx))
    return {'ok': True}


@route('PUT', '/rewards/<id>', 'parent')
def h_reward_edit(ctx):
    ctx.c.execute('UPDATE rewards SET icon=?,name=?,cost=? WHERE id=?', (*reward_input(ctx), int(ctx.p['id'])))
    return {'ok': True}


@route('DELETE', '/rewards/<id>', 'parent')
def h_reward_del(ctx):
    ctx.c.execute('UPDATE rewards SET active=0 WHERE id=?', (int(ctx.p['id']),))
    return {'ok': True}


@route('POST', '/redeem', 'any')
def h_redeem(ctx):
    if ctx.sess['role'] != 'kid':
        err('请用孩子的身份兑换')
    c, kid = ctx.c, ctx.sess['kid_id']
    r = c.execute('SELECT * FROM rewards WHERE id=? AND active=1', (ctx.int_('reward_id'),)).fetchone()
    if not r:
        err('这个奖励已经下架了', 404)
    if balances(c, kid)[0] < r['cost']:
        err('星星还不够哦')
    rid = c.execute("INSERT INTO redemptions(kid_id,reward_id,icon,name,cost,status,date,created_at) "
                    "VALUES(?,?,?,?,?,'pending',?,?)",
                    (kid, r['id'], r['icon'], r['name'], r['cost'], ds(today()), stamp())).lastrowid
    add_ledger(c, kid, ds(today()), -r['cost'], 'redeem', rid, r['name'])
    return {'ok': True}


@route('GET', '/kids/<kid>/redemptions', 'any')
def h_redemptions(ctx):
    k = ctx.kid()
    return {'redemptions': [dict(r) for r in ctx.c.execute(
        'SELECT * FROM redemptions WHERE kid_id=? ORDER BY id DESC LIMIT 30', (k['id'],))]}


def decide_redemption(ctx, ok):
    c = ctx.c
    r = c.execute('SELECT * FROM redemptions WHERE id=?', (int(ctx.p['id']),)).fetchone()
    if not r:
        err('找不到这条兑换', 404)
    if r['status'] != 'pending':
        err('这条已经处理过了')
    c.execute('UPDATE redemptions SET status=?, decided_at=? WHERE id=?',
              ('approved' if ok else 'rejected', stamp(), r['id']))
    if not ok:
        add_ledger(c, r['kid_id'], ds(today()), r['cost'], 'refund', r['id'], r['name'])
    return {'ok': True}


@route('POST', '/redemptions/<id>/approve', 'parent')
def h_red_ok(ctx):
    return decide_redemption(ctx, True)


@route('POST', '/redemptions/<id>/reject', 'parent')
def h_red_no(ctx):
    return decide_redemption(ctx, False)


@route('POST', '/kids/<kid>/adjust', 'parent')
def h_adjust(ctx):
    k = ctx.kid()
    amount = ctx.int_('amount', 0, -10000, 10000)
    if amount < 0:
        amount = max(amount, -balances(ctx.c, k['id'])[0])
    if not amount:
        err('请输入要调整的星星数')
    add_ledger(ctx.c, k['id'], ds(today()), amount, 'adjust', note=ctx.str_('note', 50) or '家长调整')
    return {'amount': amount}


@route('GET', '/kids/<kid>/ledger', 'parent')
def h_ledger(ctx):
    k = ctx.kid()
    return {'ledger': [dict(r) for r in ctx.c.execute(
        'SELECT * FROM ledger WHERE kid_id=? ORDER BY id DESC LIMIT 50', (k['id'],))]}


# ----- 周 / 月回顾
@route('GET', '/kids/<kid>/recap', 'any')
def h_recap(ctx):
    k = ctx.kid()
    c, kid, td = ctx.c, k['id'], today()
    mode = 'month' if ctx.q.get('mode', ['week'])[0] == 'month' else 'week'
    off = ctx.int_('off', 0, -120, 0, src=ctx.q)
    tasks = kid_tasks(c, kid)
    kstart = kid_start(c, kid)
    p = period(mode, off, td)
    cur = summarize(c, kid, p['days'], td, kstart, tasks)
    pv = summarize(c, kid, period(mode, off - 1, td)['days'], td, kstart, tasks)
    must, opt = [], []
    for t in display_order(tasks):
        x = cur['per'].get(t['id'])
        if not x:
            continue
        item = {'icon': t['icon'], 'name': t['name'], 'ok': x['ok'], 'total': x['total']}
        if t['must'] and x['total']:
            must.append(item)
        elif not t['must'] and x['ok']:
            opt.append(item)
    must.sort(key=lambda x: -x['ok'] / x['total'])
    opt.sort(key=lambda x: -x['ok'])
    note = c.execute('SELECT text FROM notes WHERE kid_id=? AND pkey=?', (kid, p['key'])).fetchone()
    days = cur.pop('stats')
    cur.pop('per')
    return {'period': {'mode': mode, 'off': off, 'key': p['key'], 'label': p['label'], 'range': p['range'],
                       'lead': p['days'][0].weekday(), 'can_prev': ds(p['days'][0]) > kstart, 'can_next': off < 0},
            'days': days, 'cur': cur,
            'prev': {k2: pv[k2] for k2 in ('days', 'rate', 'stars', 'full', 'rej')},
            'must': must, 'opt': opt, 'note': note[0] if note else ''}


@route('PUT', '/kids/<kid>/notes', 'parent')
def h_note(ctx):
    k = ctx.kid()
    key = ctx.str_('key', 20)
    if not re.fullmatch(r'[wm]\d{4}-\d{2}-\d{2}', key):
        err('参数不对')
    ctx.c.execute('INSERT INTO notes VALUES(?,?,?,?) ON CONFLICT(kid_id,pkey) DO UPDATE SET text=excluded.text, '
                  'updated_at=excluded.updated_at', (k['id'], key, ctx.str_('text', 500), stamp()))
    return {'ok': True}


# ----- 家长设置
@route('GET', '/settings', 'parent')
def h_settings(ctx):
    return {'settings': settings_public(ctx.c), 'kids': list_kids(ctx.c)}


@route('PUT', '/settings', 'parent')
def h_settings_save(ctx):
    for k in DEFAULT_SETTINGS:
        if k in ctx.b:
            set_setting(ctx.c, k, ctx.int_(k, 0, 0, 1000))
    return {'ok': True}


@route('POST', '/password', 'parent')
def h_password(ctx):
    LOGIN_LIMIT.check(ctx.ip)
    if not check_secret(str(ctx.b.get('old') or ''), get_setting(ctx.c, 'parent_hash')):
        LOGIN_LIMIT.fail(ctx.ip)
        err('原密码不对')
    new = str(ctx.b.get('new') or '')
    if len(new) < 6:
        err('新密码至少 6 位')
    set_setting(ctx.c, 'parent_hash', hash_secret(new))
    ctx.c.execute("DELETE FROM sessions WHERE role='parent' AND token!=?", (ctx.sid,))
    return {'ok': True}


@route('POST', '/kids', 'parent')
def h_kid_add(ctx):
    src = str(ctx.b.get('tasks') or 'default')
    if not re.fullmatch(r'default|none|copy:\d+', src):
        err('参数不对')
    kid = create_kid(ctx.c, ctx.str_('name', 12, required=True), ctx.str_('avatar', 8) or '🐼', src)
    return {'id': kid}


@route('PUT', '/kids/<kid>', 'parent')
def h_kid_edit(ctx):
    k = ctx.kid()
    ctx.c.execute('UPDATE kids SET name=?, avatar=? WHERE id=?',
                  (ctx.str_('name', 12, required=True), ctx.str_('avatar', 8) or k['avatar'], k['id']))
    if 'pin' in ctx.b and ctx.b['pin'] is not None:
        pin = str(ctx.b['pin']).strip()
        if pin and not re.fullmatch(r'\d{4,6}', pin):
            err('孩子密码请用 4~6 位数字')
        ctx.c.execute('UPDATE kids SET pin_hash=? WHERE id=?', (hash_secret(pin) if pin else None, k['id']))
    return {'ok': True}


@route('DELETE', '/kids/<kid>', 'parent')
def h_kid_del(ctx):
    k = ctx.kid()
    if ctx.c.execute('SELECT COUNT(*) FROM kids WHERE active=1').fetchone()[0] <= 1:
        err('至少要保留一个孩子')
    ctx.c.execute('UPDATE kids SET active=0 WHERE id=?', (k['id'],))
    ctx.c.execute('DELETE FROM sessions WHERE kid_id=?', (k['id'],))
    return {'ok': True}


@route('POST', '/devices/clear', 'parent')
def h_devices_clear(ctx):
    ctx.c.execute('DELETE FROM devices')
    ctx.c.execute('DELETE FROM sessions WHERE token!=?', (ctx.sid,))
    ctx.device = None
    ctx.trust_device()
    return {'ok': True}


@route('GET', '/export', 'parent')
def h_export(ctx):
    out = {'exported_at': stamp()}
    for tbl in ('kids', 'tasks', 'checkins', 'ledger', 'rewards', 'redemptions', 'notes'):
        out[tbl] = [{k: v for k, v in dict(r).items() if k != 'pin_hash'} for r in ctx.c.execute(f'SELECT * FROM {tbl}')]
    return out


# ---------------------------------------------------------------- HTTP
MIME = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
        '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png',
        '.webmanifest': 'application/manifest+json', '.ico': 'image/x-icon', '.json': 'application/json'}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    server_version = 'StarCheckin/1.0'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        if os.environ.get('ACCESS_LOG') == '1':
            super().log_message(fmt, *args)

    def client_ip(self):
        if TRUST_PROXY:
            fwd = self.headers.get('X-Forwarded-For')
            if fwd:
                return fwd.split(',')[0].strip()
        return self.client_address[0]

    def is_https(self):
        return TRUST_PROXY and self.headers.get('X-Forwarded-Proto', '') == 'https'

    def common_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', CSP)

    def send_json(self, status, obj, cookies=()):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        for ck in cookies:
            self.send_header('Set-Cookie', ck)
        self.common_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self): self.dispatch('GET')
    def do_POST(self): self.dispatch('POST')
    def do_PUT(self): self.dispatch('PUT')
    def do_DELETE(self): self.dispatch('DELETE')

    def dispatch(self, method):
        u = urlparse(self.path)
        if u.path.startswith('/api/'):
            return self.api(method, u)
        if method != 'GET':
            return self.send_json(405, {'error': '不支持'})
        self.static(u.path)

    def api(self, method, u):
        path = u.path[4:]
        for m, rx, auth, fn in ROUTES:
            mt = rx.match(path)
            if mt and m == method:
                break
        else:
            return self.send_json(404, {'error': '接口不存在'})
        length = int(self.headers.get('Content-Length') or 0)
        if length > 100_000:
            return self.send_json(413, {'error': '内容太长'})
        raw = self.rfile.read(length) if length else b''
        if method != 'GET' and not self.headers.get('Content-Type', '').startswith('application/json'):
            return self.send_json(415, {'error': '需要 JSON'})   # 配合 SameSite cookie 防 CSRF
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            return self.send_json(400, {'error': '请求格式不对'})
        conn = connect()
        ctx = None
        try:
            ctx = Ctx(self, conn, body if isinstance(body, dict) else {}, parse_qs(u.query), mt.groupdict())
            if auth and not ctx.sess:
                raise ApiError(401, '请先登录')
            if auth == 'parent' and ctx.sess['role'] != 'parent':
                raise ApiError(403, '需要家长权限')
            if method == 'GET':
                res = fn(ctx)
            else:
                with WRITE_LOCK:
                    res = fn(ctx)
                    conn.commit()
            self.send_json(200, res if res is not None else {'ok': True}, ctx.cookies)
        except ApiError as e:
            conn.rollback()
            self.send_json(e.status, {'error': e.msg}, ctx.cookies if ctx else ())
        except Exception:
            conn.rollback()
            traceback.print_exc()
            self.send_json(500, {'error': '服务器出错了'})
        finally:
            conn.close()

    def static(self, path):
        if path in ('', '/'):
            path = '/index.html'
        f = (PUBLIC / path.lstrip('/')).resolve()
        if PUBLIC not in f.parents or not f.is_file():
            if '.' in path.rsplit('/', 1)[-1]:
                return self.send_json(404, {'error': 'not found'})
            f = PUBLIC / 'index.html'
        data = f.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', MIME.get(f.suffix, 'application/octet-stream'))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        self.common_headers()
        self.end_headers()
        self.wfile.write(data)


def backup(target):
    src = connect()
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    print(f'已备份到 {target}', flush=True)


BACKUP_KEEP = int(os.environ.get('BACKUP_KEEP_DAYS', '14'))


def auto_backup_loop():
    """每天在 DATA_DIR/backups 里做一份一致的数据库热备份，保留最近 BACKUP_KEEP 份。"""
    bdir = DATA_DIR / 'backups'
    while True:
        try:
            bdir.mkdir(exist_ok=True)
            target = bdir / f'checkin-{ds(today())}.db'
            if not target.exists():
                tmp = target.with_suffix('.tmp')
                backup(tmp)
                tmp.replace(target)
                for old in sorted(bdir.glob('checkin-*.db'))[:-BACKUP_KEEP]:
                    old.unlink()
        except Exception:
            traceback.print_exc()
        time.sleep(3600)


def reset_password(pw):
    if len(pw) < 6:
        sys.exit('家长密码至少 6 位')
    c = connect()
    with c:
        set_setting(c, 'parent_hash', hash_secret(pw))
        c.execute("DELETE FROM sessions WHERE role='parent'")
    c.close()
    print('家长密码已重置，所有家长登录已退出', flush=True)


def main():
    init_db()
    if len(sys.argv) >= 3 and sys.argv[1] == 'backup':
        return backup(sys.argv[2])
    if len(sys.argv) >= 3 and sys.argv[1] == 'reset-password':
        return reset_password(sys.argv[2])
    if BACKUP_KEEP > 0:
        threading.Thread(target=auto_backup_loop, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print(f'星星打卡已启动：http://{HOST}:{PORT}  数据：{DB_PATH}  时区：{TZ}', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
