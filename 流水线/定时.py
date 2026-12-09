"""定时出早报、晚报：launchd 每 10 分钟叫它一次（Mac 从睡眠醒来也会马上叫一次），它按配置里的时区和时刻看该出的期出了没有，没出就跑 跑一期，跑完在浏览器打开三栏页（本机阅读网站开着就打开网站上的这一期）。

早报 <年月日>早：前一天晚报时刻到当天早报时刻；晚报 <年月日>晚：当天早报时刻到晚报时刻（时刻在配置 [时间] 里）。
- 只补最近两期：睡了一整天，醒来也只补最近的一期早报和一期晚报；配置里「起始」之前的不补。
- 刚从睡眠醒来不满 10 分钟先等着，让微信把睡着时的消息同步完再导出。
- TraceMemo 连不上（微信或 TraceMemo 没开）就这次不跑，不算次数，10 分钟后再看。
- 每期最多试 4 次，失败后隔 30 分钟、2 小时、6 小时再试；都失败弹系统通知，看日志和 运行记录.json。
- 跑的时候用 caffeinate 拦住空闲睡眠；合上盖子照样会睡，醒来接着跑。

手动看一次：python3 -I 流水线/定时.py；装定时任务：python3 -I 定时/安装定时任务.py
"""
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import BJ, CFG, tm_在线, 写, 数据, 期, 根, 读  # noqa: E402

STATE = 数据 / '定时状态.json'
WAIT = [0, 1800, 7200, 21600]   # 第 n 次失败后，隔多少秒再试；次数用完就不再试
BUSY = 75                       # 跑一期 发现同一期已经有人在跑时的退出码，不算一次失败
T = CFG['时间']
早, 晚 = (tuple(int(x) for x in T[k].split(':')) for k in ('早报', '晚报'))
FROM = datetime.strptime(T['起始'], '%Y-%m-%d %H:%M').replace(tzinfo=BJ)


def log(*a):
    print(datetime.now(BJ).strftime('%m-%d %H:%M:%S'), *a, flush=True)


def due(now):
    """最近两个已经到点的出报时刻 → [(期号, 开始, 结束)]，早的在前。"""
    ts = [datetime(d.year, d.month, d.day, *hm, tzinfo=BJ) for d in (now - timedelta(days=1), now) for hm in (早, 晚)]
    ts = [t for t in ts if FROM <= t <= now][-2:]
    out = []
    for t in ts:
        if (t.hour, t.minute) == 早:
            out.append((f'{t:%Y%m%d}早', (t - timedelta(days=1)).replace(hour=晚[0], minute=晚[1]), t))
        else:
            out.append((f'{t:%Y%m%d}晚', t.replace(hour=早[0], minute=早[1]), t))
    return out


def done(name, start):
    """这一期跑完了：运行记录写了「结束」，并且时间窗对得上。"""
    f = 数据 / '期' / name / '运行记录.json'
    r = 读(f, {}) if f.exists() else {}
    return '结束' in r and r.get('时间窗', [''])[0] == f'{start:%Y-%m-%d %H:%M}'


def notify(text):
    subprocess.run(['osascript', '-e', f'display notification "{text}" with title "群聊简报"'])


def main():
    now = datetime.now(BJ)
    todo = [e for e in due(now) if not done(e[0], e[1])]
    state = 读(STATE, {})
    tries = lambda e: state.get(f'{e[1]:%Y-%m-%d %H:%M}', {'次数': 0, '上次': 0})   # 按开始时间记
    todo = [e for e in todo if tries(e)['次数'] < len(WAIT) and time.time() - tries(e)['上次'] >= WAIT[tries(e)['次数']]]
    if not todo:
        return
    if not tm_在线():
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
        st = state.setdefault(key, {'期号': name, '次数': 0, '上次': 0})
        log(f'开跑 {name}（第 {st["次数"] + 1} 次）{start:%Y-%m-%d %H:%M} → {end:%Y-%m-%d %H:%M}')
        r = subprocess.run([sys.executable, '-I', str(根 / '流水线/跑一期.py'), name, f'{start:%Y-%m-%d %H:%M}', f'{end:%Y-%m-%d %H:%M}'], cwd=根)
        if r.returncode == BUSY:
            log(f'{name} 已经有人在跑（手动跑的？），这次不算')
            continue
        st['次数'] += 1
        st['上次'] = time.time()
        写(STATE, state)
        if r.returncode == 0 and done(name, start):
            log(f'{name} 完成')
            opened = 期(name).根 / '三栏阅读.html'
        else:
            log(f'{name} 失败，退出码 {r.returncode}')
            if st['次数'] >= len(WAIT):
                notify(f'{name} 试了 {len(WAIT)} 次都没跑成，看 {数据}/期/{name}/运行记录.json')
    if opened:
        subprocess.run(['open', 网页(opened.parent.name) or str(opened)])


def 网页(name):
    """本机阅读网站（页面/服务.py）开着就给这一期的网址，没开给 None。"""
    url = f'http://127.0.0.1:{CFG.get("网页", {}).get("端口", 4360)}/'
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + 'api/' + urllib.parse.quote('期'), timeout=3).close()   # 本机地址不走代理
    except OSError:
        return None
    return url + urllib.parse.quote(f'期/{name}/')


if __name__ == '__main__':
    main()
