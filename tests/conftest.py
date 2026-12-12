"""测试公用的准备。

wgd.common 在 import 时就读配置（WGD_CONFIG 指的那份），并据此定下数据目录、模型通道；wgd.schedule、wgd.web.server 也一样。
所以这里在收集任何测试模块之前先做三件事：建一个临时目录、在本机随机端口占一个假服务（假装模型接口和 TraceMemo）、
写一份指向它们的配置并设好 WGD_CONFIG。测试全程不联网、不调模型命令行、不碰 ~/.config 和真实数据目录。

- 进程内的测试共用这份配置；每个测试要写数据时用 data_dir 把各模块的 DATA / ISSUES 临时指到自己的 tmp 目录。
- 需要另一份配置的（agy 通道自检、代理、命令行、「import 即执行」的脚本）用 sandbox 起子进程跑。
"""
import atexit
import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
LOCAL_ONLY = 'localhost,127.0.0.1,::1'


class FakeService:
    """假服务的遥控器：排好接下来几次模型请求各回什么，事后查它收到了什么。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.url = ''
        self.reset()

    def reset(self):
        self.requests = []          # 模型接口收到的请求：{'path', 'auth', 'json'}
        self.tm_requests = []       # TraceMemo 接口收到的请求：{'path', 'auth'}
        self.replies = []           # 排队的回答，用完以后一律回「好的」
        self.tracememo_up = False   # False：TraceMemo 的地址一律 404（当它没开）

    def queue(self, *replies):
        """每个回答可以是：字符串（正常回答的正文）、整数（这个 HTTP 状态码的错误）、'drop'（不回话直接断开）、(状态码, 响应体)。"""
        self.replies += replies

    def take(self, req):
        with self.lock:
            self.requests.append(req)
            r = self.replies.pop(0) if self.replies else '好的'
        if r == 'drop':
            return None
        if isinstance(r, str):
            return 200, {'choices': [{'message': {'role': 'assistant', 'content': r}}], 'usage': {'prompt_tokens': 12, 'completion_tokens': 34}}
        if isinstance(r, int):
            return r, {'error': {'message': f'假服务故意回的 {r}'}}
        return r


SERVICE = FakeService()


class _ServiceHandler(BaseHTTPRequestHandler):
    def _reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        r = SERVICE.take({'path': self.path, 'auth': self.headers.get('Authorization'), 'json': json.loads(raw)})
        if r is None:   # 模拟连接中途断掉：请求读完了，一个字不回
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        self._reply(*r)

    def do_GET(self):
        with SERVICE.lock:
            SERVICE.tm_requests.append({'path': self.path, 'auth': self.headers.get('Authorization')})
        if SERVICE.tracememo_up and self.path.startswith('/tm/'):
            return self._reply(200, {'items': []})
        self._reply(404, {'error': '没有这个地址'})

    def log_message(self, *a):
        pass


# ---------- 在收集测试模块之前：占端口、写配置、设 WGD_CONFIG ----------
_ROOT = Path(tempfile.mkdtemp(prefix='wgd-tests-'))
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
_HTTPD = ThreadingHTTPServer(('127.0.0.1', 0), _ServiceHandler)   # 这时已经在听了，serve_forever 等第一个用到它的测试再起
_HTTPD.daemon_threads = True
SERVICE.url = f'http://127.0.0.1:{_HTTPD.server_address[1]}'
(_ROOT / 'api-key').write_text('test-key\n', encoding='utf-8')
(_ROOT / 'tm-token').write_text('test-token\n', encoding='utf-8')
(_ROOT / 'config.toml').write_text(f'''[paths]
data_dir = "data"

[tracememo]
url = "{SERVICE.url}/tm/"
token_file = "tm-token"

[groups]
file = "groups.txt"

[reader]
profile = "做测试的读者，关心守恒和回归"
known_names = ["甲工具", "乙工具"]

[schedule]
timezone_hours = 8
run_at = "07:00"
start = "2026-12-11 21:00"

[web]
port = 14360

[model]
backend = "api"

[model.api]
base_url = "{SERVICE.url}/v1"
key_file = "api-key"
model = "fake-model"
vision_model = "fake-vision"
''', encoding='utf-8')
os.environ['WGD_CONFIG'] = str(_ROOT / 'config.toml')
os.environ['NO_PROXY'] = os.environ['no_proxy'] = LOCAL_ONLY   # 开发机上常设着代理：本机的假服务一律直连
for _k in ('WGD_STATIC', 'WGD_DATA_DIR'):   # 开发机上要是设着这两个，测试会生成成静态页、甚至写进真的数据目录
    os.environ.pop(_k, None)


@pytest.fixture(scope='session', autouse=True)
def _service_thread():
    """假服务跟着整个测试会话起停。"""
    t = threading.Thread(target=_HTTPD.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
    t.start()
    yield
    _HTTPD.shutdown()
    _HTTPD.server_close()
    t.join(timeout=5)


@pytest.fixture
def fake_api():
    """这个测试专用的假服务状态：进来和出去都清空，测试之间互不影响。"""
    SERVICE.reset()
    yield SERVICE
    SERVICE.reset()


@pytest.fixture
def repo():
    return REPO


@pytest.fixture
def put():
    """写一个文件（顺手建好上级目录）：dict / list 写成 JSON，bytes 原样，其余当文字。"""
    def put(path, content=''):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=1), encoding='utf-8')
        return path
    return put


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """每个测试一份空的数据目录：把各模块 import 时定下的 DATA / ISSUES 临时指过来，测试完自动还原。"""
    for name in ('wgd.common', 'wgd.schedule', 'wgd.pipeline.curate', 'wgd.web.server'):
        importlib.import_module(name)
    common = sys.modules['wgd.common']
    old, new = {'DATA': common.DATA, 'ISSUES': common.ISSUES}, {'DATA': tmp_path / 'data', 'ISSUES': tmp_path / 'data' / 'issues'}
    new['ISSUES'].mkdir(parents=True)
    for name, mod in list(sys.modules.items()):
        if name == 'wgd' or name.startswith('wgd.'):
            for attr in ('DATA', 'ISSUES'):
                if getattr(mod, attr, None) == old[attr]:
                    monkeypatch.setattr(mod, attr, new[attr])
    return new['DATA']


@pytest.fixture
def make_issue(data_dir):
    """在这个测试的数据目录里建一期（带时间窗），返回 Issue。"""
    def make(name='20261212', start='2026-12-11 21:00', end='2026-12-12 07:00'):
        from wgd import common
        P = common.Issue(name)
        (P.raw / 'window.json').write_text(json.dumps({'start': start, 'end': end}), encoding='utf-8')
        return P
    return make


def topic_xml(tid, headline='', summary='', facts=(), gaps=(), checks=(), section='产品与工具', msg_type='经验', urgent=False, depth='full', groups=1, speakers=2, msgs=3, pad=''):
    """一条话题在 materials.xml 里的样子（和 wgd.pipeline.materials 写出来的结构一致，只留测试用得到的部分）。"""
    L = [f'    <topic id="{tid}" section="{section}" msg_type="{msg_type}" urgent="{str(urgent).lower()}" depth="{depth}">',
         f'      <headline>{headline}</headline>',
         f'      <stats readonly="true" groups="{groups}" speakers="{speakers}" msgs="{msgs}" unique_msgs="{msgs}" time_span="12-11 22:00 ~ 23:00">',
         '        覆盖群：测试群', '      </stats>',
         f'      <topic_summary>{summary}{pad}</topic_summary>']
    L += ['      <key_facts>', *[f'        <fact label="{k}" msg_ids="G01-1">{v}</fact>' for k, v in facts], '      </key_facts>'] if facts else ['      <key_facts/>']
    L += ['      <gaps>', *[f'        <gap>{g}</gap>' for g in gaps], '      </gaps>'] if gaps else ['      <gaps/>']
    L += ['      <background/>']
    L += ['      <checks>', *[f'        <check>{c}</check>' for c in checks], '      </checks>'] if checks else ['      <checks/>']
    return '\n'.join(L + ['    </topic>'])


@pytest.fixture
def write_materials():
    """把几条话题写成一期的 work/materials.xml。每条是 topic_xml 的参数。"""
    def write(P, topics):
        body = '\n\n'.join(topic_xml(**t) for t in topics)
        (P.work / 'materials.xml').write_text(f'<briefing_input>\n  <topics>\n{body}\n  </topics>\n</briefing_input>\n', encoding='utf-8')
    return write


class Sandbox:
    """给子进程用的一套独立环境：配置目录、数据目录、HOME 都在这个测试的临时目录里。"""

    def __init__(self, root):
        self.root = root
        self.home, self.config_dir, self.data = root / 'home', root / 'cfg', root / 'data'
        self.config, self.issues = self.config_dir / 'config.toml', self.data / 'issues'
        for d in (self.home, self.config_dir, self.issues):
            d.mkdir(parents=True)
        (self.config_dir / 'api-key').write_text('sandbox-key\n', encoding='utf-8')
        (self.config_dir / 'tm-token').write_text('sandbox-token\n', encoding='utf-8')

    def write_config(self, model=None, extra=''):
        """写一份最小的配置。model：整段 [model]…；不给就用指向假服务的 api 通道。extra：追加的别的段。"""
        if model is None:
            model = f'[model]\nbackend = "api"\n[model.api]\nbase_url = "{SERVICE.url}/v1"\nkey_file = "api-key"\nmodel = "fake-model"\n'
        self.config.write_text(f'''[paths]
data_dir = {json.dumps(str(self.data))}
[tracememo]
url = "{SERVICE.url}/tm/"
token_file = "tm-token"
[schedule]
timezone_hours = 8
run_at = "07:00"
start = "2026-12-11 21:00"
[web]
port = 14360
{model}
{extra}
''', encoding='utf-8')
        return self.config

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in ('WGD_STATIC', 'WGD_DATA_DIR')}
        env.update(WGD_CONFIG=str(self.config), HOME=str(self.home), NO_PROXY=LOCAL_ONLY, no_proxy=LOCAL_ONLY,
                   PYTHONPATH=os.pathsep.join(x for x in (str(REPO), os.environ.get('PYTHONPATH')) if x), PYTHONIOENCODING='utf-8')
        env.update(extra)
        return env

    def run(self, *args, env=None):
        """python -P <args>：和定时任务、总入口起各步时的跑法一样（-P：不把当前目录放进模块搜索路径）。"""
        return subprocess.run([sys.executable, '-P', *map(str, args)], capture_output=True, text=True, encoding='utf-8', env=env or self.env(), cwd=self.root, timeout=120)


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(tmp_path)
