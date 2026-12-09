"""API 冒烟测试。

    python3 tests/smoke_test.py                       # 自动用临时目录启动一个全新的服务来测试
    python3 tests/smoke_test.py http://127.0.0.1:8765 # 测试已在运行的服务（必须是全新的空数据库）
"""
import atexit
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar



def start_server():
    with socket.socket() as sk:
        sk.bind(('127.0.0.1', 0))
        port = sk.getsockname()[1]
    tmp = tempfile.TemporaryDirectory()
    app = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'server', 'app.py')
    env = dict(os.environ, DATA_DIR=tmp.name, HOST='127.0.0.1', PORT=str(port), BACKUP_KEEP_DAYS='0')
    proc = subprocess.Popen([sys.executable, app], env=env)
    atexit.register(tmp.cleanup)
    atexit.register(proc.wait)
    atexit.register(proc.terminate)
    url = f'http://127.0.0.1:{port}'
    for _ in range(50):
        try:
            urllib.request.urlopen(url + '/api/health')
            return url
        except OSError:
            time.sleep(0.1)
    sys.exit('服务没有启动成功')


BASE = (sys.argv[1] if len(sys.argv) > 1 else start_server()) + '/api'


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(self, method, path, body=None, expect=200):
        data = json.dumps(body if body is not None else {}).encode() if method != 'GET' else None
        req = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={'Content-Type': 'application/json'} if data else {})
        try:
            r = self.op.open(req)
            status, out = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            status, out = e.code, json.loads(e.read())
        assert status == expect, f'{method} {path} -> {status} {out} (expected {expect})'
        return out


def check(cond, msg):
    assert cond, msg
    print('  ✓', msg)


parent, kid, stranger = Client(), Client(), Client()

st = parent.call('GET', '/state')
check(st['setup_needed'], '首次启动需要初始化')
parent.call('POST', '/setup', {'password': '123', 'kid_name': '乐乐'}, expect=400)
parent.call('POST', '/setup', {'password': 'secret123', 'kid_name': '乐乐', 'avatar': '🐯'})
st = parent.call('GET', '/state')
check(st['me']['role'] == 'parent' and len(st['kids']) == 1, '初始化后家长已登录')
kid_id = st['kids'][0]['id']
check(stranger.call('GET', '/state')['kids'] == [], '未授权设备看不到孩子列表')
stranger.call('POST', '/login/kid', {'kid_id': kid_id}, expect=403)
stranger.call('POST', '/login/parent', {'password': 'wrong'}, expect=400)

# 让孩子的设备先被家长授权，再切换到孩子
kid.call('POST', '/login/parent', {'password': 'secret123'})
kid.call('POST', '/logout')
kid.call('POST', '/login/kid', {'kid_id': kid_id})
check(kid.call('GET', '/state')['me']['role'] == 'kid', '授权设备上孩子可以登录')
kid.call('GET', '/pending', expect=403)
kid.call('POST', '/checkins/1/approve', expect=403)

home = kid.call('GET', f'/kids/{kid_id}/home')
tasks = home['tasks']
check(len(tasks) == 19, '默认 19 个任务（纸质表）')
must = [t for t in tasks if t['must']]
opt = [t for t in tasks if not t['must']]
check(len(must) == 5, '5 个必做')

for t in must:
    kid.call('POST', '/checkins', {'task_id': t['id'], 'note': '做完了'})
kid.call('POST', '/checkins', {'task_id': must[0]['id']}, expect=400)
kid.call('POST', '/checkins', {'task_id': opt[0]['id']})

pend = parent.call('GET', f'/pending?kid={kid_id}')
check(pend['count'] == 6, '家长看到 6 条待审核')
check(kid.call('GET', f'/kids/{kid_id}/home')['balance'] == 0, '审核前没有星星')

byname = {p['name']: p for p in pend['checkins']}
# 退回一个必做，通过其余
parent.call('POST', f"/checkins/{byname[must[0]['name']]['id']}/reject", {'reason': '字太潦草'})
total = 0
for t in must[1:] + opt[:1]:
    r = parent.call('POST', f"/checkins/{byname[t['name']]['id']}/approve")
    total += r['stars']
    check(not r['bonuses'], f"通过「{t['name']}」+{r['stars']}，还没全勤")
h = kid.call('GET', f'/kids/{kid_id}/home')
check(h['balance'] == total, f'余额 = {total}')
rej = [t for t in h['tasks'] if t['status'] == 'rejected'][0]
check(rej['reason'] == '字太潦草', '孩子看到退回原因')

kid.call('POST', '/checkins', {'task_id': must[0]['id'], 'note': '重写了'})
cid = [c for c in parent.call('GET', '/pending')['checkins'] if c['name'] == must[0]['name']][0]['id']
r = parent.call('POST', f'/checkins/{cid}/approve')
check(any(b['kind'] == 'full' for b in r['bonuses']), '必做全部通过 → 全勤奖')
total += r['stars'] + 5
check(kid.call('GET', f'/kids/{kid_id}/home')['balance'] == total, f'余额含全勤奖 = {total}')

# 撤销一条已通过的必做 → 扣回星星和全勤奖
parent.call('POST', f'/checkins/{cid}/reject', {'reason': '检查发现没做完'})
total -= must[0]['stars'] + 5
check(kid.call('GET', f'/kids/{kid_id}/home')['balance'] == total, '撤销后扣回星星和全勤奖')

# 家长在打卡表直接确认（纸质表打勾）
r = parent.call('POST', f'/kids/{kid_id}/mark', {'task_id': must[0]['id'], 'date': h['today']})
check(any(b['kind'] == 'full' for b in r['bonuses']), '家长代记后重新全勤')
total += must[0]['stars'] + 5
parent.call('POST', f'/kids/{kid_id}/mark', {'task_id': opt[1]['id'], 'date': '2099-01-01'}, expect=400)

grid = kid.call('GET', f'/kids/{kid_id}/grid')
today_i = [i for i, d in enumerate(grid['days']) if d['today']][0]
check(grid['tasks'][0]['cells'][today_i]['st'] == 'approved', '打卡表里今天的格子是已通过')
check(grid['days'][today_i]['stars'] == total, '打卡表当天星星合计正确')

# 兑换
rw = sorted(kid.call('GET', '/rewards')['rewards'], key=lambda x: x['cost'])
kid.call('POST', '/redeem', {'reward_id': rw[-1]['id']}, expect=400)
kid.call('POST', '/redeem', {'reward_id': rw[0]['id']})
check(kid.call('GET', f'/kids/{kid_id}/home')['balance'] == total - rw[0]['cost'], '兑换先扣星星')
red = parent.call('GET', '/pending')['redemptions'][0]
parent.call('POST', f"/redemptions/{red['id']}/reject")
check(kid.call('GET', f'/kids/{kid_id}/home')['balance'] == total, '家长拒绝后星星退回')

# 任务设置
parent.call('POST', f'/kids/{kid_id}/tasks', {'icon': '🎹', 'name': '练琴', 'stars': 4, 'must': True, 'days': 0b0011111})
tl = parent.call('GET', f'/kids/{kid_id}/tasks')['tasks']
piano = [t for t in tl if t['name'] == '练琴'][0]
check(piano['days'] == 31 and piano['must'] == 1, '新增任务：只在周一到周五')
parent.call('PUT', f"/tasks/{piano['id']}", {**piano, 'name': '练琴 30 分钟'})
parent.call('DELETE', f"/tasks/{piano['id']}")
check(all(t['name'] != '练琴 30 分钟' for t in parent.call('GET', f'/kids/{kid_id}/tasks')['tasks']), '删除任务')
parent.call('DELETE', f"/tasks/{opt[0]['id']}")
g2 = parent.call('GET', f'/kids/{kid_id}/grid')
check(any(t['id'] == opt[0]['id'] for t in g2['tasks']), '有记录的任务删除后历史仍在打卡表里')

rc = kid.call('GET', f'/kids/{kid_id}/recap?mode=week')
check(rc['cur']['stars'] == total and rc['cur']['rej'] == 2, f"周回顾：星星 {rc['cur']['stars']}，退回 {rc['cur']['rej']} 次")
parent.call('PUT', f'/kids/{kid_id}/notes', {'key': rc['period']['key'], 'text': '这周很棒'})
check(kid.call('GET', f'/kids/{kid_id}/recap?mode=week')['note'] == '这周很棒', '家长寄语')
check(kid.call('GET', f'/kids/{kid_id}/recap?mode=month')['period']['mode'] == 'month', '月回顾')

# 孩子密码 & 第二个孩子
parent.call('PUT', f'/kids/{kid_id}', {'name': '乐乐', 'avatar': '🐯', 'pin': '1234'})
kid.call('POST', '/logout')
kid.call('POST', '/login/kid', {'kid_id': kid_id, 'pin': '0000'}, expect=400)
kid.call('POST', '/login/kid', {'kid_id': kid_id, 'pin': '1234'})
k2 = parent.call('POST', '/kids', {'name': '小米', 'avatar': '🐼', 'tasks': f'copy:{kid_id}'})['id']
kid.call('GET', f'/kids/{k2}/home', expect=403)
check(parent.call('GET', f'/kids/{k2}/home')['tasks'], '第二个孩子复制了任务')
parent.call('POST', f'/kids/{kid_id}/adjust', {'amount': -100000}, expect=400)
a = parent.call('POST', f'/kids/{kid_id}/adjust', {'amount': -5, 'note': '扣分'})
check(a['amount'] == -5, '手动扣星星')
check(len(parent.call('GET', '/export')['checkins']) == 6, '导出备份')
print('\n全部通过 ✅')
