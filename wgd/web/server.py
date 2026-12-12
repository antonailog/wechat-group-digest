"""本机阅读网站：往期列表 + 每期三栏页，固定一个地址，只对本机开放。

用法：wgd serve      打开 http://127.0.0.1:<端口>/ （端口在配置 [web] 里，默认 4360）
装定时任务时会一起装成开机自启（wgd schedule install），平时不用手动开。
- /                  往期列表（index.html），数据从 /api/issues 取
- /api/issues        数据目录下每一期：期号、时间窗、条数、头条标题、五块各几条、配图、今日两句话、条目编号（列表页按它算未读）、在跑还是出完
- /api/feedback      （POST）三栏页上点的多报、少报，追加到数据目录的 feedback.jsonl，下一期选编时参考
- /issues/<期号>/    只放三栏页要用的文件：reader.html、talk.js、raw/images、raw/avatars；中间结果、私密目录、原始消息正文都不给
- 只认 Host 是 127.0.0.1 / localhost 的请求，挡住别的网站借 DNS 重绑定读本机的聊天内容
- 浏览器标了跨站（Sec-Fetch-Site 不是 same-origin / none）、又不是整页跳转的请求一律 403：talk.js 是私聊内容，别的网页用 <script src> 引它就能读到

1.x 版出的早报、晚报（期号带「早」「晚」，文件名是中文）照样列出来、照样能看，读法在 legacy.py；它们的页面还在用 /期/…、/api/期 这两个旧地址，这里一并认。
"""
import fcntl
import json
import mimetypes
import os
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from wgd.common import BJ, CFG, DATA, ISSUES, read_json
from wgd.web import legacy

HERE = Path(__file__).resolve().parent
PORT = int(CFG.get('web', {}).get('port', 4360))
HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
ALLOWED = re.compile(r'^(reader\.html|talk\.js|raw/(images|avatars)/[^/]+)$')
BLOCK_NAMES = [('leads', '头条'), ('calendar', '日程'), ('threads', '主题'), ('notes', '速记'), ('news', '外部消息')]
DEMO = bool(os.environ.get('WGD_DEMO'))   # wgd demo：看自带的虚构数据
EMPTY = {'issue': '', 'note': '', 'ids': [], 'must': [], 'secs': [], 'imgs': [], 'groups': None, 'messages': None}
_cache = {}
_write_lock = threading.Lock()


def is_running(d):
    f = d / '.running'
    if not f.exists():
        return False
    with open(f) as h:
        try:
            fcntl.flock(h, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True


def summary_of(d):
    """列表页要的：头条标题、五块各几条、配图（头条的在前，最多 6 张，带所属条目，点了直达）、今日两句话、读了几个群几条消息（按消息表算，和三栏页报头一致）。按几份文件的修改时间缓存。"""
    fs = [d / 'work/draft.json', d / 'work/topics.json', d / 'work/messages.json']
    key = tuple(f.stat().st_mtime if f.exists() else 0 for f in fs)
    if _cache.get(d.name, (None,))[0] == key:
        return _cache[d.name][1]
    g = read_json(fs[0], {}) if fs[0].exists() else {}
    topics = {t['topic_id']: t for t in (read_json(fs[1], {}) if fs[1].exists() else {}).get('topics', [])}
    table = read_json(fs[2], {}) if fs[2].exists() else {}
    items = [x for k, _ in BLOCK_NAMES for x in g.get(k) or []]
    imgs = []
    for x in items:
        for s in x.get('sources') or []:
            for im in topics.get(s, {}).get('selected_images') or []:
                f = im.get('file', '') if isinstance(im, dict) else im
                if f and f not in {i['f'] for i in imgs} and (d / 'raw/images' / f).is_file():
                    imgs.append({'f': f, 'id': x['id'], 't': x.get('title') or x.get('what', '')})
    out = {'issue': g.get('issue', ''), 'note': g.get('today', ''), 'ids': [x['id'] for x in items],
           'must': [{'id': x['id'], 't': x.get('title', '')} for x in g.get('leads') or []],
           'secs': [[name, len(g.get(k) or [])] for k, name in BLOCK_NAMES if g.get(k)],
           'imgs': imgs[:6], 'groups': len({m.get('g') for m in table.values()}) if table else None, 'messages': len(table) if table else None}
    _cache[d.name] = (key, out)
    return out


def issue_info(d):
    if legacy.is_legacy(d.name):
        return legacy.issue_info(d)
    r = read_json(d / 'run.json', {})
    res = r.get('result') or {}
    ok = (d / 'reader.html').exists() and 'finished' in r
    return {'n': d.name, 'win': r.get('window', []), 'end': r.get('finished', ''), 'state': 'running' if is_running(d) else ('done' if ok else 'failed'),
            'count': res.get('items'), 'leads': res.get('leads'), 'legacy': False} | (summary_of(d) if ok else EMPTY)


def all_issues():
    ds = [d for d in ISSUES.iterdir() if d.is_dir() and re.fullmatch(r'\d{8}[早晚]?', d.name)] if ISSUES.exists() else []
    out = []
    for d in sorted(ds, key=lambda d: (d.name[:8], {'早': 0, '晚': 2}.get(d.name[8:], 1)), reverse=True):
        try:
            out.append(issue_info(d))
        except (OSError, ValueError, KeyError, TypeError):   # run.json 正被覆盖写、或者文件坏了：这一期先算没出完，别连累整个列表
            out.append({'n': d.name, 'win': [], 'end': '', 'state': 'failed', 'count': None, 'leads': None, 'legacy': legacy.is_legacy(d.name)} | EMPTY)
    return out


class H(BaseHTTPRequestHandler):
    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def send_json(self, obj):
        self.send(200, json.dumps(obj, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def do_GET(self):
        h = self.headers
        cross = h.get('Sec-Fetch-Site', 'none') not in ('same-origin', 'none') and h.get('Sec-Fetch-Mode') != 'navigate'   # 别的页面点链接整页跳过来可以；被引成 script、图片不行
        if h.get('Host') not in HOSTS or cross:
            return self.send(403, b'forbidden', 'text/plain')
        path = unquote(urlsplit(self.path).path)
        if path in ('/', '/index.html'):
            t = CFG.get('schedule', {})   # 列表页要知道几点出报、从哪天开始、按哪个时区，算「今天还没出的那期」
            cfg = json.dumps({'run_at': t.get('run_at', '07:00'), 'start': t.get('start', ''), 'tz': t.get('timezone_hours', 8), 'demo': DEMO})
            return self.send(200, (HERE / 'index.html').read_text(encoding='utf-8').replace('/*CFG*/', f'const CFG = {cfg};').encode(), 'text/html; charset=utf-8')
        if path == '/favicon.ico':   # 浏览器自己要的图标，没有，回空免得控制台报 404
            return self.send(204, b'', 'image/x-icon')
        if path == '/api/issues':
            return self.send_json(all_issues())
        if path == '/api/期':   # 1.x 的三栏页还在问这个地址
            return self.send_json(legacy.old_list(all_issues()))
        m = re.fullmatch(r'/(?:issues|期)/(\d{8}[早晚]?)/(.*)', path)
        if m:
            old = legacy.is_legacy(m[1])
            rel = m[2] or (legacy.PAGE if old else 'reader.html')
            f = (ISSUES / m[1] / rel).resolve()
            if (legacy.ALLOWED if old else ALLOWED).match(rel) and f.is_file() and f.is_relative_to(ISSUES.resolve()):
                ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
                return self.send(200, f.read_bytes(), ctype + ('; charset=utf-8' if ctype.startswith(('text/', 'application/javascript')) else ''))
        self.send(404, '没有这一页'.encode(), 'text/plain; charset=utf-8')

    do_HEAD = do_GET

    def do_POST(self):
        """三栏页上点的多报、少报：只收本页面自己发来的（同源），一行一条追加到 feedback.jsonl。"""
        h = self.headers
        n = int(h.get('Content-Length') or 0) if (h.get('Content-Length') or '0').isdigit() else 0
        if h.get('Host') not in HOSTS or h.get('Sec-Fetch-Site') != 'same-origin' or urlsplit(self.path).path != '/api/feedback' or not 0 < n <= 4096:
            return self.send(403, b'forbidden', 'text/plain')
        try:
            r = json.loads(self.rfile.read(n))
            row = {'t': datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S'), 'issue': str(r['issue'])[:12], 'id': str(r['id'])[:12], 'block': str(r.get('block', ''))[:12],
                   'title': str(r.get('title', ''))[:80], 'rating': r['rating'] if r.get('rating') in ('more', 'less', 'none') else 'none'}
        except (ValueError, KeyError, TypeError):
            return self.send(400, b'bad request', 'text/plain')
        if not DEMO:   # 示例数据在安装目录里，不往里写
            with _write_lock, open(DATA / 'feedback.jsonl', 'a', encoding='utf-8') as f:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
        self.send(200, b'{}', 'application/json')

    def log_message(self, *a):
        pass


def main():
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', PORT), H)
    except OSError as e:
        print(f'端口 {PORT} 用不了（{e}）：在配置 [web] 里换一个端口', flush=True)
        if not sys.stdout.isatty():   # launchd 会把它重新拉起来；等 5 分钟再退，免得每 30 秒往日志里写一遍。手动开的直接退
            time.sleep(300)
        sys.exit(1)
    print(f'群聊简报：http://127.0.0.1:{PORT}/', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
