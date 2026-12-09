"""总入口：一条命令跑完一期——导出 → 下载头像 → 图片抽字 → 预处理 → 切段 → 分段整理 → 合并 → 联网核对 → 组装 → 写稿 → 今日交流 → 三栏页。

用法：python3 -I 流水线/跑一期.py <期号> '<开始>' '<结束>' [海报]
例子：python3 -I 流水线/跑一期.py 20261208晚 '2026-12-08 08:00' '2026-12-08 21:00'
时间按配置里的时区；期号建议用「年月日 + 早/晚」，定时任务就是这样起名的。
产出：<数据目录>/期/<期号>/三栏阅读.html、今日交流.js、运行记录.json；最后加「海报」时多出 海报.html、海报-手机.html（截图或打印成图）。

已经做完的步骤自动跳过，中途断了重跑同一条命令就接着往下走：导出看 原始消息/窗口.json 在不在；
分段整理、合并、核对、写稿各自记着输入的哈希，输入没变才跳过，上游重做了下游会跟着重做；图片抽字、今日交流只补没做完的。
要整期重来，删掉这一期的文件夹再跑。下载头像、联网核对、今日交流是附带的，出错了记下来接着往下走。
同一期号用过别的时间窗时拒绝跑（免得拿旧导出出新一期）；同一期同时只许一份在跑（退出码 75 = 已经有一份在跑）。
"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import 写, 期, 根, 自检, 读  # noqa: E402

if len(sys.argv) not in (4, 5) or sys.argv[4:] not in ([], ['海报']):
    sys.exit(__doc__)
DAY = sys.argv[1]
try:
    START, END = (datetime.strptime(x, '%Y-%m-%d %H:%M').strftime('%Y-%m-%d %H:%M') for x in sys.argv[2:4])   # 规范成两位数的写法再比
except ValueError:
    sys.exit('时间格式要写成 2026-12-08 08:00')
POSTER = sys.argv[4:] == ['海报']
P = 期(DAY)
wf = P.原始 / '窗口.json'
if wf.exists() and (读(wf)['start'], 读(wf)['end']) != (START, END):
    sys.exit(f'期号 {DAY} 已经按 {读(wf)["start"]} ~ {读(wf)["end"]} 导出过，和这次的时间窗不一样。换个期号，或者删掉 {P.根} 再跑')
if 问题 := 自检(需要tracememo=not wf.exists()):
    sys.exit('开跑前自检没过：\n- ' + '\n- '.join(问题))
LOCK = open(P.根 / '.running', 'w')
for 次 in range(4):   # 本机阅读网站看「在跑没有」时会瞬间拿一下共享锁，撞上了就过一会儿再试
    try:
        fcntl.flock(LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if 次 == 3:
            print(f'{DAY} 已经有一份在跑，这次不跑')
            sys.exit(75)
        time.sleep(0.5)
LOGF = P.根 / '运行记录.json'
log = {'期号': DAY, '时间窗': [START, END], '开始': time.strftime('%Y-%m-%d %H:%M:%S'), '步骤': []}


def stop(p):
    """结束这一步和它起的子进程（agy、claude）：先 SIGTERM，10 秒还不退就 SIGKILL。"""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
            p.wait(timeout=10)
            return
        except (ProcessLookupError, subprocess.TimeoutExpired):
            continue


def step(name, script, *args, done=None, limit=3600, optional=False):
    """done：产出文件，存在就跳过。limit：超过这么多秒算失败。optional：附带的步骤，失败了记下来接着往下走；其余失败就停。"""
    if done is not None and done.exists():
        log['步骤'].append({'步骤': name, '结果': '跳过（已有产出）'})
        print(f'· {name}：已有产出，跳过', flush=True)
        return
    print(f'▶ {name}', flush=True)
    t = time.time()
    p = subprocess.Popen([sys.executable, '-I', str(根 / script), DAY, *args], cwd=根, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=limit)
        code = p.returncode
    except subprocess.TimeoutExpired:
        stop(p)
        out, code = f'超过 {limit} 秒，停掉', 124
    except BaseException:   # Ctrl+C 之类：别把子进程留在后台接着写文件
        stop(p)
        raise
    sec = round(time.time() - t)
    tail = (out or '').strip().splitlines()[-6:]
    log['步骤'].append({'步骤': name, '结果': '成功' if code == 0 else f'失败（退出码 {code}）' + ('，跳过接着跑' if optional else ''), '秒': sec, '输出末尾': tail})
    写(LOGF, log)
    print(f'  {sec} 秒｜' + (' / '.join(tail[-2:]) if tail else ''), flush=True)
    if code != 0 and not optional:
        sys.exit(f'✗ {name} 失败，停下。看 {LOGF}')


step('导出原始消息', '流水线/导出原始消息.py', START, END, done=wf)
step('下载头像', '流水线/头像.py', limit=900, optional=True)
step('图片抽字', '流水线/图片抽字.py')
step('预处理', '流水线/预处理.py')
step('切段', '流水线/分段.py')
step('分段整理', '流水线/分段整理.py', limit=4500)
step('合并', '流水线/合并.py', limit=4500)
step('联网核对', '流水线/核对.py', limit=5400, optional=True)
step('组装写稿输入', '流水线/组装写稿输入.py')
step('写稿', '流水线/写稿.py', limit=9000)
step('今日交流', '流水线/今日交流.py', limit=3600, optional=True)
step('三栏页' + ('和海报' if POSTER else ''), '页面/生成页面.py', *(['海报'] if POSTER else []), limit=300)

res = 读(P.中间 / '写稿结果.json')
log['结束'] = time.strftime('%Y-%m-%d %H:%M:%S')
log['结果'] = {'条数': len(res['items']), '完整': sum(c.get('depth') == 'full' for c in res['items']), '短条目': sum(c.get('depth') == 'brief' for c in res['items']),
               '必看': sum(bool(c.get('urgent')) for c in res['items']), '写稿漏条': res.get('missing'),
               '退回后仍不合格': len(res.get('problems_left') or {}), '导读问题': res.get('editor_note_problems')}
写(LOGF, log)
print('✓ 完成', json.dumps(log['结果'], ensure_ascii=False), '\n  ', P.根 / '三栏阅读.html')
