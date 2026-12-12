"""各步共用：读配置、按期号算目录、调 TraceMemo 本机接口、调模型、从模型回答里取 JSON。

配置文件默认在 ~/.config/wgd/config.toml（`wgd init` 生成），也可以用环境变量 WGD_CONFIG 指到别处。
数据目录的结构（配置里的 paths.data_dir）：
    issues/<期号>/          一期一个文件夹，期号是出报那天的年月日
        raw/                导出原样存：window.json、<群>.jsonl、images/、avatars/
        work/               预处理到成稿的中间结果，每次调模型的提示词和回答
        private/            今日交流：私聊内容，只在本机
        reader.html         三栏阅读页；talk.js 是今日交流（私聊内容，单独一个文件）
        run.json            每步结果和用时
    schedule-state.json     定时任务记每期试过几次
    feedback.jsonl          页面上点的多报、少报
"""
import base64
import glob
import http.client
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

if sys.version_info < (3, 11):
    raise SystemExit(f'要 Python 3.11 以上（现在是 {sys.version.split()[0]}）。macOS 自带的 python3 太旧，用 Homebrew 装一个新的。')
import tomllib
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wgd.proc import module_cmd  # noqa: F401  各步从这里拿

PACKAGE = Path(__file__).resolve().parent
CONFIG_FILE = Path(os.environ.get('WGD_CONFIG') or '~/.config/wgd/config.toml').expanduser()
if not CONFIG_FILE.exists():
    raise SystemExit(f'没有配置文件：{CONFIG_FILE}\n先跑 wgd init 生成一份，按里面的说明改。')
CFG = tomllib.loads(CONFIG_FILE.read_text(encoding='utf-8'))


def resolve_path(p):
    """配置里的路径：~ 展开；相对路径按配置文件所在目录算。"""
    p = Path(str(p)).expanduser()
    return p if p.is_absolute() else (CONFIG_FILE.parent / p).resolve()


PROXY = CFG.get('network', {}).get('proxy', '')
if PROXY:   # 调模型、下头像走这个代理；本机的 TraceMemo 接口不走
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
        os.environ[k] = PROXY
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = 'localhost,127.0.0.1,::1'

BJ = timezone(timedelta(hours=CFG.get('schedule', {}).get('timezone_hours', 8)))   # 期号、时间窗、页面上的时间都按这个时区
DATA = Path(os.environ['WGD_DATA_DIR']) if os.environ.get('WGD_DATA_DIR') else resolve_path(CFG['paths']['data_dir'])   # 环境变量只给搬迁和示例临时指一下用
ISSUES = DATA / 'issues'
MY_NICKNAMES = set(CFG.get('me', {}).get('nicknames', []))
_M = CFG.get('model', {})
BACKEND = _M.get('backend', 'agy')   # agy：Antigravity 命令行；api：OpenAI 兼容接口
MODEL = _M.get('api', {}).get('model', '') if BACKEND == 'api' else _M.get('agy', {}).get('model', '')

# 读者画像：整理、合并、选编、成稿四份提示词里的 {{reader}}、{{known_names}} 换成配置 [reader] 里写的
_READER = CFG.get('reader', {})
READER = ' '.join(str(_READER.get('profile') or '做 AI 方向的创业和独立开发，自己写代码、做产品、做增长，也做个人投资、关心宏观和政策；每天重度用 Claude Code、Codex、Gemini（Antigravity）。').split())
KNOWN_NAMES = '、'.join(_READER.get('known_names') or ['Claude', 'Claude Code', 'Codex', 'ChatGPT', 'GPT', 'Gemini', 'Antigravity', 'Cursor', 'Midjourney', 'DeepSeek', 'OpenAI', 'Anthropic', 'Google'])


def load_prompt(name):
    """prompts/<name>.txt，填上读者画像。"""
    return (PACKAGE / 'prompts' / f'{name}.txt').read_text(encoding='utf-8').replace('{{reader}}', READER).replace('{{known_names}}', KNOWN_NAMES)


class Issue:
    """一期的各个目录。期号是出报那天的年月日，形如 20261212（带年份，一年后不会撞号）。"""

    def __init__(self, name):
        self.name = name
        self.root = ISSUES / name
        self.raw = self.root / 'raw'          # 导出原样存：window.json、<群>.jsonl、images/、avatars/
        self.images = self.raw / 'images'
        self.avatars = self.raw / 'avatars'
        self.work = self.root / 'work'        # 预处理到成稿的中间结果
        self.private = self.root / 'private'  # 今日交流：私聊内容，只在本机
        for d in (self.raw, self.work, self.private):
            d.mkdir(parents=True, exist_ok=True)

    def window(self):
        w = json.loads((self.raw / 'window.json').read_text(encoding='utf-8'))
        return tuple(datetime.strptime(w[k], '%Y-%m-%d %H:%M').replace(tzinfo=BJ) for k in ('start', 'end'))


def read_json(p, default=None):
    p = Path(p)
    if not p.exists() and default is not None:
        return default
    return json.loads(p.read_text(encoding='utf-8'))


def write_json(p, obj, indent=1):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding='utf-8')


def read_list(p):
    """一行一个「wxid<Tab>说明」，# 开头是注释，第三列起忽略。返回 {wxid: 说明}。"""
    p = resolve_path(p)
    if not p.exists():
        return {}
    out = {}
    for l in p.read_text(encoding='utf-8').split('\n'):
        if l.strip() and not l.startswith('#'):
            k, _, v = l.partition('\t')
            out[k.strip()] = v.split('\t')[0].strip()
    return out


def selected_groups():
    """选群名单 → [(wxid, 群名, 导出文件名)]。文件名撞了的，后面加 wxid 前 6 位，免得两个群只导出一个。"""
    rows = [(k, v or k) for k, v in read_list(CFG.get('groups', {}).get('file', 'groups.txt')).items()]
    safe = lambda n: re.sub(r'[/\\:*?"<>|]', '_', n)
    names = [safe(n) for _, n in rows]   # 按换掉特殊字符以后的名字比：「AI/产品」和「AI:产品」也算重名
    files = [safe(n) + (f'-{k[:6]}' if names.count(safe(n)) > 1 else '') for k, n in rows]
    return [(k, n, f if files.count(f) == 1 else f'{safe(n)}-{safe(k)}') for (k, n), f in zip(rows, files)]   # 连 wxid 前 6 位都一样的，用整个 wxid


def find_command(c):
    """命令名、全路径或带 * 的通配路径 → 实际可执行文件；找不到返回 None。通配的按版本号挑最新的。"""
    c = str(c)
    if '*' in c:
        ver = lambda p: [int(x) for x in re.findall(r'\d+', p)]
        hits = sorted(glob.glob(str(Path(c).expanduser())), key=ver)
        return hits[-1] if hits else None
    if '/' in c:
        p = Path(c).expanduser()
        return str(p) if p.exists() else None
    return shutil.which(c)


AGY = _M.get('agy', {}).get('command', 'agy')
CLAUDE = _M.get('claude', 'claude')
VERIFY_MODEL = _M.get('verify_model', '')   # 留空就不做联网核对


def preflight(need_tracememo=True):
    """开跑前查一遍环境，返回问题列表（空 = 没问题）。"""
    problems = []
    if need_tracememo and not tm_online():
        problems.append(f"连不上 TraceMemo（{_TM['url']}）：微信和 TraceMemo 开着吗？本机 HTTP API 打开了吗？token 文件对吗？")
    if BACKEND == 'api':
        a = _M.get('api', {})
        if not a.get('base_url') or not a.get('model'):
            problems.append('配置 [model.api] 里要写 base_url 和 model')
        if not resolve_path(a.get('key_file', '~/.config/wgd/api-key')).exists():
            problems.append(f"找不到 API key 文件（{a.get('key_file', '~/.config/wgd/api-key')}）：把 key 存进去（建议 chmod 600），配置里只写路径")
    elif BACKEND == 'agy':
        if not find_command(AGY):
            problems.append(f'找不到 agy 命令行（配置里写的是 {AGY}）：装好 Antigravity 并登录，或者在配置里写全路径；没有订阅的话把 [model] backend 改成 "api"，填一个接口的 key')
        if not MODEL:
            problems.append('配置 [model.agy] 里要写 model')
    else:
        problems.append(f'配置 [model] backend 只能是 "agy" 或 "api"（现在是 {BACKEND!r}）')
    if VERIFY_MODEL and not find_command(CLAUDE):
        problems.append(f'找不到 claude 命令行（配置里写的是 {CLAUDE}）：装好 Claude Code，或者把配置里的 verify_model 留空、跳过联网核对')
    return problems


# ---------- TraceMemo 本机接口 ----------
_TM = CFG.get('tracememo', {'url': 'http://127.0.0.1:6131/api/v1/', 'token_file': '~/.config/tracememo/api-token'})
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 本机接口不走代理


def tm(q, raw=False, timeout=60):
    token = resolve_path(_TM['token_file']).read_text().strip()
    r = _direct.open(urllib.request.Request(_TM['url'].rstrip('/') + '/' + q.lstrip('/'), headers={'Authorization': 'Bearer ' + token}), timeout=timeout)
    return r.read() if raw else json.load(r)


def tm_online():
    try:
        tm('recent_chat?limit=1', timeout=10)
        return True
    except Exception:
        return False


def download(url, timeout=30):
    """外网图片（头像等）：走系统代理设置。"""
    return urllib.request.urlopen(url, timeout=timeout).read()


# ---------- 调模型：两条通道，配置 [model] backend 选一条 ----------
_READONLY = '{"permissions":{"deny":["write_file(*)","command(*)"]}}'   # agy：只许读工作目录里的文件，不许写、不许跑命令


def _ask_agy(label, prompt, attachments, timeout, vision=False):
    """Antigravity 命令行（Google AI Ultra 订阅）。附件复制进一个临时工作目录，让它自己读。"""
    with tempfile.TemporaryDirectory() as cwd:
        for f in attachments:
            shutil.copy(f, cwd)
        r = subprocess.run([find_command(AGY) or 'agy', '-p', prompt, '--model', MODEL, '--output-format', 'json',
                            '--print-timeout', f'{timeout}s', '--settings', _READONLY],
                           cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout + 120)
    i = r.stdout.rfind('{"conversation_id"')   # agy 的 JSON 前面可能有提示文字，里面可能有原样换行
    try:
        res = json.JSONDecoder(strict=False).raw_decode(r.stdout[i:])[0] if i >= 0 else None
    except json.JSONDecodeError:
        res = None
    if not res or res.get('status') not in (None, 'SUCCESS', 'success') or not res.get('response'):
        raise RuntimeError(f'{label} 调模型失败（agy 退出码 {r.returncode}）：' + str((res or {}).get('error') or (r.stderr or r.stdout))[-600:])
    u = res.get('usage') or {}
    return res['response'], MODEL, res.get('duration_seconds', 0), u.get('input_tokens'), u.get('output_tokens')


def _ask_api(label, prompt, attachments, timeout, vision=False):
    """OpenAI 兼容接口（/chat/completions）。图片附件按 base64 放进消息里，每张图前面写上文件名（提示词和材料里是按文件名指图的）。
    vision=True（图片抽字）且配了 vision_model 时用它，其余一律用主模型。"""
    a = _M.get('api', {})
    key = resolve_path(a.get('key_file', '~/.config/wgd/api-key')).read_text().strip()
    model = (a.get('vision_model') or MODEL) if vision else MODEL
    content = prompt
    if attachments:
        content = [{'type': 'text', 'text': prompt}]
        for f in attachments:
            content += [{'type': 'text', 'text': f'图片文件：{Path(f).name}'},
                        {'type': 'image_url', 'image_url': {'url': f"data:{mimetypes.guess_type(str(f))[0] or 'image/jpeg'};base64,{base64.b64encode(Path(f).read_bytes()).decode()}"}}]
    body = {'model': model, 'messages': [{'role': 'user', 'content': content}]}
    if a.get('max_tokens'):   # 有的接口默认输出上限很小，长 JSON 会被截断：在配置里写大一点
        body['max_tokens'] = int(a['max_tokens'])
    req = urllib.request.Request(a['base_url'].rstrip('/') + '/chat/completions', method='POST', data=json.dumps(body).encode(),
                                 headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'User-Agent': 'wechat-group-digest'})
    t0, err = time.time(), None
    for wait in (0, 5, 20):   # 限流和服务端出错重试两次
        time.sleep(wait)
        try:
            res = json.load(urllib.request.urlopen(req, timeout=timeout))
            if not isinstance(res, dict) or not res.get('choices'):   # 有的接口出错也回 200，错误写在 body 里：不重试
                err = '接口没给回答：' + json.dumps(res.get('error') if isinstance(res, dict) and res.get('error') else res, ensure_ascii=False)[:400]
                break
            choice = res['choices'][0]
            text = (choice.get('message') or {}).get('content')
            if choice.get('finish_reason') == 'length':
                err = '回答被截断了（到了输出上限）：在配置 [model.api] 里把 max_tokens 调大，或者换一个输出上限更高的模型'
                break
            if not text:
                raise RuntimeError('回答是空的')
            u = res.get('usage') or {}
            return text, model, time.time() - t0, u.get('prompt_tokens'), u.get('completion_tokens')
        except urllib.error.HTTPError as e:
            err = f'HTTP {e.code}：{e.read().decode("utf-8", "replace")[-400:]}'
            if e.code not in (408, 429, 500, 502, 503, 504, 520, 522, 524):
                break
        except (OSError, http.client.HTTPException, KeyError, IndexError, TypeError, ValueError, RuntimeError) as e:   # 连不上、超时、对面读完请求就断开、回的不是 JSON：都重试
            err = str(e) or type(e).__name__
    raise RuntimeError(f'{label} 调模型失败（{a.get("base_url")}）：{err}')


def ask(label, prompt, log_dir, attachments=(), timeout=1800, vision=False):
    """把 prompt 交给模型，返回回答全文。提示词和回答存进 log_dir（就在这一期的目录里，不留在别处）。
    attachments：要让它看的文件（图片）。vision：这一步主要是看图（图片抽字），api 通道下可以另配一个看图的模型。"""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / f'{label}-prompt.md').write_text(prompt, encoding='utf-8')
    body, model, sec, n_in, n_out = (_ask_api if BACKEND == 'api' else _ask_agy)(label, prompt, list(attachments), timeout, vision)
    (log_dir / f'{label}-response.md').write_text(body, encoding='utf-8')
    print(f'{label} · {model} · {sec:.0f}s · 入 {n_in} 出 {n_out}', flush=True)
    return body


def find_codes(t, codes):
    """文字里出现的群友编号（P013）和群编号（G02）。只认这一期真有的编号；群编号还要后面跟着「群 / 里 / 内 / 中 / 的」才算，免得把「G20 峰会」当成群。"""
    t = t or ''
    hit = [w for w in re.findall(r'(?<![A-Za-z0-9])P\d{3}(?!\d)', t) if w in codes]
    return hit + [w for w in re.findall(r'(?<![A-Za-z0-9])(G\d{2})(?!\d)\s*[群里内中的]', t) if w in codes]


def scrub_codes(t, codes):
    """把这一期真有的群友编号换成「有人」、群编号换成「群里」，其余文字不动。"""
    t = re.sub(r'(?<![A-Za-z0-9])P\d{3}(?!\d)', lambda m: '有人' if m[0] in codes else m[0], t or '')
    return re.sub(r'(?<![A-Za-z0-9])(G\d{2})(?!\d)\s*(?:群[里内中]?|[里内中]|(?=的))', lambda m: '群里' if m[1] in codes else m[0], t)


def extract_json(body):
    """模型回答里最后一个 ```json 代码块（没标语言的代码块也算）；没有就取最外层的 {…}。"""
    blocks = re.findall(r'^```([A-Za-z0-9_+-]*)[ \t]*\n(.*?)\n```[ \t]*$', body, re.S | re.M)   # 开头和收尾的 ``` 都得顶格独占一行，前一个代码块的收尾不会被当成开头
    js = [b for lang, b in blocks if lang.lower() in ('json', 'jsonc', '')]
    return json.loads(js[-1] if js else body[body.find('{'):body.rfind('}') + 1])
