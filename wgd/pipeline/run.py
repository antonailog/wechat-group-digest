"""总入口：一条命令跑完一期——导出 → 下载头像 → 图片抽字 → 预处理 → 切段 → 分段整理 → 合并 → 联网核对 → 组装材料 → 选编 → 成稿 → 今日交流 → 三栏页。

用法：wgd run <期号> '<开始>' '<结束>'
例子：wgd run 20261212 '2026-12-11 07:00' '2026-12-12 07:00'
时间按配置里的时区；期号用出报那天的「年月日」，定时任务就是这样起名的。
产出：<数据目录>/issues/<期号>/reader.html、talk.js、run.json。

已经做完的步骤自动跳过，中途断了重跑同一条命令就接着往下走：导出看 raw/window.json 在不在；
分段整理、合并、核对、选编、成稿各自记着输入的哈希，输入没变才跳过，上游重做了下游会跟着重做；图片抽字、今日交流只补没做完的。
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

from wgd.common import Issue, module_cmd, preflight, read_json, write_json

BLOCKS = ('leads', 'calendar', 'threads', 'notes', 'news')
# (显示的步骤名, 模块, 最多跑多少秒, 是不是附带的)。附带的步骤失败了记下来接着往下走，其余失败就停
STEPS = [('导出原始消息', 'export', 3600, False), ('下载头像', 'avatars', 900, True), ('图片抽字', 'ocr', 3600, False), ('预处理', 'preprocess', 3600, False),
         ('切段', 'segment', 3600, False), ('分段整理', 'extract', 4500, False), ('合并', 'merge', 4500, False), ('联网核对', 'verify', 5400, True),
         ('组装材料', 'materials', 3600, False), ('选编', 'curate', 3600, False), ('成稿', 'write', 5400, False), ('今日交流', 'talk', 3600, True)]


def stop(p):
    """结束这一步和它起的子进程（agy、claude）：先 SIGTERM，10 秒还不退就 SIGKILL。"""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
            p.wait(timeout=10)
            return
        except (ProcessLookupError, subprocess.TimeoutExpired):
            continue


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__)
    day = argv[0]
    try:
        start, end = (datetime.strptime(x, '%Y-%m-%d %H:%M').strftime('%Y-%m-%d %H:%M') for x in argv[1:3])   # 规范成两位数的写法再比
    except ValueError:
        sys.exit('时间格式要写成 2026-12-08 08:00')
    P = Issue(day)
    wf = P.raw / 'window.json'
    if wf.exists() and (read_json(wf)['start'], read_json(wf)['end']) != (start, end):
        sys.exit(f'期号 {day} 已经按 {read_json(wf)["start"]} ~ {read_json(wf)["end"]} 导出过，和这次的时间窗不一样。换个期号，或者删掉 {P.root} 再跑')
    if problems := preflight(need_tracememo=not wf.exists()):
        sys.exit('开跑前自检没过：\n- ' + '\n- '.join(problems))
    lock = open(P.root / '.running', 'w')
    for attempt in range(4):   # 本机阅读网站看「在跑没有」时会瞬间拿一下共享锁，撞上了就过一会儿再试
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if attempt == 3:
                print(f'{day} 已经有一份在跑，这次不跑')
                sys.exit(75)
            time.sleep(0.5)
    logf = P.root / 'run.json'
    log = {'issue': day, 'window': [start, end], 'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'steps': []}

    def step(name, module, *args, done=None, limit=3600, optional=False):
        """done：产出文件，存在就跳过。"""
        if done is not None and done.exists():
            log['steps'].append({'name': name, 'status': 'skipped'})
            print(f'· {name}：已有产出，跳过', flush=True)
            return
        print(f'▶ {name}', flush=True)
        t = time.time()
        cmd, env = module_cmd(module, day, *args)
        p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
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
        tail = (out or '').strip().split('\n')[-6:]
        log['steps'].append({'name': name, 'status': 'ok' if code == 0 else f'failed (exit {code})' + (', skipped' if optional else ''), 'seconds': sec, 'tail': tail})
        write_json(logf, log)
        print(f'  {sec} 秒｜' + (' / '.join(tail[-2:]) if tail else ''), flush=True)
        if code != 0 and not optional:
            sys.exit(f'✗ {name} 失败，停下。看 {logf}')

    for name, mod, limit, optional in STEPS:
        step(name, f'wgd.pipeline.{mod}', *((start, end) if mod == 'export' else ()), done=wf if mod == 'export' else None, limit=limit, optional=optional)
    step('三栏页', 'wgd.web.build', limit=300)

    res = read_json(P.work / 'draft.json')
    log['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
    log['result'] = {'items': sum(len(res[k]) for k in BLOCKS), **{k: len(res[k]) for k in BLOCKS}, 'dropped': len(res.get('dropped', [])),
                     'fallback': [x['id'] for k in BLOCKS for x in res[k] if x.get('fallback')], 'problems_left': len(res.get('problems_left') or {})}
    write_json(logf, log)
    print('✓ 完成', json.dumps(log['result'], ensure_ascii=False), '\n  ', P.root / 'reader.html')


if __name__ == '__main__':
    main(sys.argv[1:])
