"""本机阅读网站：往期列表 + 每期三栏页，固定一个地址，只对本机开放。

用法：python3 -I 页面/服务.py      打开 http://127.0.0.1:<端口>/ （端口在配置 [网页] 里，默认 4360）
装定时任务时会一起装成开机自启（定时/安装定时任务.py），平时不用手动开。
- /            往期列表（页面/列表.html），数据从 /api/期 取
- /api/期      数据目录下每一期：期号、时间窗、条数、必看和必看标题、各栏目条数、配图、编者导读、条目编号（列表页按它算未读）、在跑还是出完
- /期/<期号>/   只放三栏页要用的文件：三栏阅读.html、今日交流.js、原始消息/图、原始消息/头像；中间结果、私密目录、原始消息正文都不给
- 只认 Host 是 127.0.0.1 / localhost 的请求，挡住别的网站借 DNS 重绑定读本机的聊天内容
- 浏览器标了跨站（Sec-Fetch-Site 不是 same-origin / none）、又不是整页跳转的请求一律 403：今日交流.js 是私聊内容，别的网页用 <script src> 引它就能读到
"""
import fcntl
import time
import json
import mimetypes
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '流水线'))
from 公共 import CFG, 数据, 读  # noqa: E402

HERE = Path(__file__).resolve().parent
PORT = int(CFG.get('网页', {}).get('端口', 4360))
期目录 = 数据 / '期'
HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
文件 = re.compile(r'^(三栏阅读\.html|今日交流\.js|原始消息/(图|头像)/[^/]+)$')


def 在跑(d):
    f = d / '.running'
    if not f.exists():
        return False
    with open(f) as h:
        try:
            fcntl.flock(h, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True


栏目 = ['风险与变动', '活动与机会', '宏观与市场', '行业要闻', '产品与工具', '实战与复盘', '资料与讨论']   # 和三栏页、提示词里的顺序一致
_缓存 = {}


def 内容(d):
    """写稿结果和整理结果里列表页要的：必看标题、各栏目条数、配图（必看的在前，最多 6 张，带所属条目，点了直达）、读了几个群几条消息（按消息表算，和三栏页报头一致）。按三份文件的修改时间缓存。"""
    fs = [d / '中间/写稿结果.json', d / '中间/整理结果.json', d / '中间/消息表.json']
    key = tuple(f.stat().st_mtime if f.exists() else 0 for f in fs)
    if _缓存.get(d.name, (None,))[0] == key:
        return _缓存[d.name][1]
    w = 读(fs[0], {}) if fs[0].exists() else {}
    topics = {t['topic_id']: t for t in (读(fs[1], {}) if fs[1].exists() else {}).get('topics', [])}
    items = [it for it in w.get('items', []) if it.get('topic_id')]
    table = 读(fs[2], {}) if fs[2].exists() else {}
    cnt = {}
    for it in items:
        cnt[it['section']] = cnt.get(it['section'], 0) + 1
    imgs = []
    for it in sorted(items, key=lambda it: (not it.get('urgent'), it.get('depth') != 'full')):
        for x in topics.get(it['topic_id'], {}).get('selected_images') or []:
            f = x.get('file', '') if isinstance(x, dict) else x
            if f and f not in {i['f'] for i in imgs} and (d / '原始消息/图' / f).is_file():
                imgs.append({'f': f, 'id': it['topic_id'], 't': it.get('title', '')})
    out = {'issue': w.get('issue', ''), 'note': re.sub(r'\[\[t\d+\]\]', '', (w.get('editor_note') or {}).get('text', '')),
           'ids': [it['topic_id'] for it in items],
           'must': [{'id': it['topic_id'], 't': it.get('title', '')} for it in items if it.get('urgent')],
           'secs': [[k, cnt[k]] for k in [*栏目, *sorted(set(cnt) - set(栏目))] if cnt.get(k)],
           'imgs': imgs[:6], '群': len({m.get('g') for m in table.values()}) if table else None, '消息': len(table) if table else None}
    _缓存[d.name] = (key, out)
    return out


def 一期(d):
    r = 读(d / '运行记录.json', {})
    res = r.get('结果') or {}
    ok = (d / '三栏阅读.html').exists() and '结束' in r
    c = 内容(d) if ok else {'issue': '', 'note': '', 'ids': [], 'must': [], 'secs': [], 'imgs': [], '群': None, '消息': None}
    return {'n': d.name, 'win': r.get('时间窗', []), 'end': r.get('结束', ''), 'state': '在跑' if 在跑(d) else ('出完' if ok else '没出完'),
            '条数': res.get('条数'), '必看': res.get('必看')} | c


def 全部():
    ds = [d for d in 期目录.iterdir() if d.is_dir() and re.fullmatch(r'\d{8}[早晚]', d.name)] if 期目录.exists() else []
    out = []
    for d in sorted(ds, key=lambda d: (d.name[:8], d.name[8] == '晚'), reverse=True):
        try:
            out.append(一期(d))
        except (OSError, ValueError, KeyError, TypeError):   # 运行记录正被覆盖写、或者文件坏了：这一期先算没出完，别连累整个列表
            out.append({'n': d.name, 'win': [], 'end': '', 'state': '没出完', '条数': None, '必看': None, 'issue': '', 'note': '', 'ids': [], 'must': [], 'secs': [], 'imgs': [], '群': None, '消息': None})
    return out


class H(BaseHTTPRequestHandler):
    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command == 'GET':
            self.wfile.write(body)

    def do_GET(self):
        h = self.headers
        cross = h.get('Sec-Fetch-Site', 'none') not in ('same-origin', 'none') and h.get('Sec-Fetch-Mode') != 'navigate'   # 别的页面点链接整页跳过来可以；被引成 script、图片不行
        if h.get('Host') not in HOSTS or cross:
            return self.send(403, b'forbidden', 'text/plain')
        path = unquote(urlsplit(self.path).path)
        if path in ('/', '/index.html'):
            t = CFG['时间']   # 列表页要知道几点出报、按哪个时区，算「今天还没出的那期」
            cfg = json.dumps({'早报': t['早报'], '晚报': t['晚报'], '时区': t.get('时区小时', 8)}, ensure_ascii=False)
            return self.send(200, (HERE / '列表.html').read_text(encoding='utf-8').replace('/*CFG*/', f'const CFG = {cfg};').encode(), 'text/html; charset=utf-8')
        if path == '/favicon.ico':   # 浏览器自己要的图标，没有，回空免得控制台报 404
            return self.send(204, b'', 'image/x-icon')
        if path == '/api/期':
            return self.send(200, json.dumps(全部(), ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        m = re.fullmatch(r'/期/(\d{8}[早晚])/(.*)', path)
        if m:
            rel = m[2] or '三栏阅读.html'
            f = (期目录 / m[1] / rel).resolve()
            if 文件.match(rel) and f.is_file() and f.is_relative_to(期目录.resolve()):
                ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
                return self.send(200, f.read_bytes(), ctype + ('; charset=utf-8' if ctype.startswith(('text/', 'application/javascript')) else ''))
        self.send(404, '没有这一页'.encode(), 'text/plain; charset=utf-8')

    do_HEAD = do_GET

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', PORT), H)
    except OSError as e:
        print(f'端口 {PORT} 用不了（{e}）：在配置 [网页] 里换一个端口', flush=True)
        time.sleep(300)   # launchd 会把它重新拉起来；等 5 分钟再退，免得每 30 秒往日志里写一遍
        sys.exit(1)
    print(f'群聊简报：http://127.0.0.1:{PORT}/', flush=True)
    srv.serve_forever()
