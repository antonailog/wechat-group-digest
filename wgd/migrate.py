"""从 1.x 版搬过来：1.x 的目录、文件名、配置键都是中文，早报晚报一天两期；2.x 改成英文目录和每天一期。

用法：wgd migrate <旧的 配置.toml>
做四件事，都可以重复跑（中途断了、哪一步没成，再跑一遍会接着做）：
1. 旧的定时任务（launchd）先停掉、删掉：不然它会用旧脚本在旧目录里再出一遍；
2. 配置：照旧配置写一份 ~/.config/wgd/config.toml（已经有就不动），选群名单、不读名单拷过去；
3. 数据目录（旧配置里写的那个）：`期/` 改名 `issues/`；每天一期格式的那些期（期号是年月日）里的文件改成英文名，页面重新生成，
   新页面生成出来以后才删旧页面；早报、晚报（期号带早、晚）原样不动，网站照样能看；
4. 定时状态、多报少报的记录换成新文件名和新键。
搬完以后跑 wgd doctor、wgd schedule install。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from wgd.proc import module_cmd

TEMPLATES = Path(__file__).resolve().parent / 'templates'

DIRS = {'原始消息': 'raw', '中间': 'work', '私密': 'private', '图': 'images', '头像': 'avatars', '分段': 'segments', '合并': 'merge', '核对': 'verify',
        '选编': 'curate', '成稿': 'write', '图片抽字': 'ocr', '写稿图': 'material-images', '记录': 'log'}
FILES = {'窗口.json': 'window.json', '消息表.json': 'messages.json', '花名册.json': 'roster.json', '图片抽字.json': 'ocr.json', '切段.json': 'segments.json',
         '整理结果.json': 'topics.json', '待核查.json': 'verify-input.json', '背景核对.json': 'verify.json', '写稿输入.xml': 'materials.xml',
         '合并输入.xml': 'merge-input.xml', '合并-计划.json': 'merge-plan.json', '选编.json': 'plan.json', '成稿.json': 'draft.json',
         '今日交流.json': 'talk.json', '今日交流-原始.json': 'talk-raw.json', '今日交流-头像.json': 'talk-avatars.json', '运行记录.json': 'run.json'}
SUFFIX = {'-发出的提示词.md': '-prompt.md', '-模型回答.md': '-response.md', '-结果.json': '-result.json'}
RUN_KEYS = {'期号': 'issue', '时间窗': 'window', '开始': 'started', '结束': 'finished', '步骤': 'steps', '结果': 'result'}
RESULT_KEYS = {'条数': 'items', '头条': 'leads', '日程': 'calendar', '主题': 'threads', '速记': 'notes', '外部消息': 'news', '没收': 'dropped', '用整理结果顶上的': 'fallback', '退回后仍不合格': 'problems_left'}


def new_name(name):
    if name in DIRS:
        return DIRS[name]
    if name in FILES:
        return FILES[name]
    for a, b in SUFFIX.items():
        if name.endswith(a):
            return name[:-len(a)] + b
    return name


def rename_tree(d):
    """把一期文件夹里的中文目录名、文件名改成英文（从深到浅）。返回改不了的（英文名的已经在了）。"""
    stuck = []
    for p in sorted(d.rglob('*'), key=lambda p: -len(p.parts)):
        if p.name in ('三栏阅读.html', '今日交流.js'):   # 旧页面：新页面生成出来以后再删
            continue
        n = new_name(p.name)
        if n != p.name:
            if (p.parent / n).exists():
                stuck.append(str(p.relative_to(d)))
            else:
                p.rename(p.parent / n)
    return stuck


def data_dir_of(old_file):
    old = tomllib.loads(old_file.read_text(encoding='utf-8'))
    p = Path(str((old.get('路径') or {}).get('数据目录', ''))).expanduser()
    return old, (p if p.is_absolute() else (old_file.parent / p).resolve())


def stop_old_jobs(old):
    """1.x 的两个 launchd 任务（出报的、阅读网站的）停掉并删掉 plist。"""
    label = (old.get('定时') or {}).get('标识', 'local.qunliao-digest')
    gone = []
    for x in (label, f'{label}-web'):
        f = Path.home() / 'Library/LaunchAgents' / f'{x}.plist'
        try:
            ok = subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{x}'], capture_output=True).returncode == 0
        except FileNotFoundError:   # 不是 macOS
            ok = False
        if ok or f.exists():
            gone.append(x)
        f.unlink(missing_ok=True)
    return gone


def convert_config(old_file, new_dir):
    old, data = data_dir_of(old_file)

    def g(*ks, default=''):
        v = old
        for k in ks:
            v = v.get(k) if isinstance(v, dict) else None
        return default if v is None else v
    text = (TEMPLATES / 'config.toml').read_text(encoding='utf-8')

    def put(key, value, section):
        """把模板里 [section] 下的 key = … 换成新值，注释留着。"""
        nonlocal text
        v = json.dumps(value, ensure_ascii=False)
        i = text.index(f'[{section}]')
        j = text.find('\n[', i + 1)
        j = len(text) if j < 0 else j
        text = text[:i] + re.sub(rf'^{key} = (\[[^\]]*\]|"[^"]*"|[^\s#]+)', lambda m: f'{key} = {v}', text[i:j], count=1, flags=re.M) + text[j:]
    put('data_dir', str(data), 'paths')
    put('url', g('tracememo', '地址', default='http://127.0.0.1:6131/api/v1/'), 'tracememo')
    put('token_file', g('tracememo', 'token文件', default='~/.config/tracememo/api-token'), 'tracememo')
    put('nicknames', g('我', '昵称', default=[]), 'me')
    put('enabled', g('今日交流', '开启', default=True), 'talk')
    put('timezone_hours', g('时间', '时区小时', default=8), 'schedule')
    put('run_at', g('时间', '出报', default='07:00'), 'schedule')
    if g('时间', '起始'):   # 旧配置没写的，留着模板里的
        put('start', g('时间', '起始'), 'schedule')
    put('claude', g('模型', 'claude', default='claude'), 'model')
    put('verify_model', g('模型', '核对模型', default=''), 'model')
    put('command', g('模型', 'agy', default='agy'), 'model.agy')
    put('model', g('模型', 'gemini', default='gemini-4-neon-high'), 'model.agy')
    put('port', g('网页', '端口', default=4360), 'web')
    put('proxy', g('网络', '代理', default=''), 'network')
    new_dir.mkdir(parents=True, exist_ok=True)
    (new_dir / 'config.toml').write_text(text, encoding='utf-8')
    copied = copy_lists(old, old_file, new_dir)
    return data, copied


def copy_lists(old, old_file, new_dir):
    """选群名单、不读名单拷到新配置目录。那边已经有、而且不是 wgd init 放的样例，就不覆盖。返回拷了哪几份。"""
    copied = []
    for old_name, new in (((old.get('群') or {}).get('选群文件', '选群.txt'), 'groups.txt'), ((old.get('我') or {}).get('不读名单', '不读名单.txt'), 'blocklist.txt')):
        src = Path(str(old_name)).expanduser()
        src = src if src.is_absolute() else old_file.parent / src
        dst = new_dir / new
        sample = dst.exists() and dst.read_bytes() == (TEMPLATES / new).read_bytes()
        if src.is_file() and (not dst.exists() or sample):
            shutil.copy(src, dst)
            copied.append(new)
    return copied


def main(argv):
    if len(argv) != 1 or not Path(argv[0]).expanduser().is_file():
        sys.exit(__doc__)
    old_file = Path(argv[0]).expanduser().resolve()
    old, data = data_dir_of(old_file)
    gone = stop_old_jobs(old)
    if gone:
        print('旧的定时任务停掉了：' + '、'.join(gone))
    cfg = Path(os.environ.get('WGD_CONFIG') or '~/.config/wgd/config.toml').expanduser().resolve()
    if cfg.exists():
        new = tomllib.loads(cfg.read_text(encoding='utf-8'))
        nd = Path(str((new.get('paths') or {}).get('data_dir', ''))).expanduser()
        nd = nd if nd.is_absolute() else (cfg.parent / nd).resolve()
        copied = copy_lists(old, old_file, cfg.parent)
        print(f'配置已经有了，不动：{cfg}' + (f'（名单拷过去了：{"、".join(copied)}）' if copied else ''))
        if nd != data:
            print(f'注意：新配置里的数据目录是 {nd}，旧配置里的是 {data}。下面搬的是旧配置里的那个；搬完要用它，把新配置 [paths] data_dir 改成它。')
    else:
        _, copied = convert_config(old_file, cfg.parent)
        print(f'配置写好了：{cfg}' + (f'（名单拷过去了：{"、".join(copied)}）' if copied else '（没找到旧的名单文件，wgd groups 重新挑）'))
    # 数据目录：期/ → issues/。两个都在（搬到一半，或者旧任务又建了 期/）就一期一期挪过去，那边已经有的不动
    oldi, issues = data / '期', data / 'issues'
    left = []
    if oldi.exists():
        if not issues.exists():
            oldi.rename(issues)
        else:
            for d in sorted(oldi.iterdir()):
                if (issues / d.name).exists():
                    left.append(d.name)
                else:
                    d.rename(issues / d.name)
            if not any(oldi.iterdir()):
                oldi.rmdir()
    if left:
        print(f'这几期在 issues/ 里已经有了，期/ 里的没动，自己看一下留哪份：{"、".join(left)}')
    todo = [d for d in sorted(issues.iterdir()) if d.is_dir() and re.fullmatch(r'\d{8}', d.name)] if issues.exists() else []
    done, failed = 0, []
    for d in todo:
        stuck = rename_tree(d)
        if stuck:
            print(f'{d.name}：这些没改名（英文名的已经在了）：{"、".join(stuck[:5])}')
        for f in (d / 'work').rglob('*.json') if (d / 'work').exists() else []:   # 记输入哈希的键
            t = f.read_text(encoding='utf-8')
            if '"_输入哈希"' in t:
                f.write_text(t.replace('"_输入哈希"', '"_input_hash"'), encoding='utf-8')
        f = d / 'run.json'
        if f.exists():
            r = json.loads(f.read_text(encoding='utf-8'))
            if '期号' in r:
                st = lambda v: 'ok' if v == '成功' else 'skipped' if str(v).startswith('跳过') else str(v).replace('失败（退出码 ', 'failed (exit ').replace('），跳过接着跑', '), skipped').replace('）', ')')
                r = {RUN_KEYS.get(k, k): v for k, v in r.items()}
                r['steps'] = [{'name': x.get('步骤'), 'status': st(x.get('结果')), **({'seconds': x['秒']} if '秒' in x else {}), **({'tail': x['输出末尾']} if '输出末尾' in x else {})} for x in r.get('steps', [])]
                r['result'] = {RESULT_KEYS[k]: v for k, v in (r.get('result') or {}).items() if k in RESULT_KEYS}
                f.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding='utf-8')
        if not (d / 'work/draft.json').exists():
            continue
        if (d / 'reader.html').exists() and not (d / '三栏阅读.html').exists():   # 以前搬过了
            continue
        cmd, env = module_cmd('wgd.web.build', d.name)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env | {'WGD_CONFIG': str(cfg), 'WGD_DATA_DIR': str(data)})
        if r.returncode == 0 and (d / 'reader.html').exists():
            for name in ('三栏阅读.html', '今日交流.js'):   # 新页面出来了，旧页面才删
                (d / name).unlink(missing_ok=True)
            done += 1
        else:
            failed.append(d.name)
            print(f'{d.name}：新页面没生成出来，旧页面留着。原因：{(r.stderr or r.stdout).strip()[-300:]}')
    f = data / '定时状态.json'
    if f.exists():
        st = json.loads(f.read_text(encoding='utf-8'))
        (data / 'schedule-state.json').write_text(json.dumps({k: {'issue': v.get('期号'), 'tries': v.get('次数', 0), 'last': v.get('上次', 0)} for k, v in st.items()}, ensure_ascii=False, indent=1), encoding='utf-8')
        f.unlink()
    f = data / '偏好.jsonl'
    if f.exists():
        rows = [json.loads(l) for l in f.read_text(encoding='utf-8').split('\n') if l.strip()]
        with open(data / 'feedback.jsonl', 'a', encoding='utf-8') as out:
            for r in rows:
                out.write(json.dumps({'t': r.get('t'), 'issue': r.get('期'), 'id': r.get('id'), 'block': r.get('块'), 'title': r.get('标题'), 'rating': r.get('评')}, ensure_ascii=False) + '\n')
        f.unlink()
    print(f'数据目录：{data}。每天一期的 {len(todo)} 期里，{done} 期这次重新生成了页面；早报、晚报原样留着。')
    if failed:
        sys.exit(f'{"、".join(failed)} 的页面没生成出来（旧页面还在）。把上面的原因解决了，再跑一遍这条命令。')
    print('接下来：wgd doctor 看环境，wgd schedule install 装新的定时任务。')
