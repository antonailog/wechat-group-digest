"""各步共用：读配置、按期号算目录、调 TraceMemo 本机接口、调 Gemini（agy 命令行）、从模型回答里取 JSON。

配置文件默认是仓库里的 配置/配置.toml（照 配置/配置.example.toml 复制一份改），也可以用环境变量 QUNLIAO_CONFIG 指到别处。
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

if sys.version_info < (3, 11):
    raise SystemExit(f'要 Python 3.11 以上（现在是 {sys.version.split()[0]}）。macOS 自带的 python3 太旧，用 Homebrew 装一个新的。')
import tomllib  # noqa: E402
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

根 = Path(__file__).resolve().parents[1]
配置文件 = Path(os.environ.get('QUNLIAO_CONFIG') or 根 / '配置/配置.toml').expanduser()
if not 配置文件.exists():
    raise SystemExit(f'没有配置文件：{配置文件}\n先复制 配置/配置.example.toml 为 配置/配置.toml，按里面的说明改。')
CFG = tomllib.loads(配置文件.read_text(encoding='utf-8'))


def 路径(p):
    """配置里的路径：~ 展开；相对路径按配置文件所在目录算。"""
    p = Path(str(p)).expanduser()
    return p if p.is_absolute() else (配置文件.parent / p).resolve()


代理 = CFG.get('网络', {}).get('代理', '')
if 代理:   # 调 Gemini、Claude、下头像走这个代理；本机的 TraceMemo 接口不走
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
        os.environ[k] = 代理
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = 'localhost,127.0.0.1,::1'

BJ = timezone(timedelta(hours=CFG['时间'].get('时区小时', 8)))   # 期号、时间窗、页面上的时间都按这个时区
数据 = 路径(CFG['路径']['数据目录'])
提示词 = 根 / '提示词'
GEMINI = CFG['模型']['gemini']
我的昵称 = set(CFG['我']['昵称'])


class 期:
    """一期的各个目录。期号形如 20261208早 / 20261208晚（带年份，一年后不会撞号）。"""

    def __init__(self, 号):
        self.号 = 号
        self.根 = 数据 / '期' / 号
        self.原始 = self.根 / '原始消息'      # 导出原样存：窗口.json、<群>.jsonl、图/、头像/
        self.图 = self.原始 / '图'
        self.头像 = self.原始 / '头像'
        self.中间 = self.根 / '中间'          # 预处理到写稿的中间结果
        self.私密 = self.根 / '私密'          # 今日交流：私聊内容，只在本机
        for d in (self.原始, self.中间, self.私密):
            d.mkdir(parents=True, exist_ok=True)

    def 窗口(self):
        w = json.loads((self.原始 / '窗口.json').read_text(encoding='utf-8'))
        return tuple(datetime.strptime(w[k], '%Y-%m-%d %H:%M').replace(tzinfo=BJ) for k in ('start', 'end'))


def 读(p, 默认=None):
    p = Path(p)
    if not p.exists() and 默认 is not None:
        return 默认
    return json.loads(p.read_text(encoding='utf-8'))


def 写(p, obj, indent=1):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding='utf-8')


def 读名单(p):
    """一行一个「wxid<Tab>说明」，# 开头是注释，第三列起忽略。返回 {wxid: 说明}。"""
    p = 路径(p)
    if not p.exists():
        return {}
    out = {}
    for l in p.read_text(encoding='utf-8').splitlines():
        if l.strip() and not l.startswith('#'):
            k, _, v = l.partition('\t')
            out[k.strip()] = v.split('\t')[0].strip()
    return out


def 选群():
    """选群名单 → [(wxid, 群名, 导出文件名)]。群名重复的，文件名后面加 wxid 前 6 位，免得两个同名群只导出一个。"""
    rows = [(k, v or k) for k, v in 读名单(CFG['群']['选群文件']).items()]
    names = [n for _, n in rows]
    safe = lambda n: re.sub(r'[/\\:*?"<>|]', '_', n)
    return [(k, n, safe(n) + (f'-{k[:6]}' if names.count(n) > 1 else '')) for k, n in rows]


def 找命令(c):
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


def 自检(需要tracememo=True):
    """开跑前查一遍环境，返回问题列表（空 = 没问题）。"""
    问题 = []
    if 需要tracememo and not tm_在线():
        问题.append(f"连不上 TraceMemo（{_TM['地址']}）：微信和 TraceMemo 开着吗？本机 HTTP API 打开了吗？token 文件对吗？")
    if not 找命令(CFG['模型'].get('agy', 'agy')):
        问题.append(f"找不到 agy 命令行（配置里写的是 {CFG['模型'].get('agy', 'agy')}）：装好 Antigravity 并登录，或者在配置里写全路径")
    if CFG['模型'].get('核对模型') and not 找命令(CFG['模型'].get('claude', 'claude')):
        问题.append(f"找不到 claude 命令行（配置里写的是 {CFG['模型'].get('claude', 'claude')}）：装好 Claude Code，或者把配置里的核对模型留空、跳过联网核对")
    return 问题


# ---------- TraceMemo 本机接口 ----------
_TM = CFG['tracememo']
_直连 = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 本机接口不走代理


def tm(q, raw=False, timeout=60):
    token = 路径(_TM['token文件']).read_text().strip()
    r = _直连.open(urllib.request.Request(_TM['地址'].rstrip('/') + '/' + q.lstrip('/'), headers={'Authorization': 'Bearer ' + token}), timeout=timeout)
    return r.read() if raw else json.load(r)


def tm_在线():
    try:
        tm('recent_chat?limit=1', timeout=10)
        return True
    except Exception:
        return False


def 下载(url, timeout=30):
    """外网图片（头像等）：走系统代理设置。"""
    return urllib.request.urlopen(url, timeout=timeout).read()


# ---------- 调 Gemini（agy 命令行） ----------
_只读 = '{"permissions":{"deny":["write_file(*)","command(*)"]}}'   # 只许读工作目录里的文件，不许写、不许跑命令


def gemini(名字, 文本, 记录目录, 附件=(), timeout=1800):
    """把 文本 交给 Gemini，返回回答全文。提示词和回答存进 记录目录（就在这一期的目录里，不留在别处）。
    附件：要让它看的文件（图片），复制进一个临时工作目录。"""
    记录目录 = Path(记录目录)
    记录目录.mkdir(parents=True, exist_ok=True)
    (记录目录 / f'{名字}-发出的提示词.md').write_text(文本, encoding='utf-8')
    with tempfile.TemporaryDirectory() as cwd:
        for f in 附件:
            shutil.copy(f, cwd)
        r = subprocess.run([找命令(CFG['模型'].get('agy', 'agy')) or 'agy', '-p', 文本, '--model', GEMINI, '--output-format', 'json',
                            '--print-timeout', f'{timeout}s', '--settings', _只读],
                           cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=timeout + 120)
    i = r.stdout.rfind('{"conversation_id"')   # agy 的 JSON 前面可能有提示文字，里面可能有原样换行
    try:
        res = json.JSONDecoder(strict=False).raw_decode(r.stdout[i:])[0] if i >= 0 else None
    except json.JSONDecodeError:
        res = None
    if not res or res.get('status') not in (None, 'SUCCESS', 'success') or not res.get('response'):
        raise RuntimeError(f'{名字} 调 Gemini 失败（退出码 {r.returncode}）：' + str((res or {}).get('error') or (r.stderr or r.stdout))[-600:])
    body = res['response']
    (记录目录 / f'{名字}-模型回答.md').write_text(body, encoding='utf-8')
    u = res.get('usage') or {}
    print(f"{名字} · {GEMINI} · {res.get('duration_seconds', 0):.0f}s · 入 {u.get('input_tokens')} 出 {u.get('output_tokens')}", flush=True)
    return body


def 取json(body):
    """模型回答里最后一个 ```json 代码块；没有代码块就取最外层的 {…}。"""
    js = re.findall(r'```(?:json)?\s*\n(.*?)\n```', body, re.S)
    return json.loads(js[-1] if js else body[body.find('{'):body.rfind('}') + 1])
