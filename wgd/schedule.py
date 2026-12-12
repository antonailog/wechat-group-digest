"""定时出报：launchd 每 10 分钟叫它一次（Mac 从睡眠醒来也会马上叫一次），它按配置里的时区和出报时刻看今天这期出了没有，没出就跑一期（wgd run），跑完在浏览器打开三栏页（本机阅读网站开着就打开网站上的这一期）。

每天一期，期号是「年月日」，覆盖前一天出报时刻到当天出报时刻（时刻在配置 [schedule] 的 run_at）。出报时刻要比想看的时间早四五十分钟，跑完才赶得上。
- 只补最近一期：睡了几天，醒来也只出最近的那期；第一期从配置里的 start 开始算（不满一天也行），start 之前的不出。
- 刚从睡眠醒来不满 10 分钟先等着，让微信把睡着时的消息同步完再导出。
- TraceMemo 连不上（微信或 TraceMemo 没开）就这次不跑，不算次数，10 分钟后再看。
- 每期最多试 4 次，失败后隔 30 分钟、2 小时、6 小时再试；都失败弹系统通知，看日志和 run.json。
- 跑的时候用 caffeinate 拦住空闲睡眠；合上盖子照样会睡，醒来接着跑。

手动看一次：wgd schedule check；装定时任务：wgd schedule install
"""
import os
import re
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta

from wgd.common import BJ, CFG, DATA, ISSUES, Issue, module_cmd, read_json, tm_online, write_json

STATE = DATA / 'schedule-state.json'
WAIT = [0, 1800, 7200, 21600]   # 第 n 次失败后，隔多少秒再试；次数用完就不再试
BUSY = 75                       # wgd run 发现同一期已经有人在跑时的退出码，不算一次失败
T = CFG['schedule']
RUN_AT = tuple(int(x) for x in T['run_at'].split(':'))
FROM = datetime.strptime(T['start'], '%Y-%m-%d %H:%M').replace(tzinfo=BJ)


def log(*a):
    print(datetime.now(BJ).strftime('%m-%d %H:%M:%S'), *a, flush=True)


def due(now):
    """最近一个已经到点的出报时刻 → [(期号, 开始, 结束)]；还没到 start 之后的第一个出报时刻就是空的。"""
    t = datetime(now.year, now.month, now.day, *RUN_AT, tzinfo=BJ)
    if t > now:
        t -= timedelta(days=1)
    if t <= FROM:
        return []
    return [(f'{t:%Y%m%d}', max(t - timedelta(days=1), FROM), t)]


def done(name, start):
    """这一期跑完了：run.json 写了 finished。时间窗不用对得上：你手动出过今天这期（wgd run），定时任务就不再出一遍。"""
    f = ISSUES / name / 'run.json'
    r = read_json(f, {}) if f.exists() else {}
    return 'finished' in r


def notify(text):
    subprocess.run(['osascript', '-e', f'display notification "{text}" with title "群聊简报"'])


def main():
    now = datetime.now(BJ)
    todo = [e for e in due(now) if not done(e[0], e[1])]
    state = read_json(STATE, {})
    tries = lambda e: state.get(f'{e[1]:%Y-%m-%d %H:%M}', {'tries': 0, 'last': 0})   # 按开始时间记
    todo = [e for e in todo if tries(e)['tries'] < len(WAIT) and time.time() - tries(e)['last'] >= WAIT[tries(e)['tries']]]
    if not todo:
        return
    if not tm_online():
        log('要出', [e[0] for e in todo], '但 TraceMemo 连不上，10 分钟后再看')
        return
    m = re.search(r'sec = (\d+)', subprocess.run(['sysctl', '-n', 'kern.waketime'], capture_output=True, text=True).stdout)
    wait = 600 - (time.time() - int(m.group(1))) if m else 0
    if wait > 0:
        log(f'刚醒 {600 - wait:.0f} 秒，等 {wait:.0f} 秒让微信同步消息')
        time.sleep(wait)
    subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())])
    opened = None
    for name, start, end in todo:
        key = f'{start:%Y-%m-%d %H:%M}'
        st = state.setdefault(key, {'issue': name, 'tries': 0, 'last': 0})
        log(f'开跑 {name}（第 {st["tries"] + 1} 次）{start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}')
        cmd, env = module_cmd('wgd.pipeline.run', name, f'{start:%Y-%m-%d %H:%M}', f'{end:%Y-%m-%d %H:%M}')
        r = subprocess.run(cmd, env=env)
        if r.returncode == BUSY:
            log(f'{name} 已经有人在跑（手动跑的？），这次不算')
            continue
        st['tries'] += 1
        st['last'] = time.time()
        write_json(STATE, state)
        if r.returncode == 0 and done(name, start):
            log(f'{name} 完成')
            opened = Issue(name).root / 'reader.html'
        else:
            log(f'{name} 失败，退出码 {r.returncode}')
            if st['tries'] >= len(WAIT):
                notify(f'{name} 试了 {len(WAIT)} 次都没跑成，看 {ISSUES}/{name}/run.json')
    if opened:
        subprocess.run(['open', site_url(opened.parent.name) or str(opened)])


def site_url(name):
    """本机阅读网站（wgd serve）开着就给这一期的网址，没开给 None。"""
    url = f"http://127.0.0.1:{CFG.get('web', {}).get('port', 4360)}/"
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + 'api/issues', timeout=3).close()   # 本机地址不走代理
    except OSError:
        return None
    return url + f'issues/{name}/'


if __name__ == '__main__':
    main()
