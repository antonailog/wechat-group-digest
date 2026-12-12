"""本机阅读网站（wgd.web.server）：在随机端口起一个真的服务，按浏览器的方式发请求。
守的是：往期列表列得对；三栏页要用的文件给、聊天原文和中间结果不给；别的网站读不到、写不进；1.x 的旧期号和旧地址还能用。"""
import fcntl
import http.client
import json
import os
import re
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import pytest

from wgd.pipeline import curate
from wgd.web import legacy, server

NEW, OLD = '20261212', '20261211晚'
SECRET = '只在本机的聊天原文'


class Client:
    def __init__(self, port):
        self.port = port
        self.host = f'127.0.0.1:{port}'

    def request(self, method, path, headers=None, body=None, send_body=True):
        """发一个请求，返回 (状态码, 响应头, 响应体)。path 里的中文自动做百分号编码。
        send_body=False：只发请求头（声明了长度但不发正文）——服务端该在读正文之前就拒绝的请求用它，免得服务端不读正文就关连接时把响应冲掉。"""
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            conn.putrequest(method, quote(path, safe='/%?=&'), skip_host=True)
            for k, v in ({'Host': self.host} | (headers or {})).items():
                conn.putheader(k, v)
            if body is not None and 'Content-Length' not in (headers or {}):
                conn.putheader('Content-Length', str(len(body)))
            conn.endheaders(body if send_body else None)
            r = conn.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            conn.close()

    def get(self, path, **headers):
        return self.request('GET', path, {k.replace('_', '-'): v for k, v in headers.items()})

    def json(self, path):
        status, _, body = self.get(path)
        assert status == 200
        return json.loads(body)

    def post(self, body, path='/api/feedback', send_body=True, **headers):
        body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        return self.request('POST', path, {'Sec-Fetch-Site': 'same-origin', 'Content-Type': 'application/json'} | {k.replace('_', '-'): v for k, v in headers.items()}, body, send_body)[0]


@pytest.fixture
def site(data_dir, put, monkeypatch):
    """数据目录里放一期新的（英文文件名）、一期 1.x 的晚报（中文文件名），起服务。"""
    d = data_dir / 'issues' / NEW
    put(d / 'run.json', {'issue': NEW, 'window': ['2026-12-11 21:00', '2026-12-12 07:00'], 'started': '2026-12-12 07:00:03', 'finished': '2026-12-12 07:41:00',
                         'steps': [], 'result': {'items': 3, 'leads': 1, 'calendar': 0, 'threads': 1, 'notes': 1, 'news': 0, 'dropped': 1}})
    put(d / 'reader.html', '<!doctype html><title>新版三栏页</title>')
    put(d / 'talk.js', 'window.CHAT = {"rows": []};\n')
    put(d / 'raw/images/x.jpg', b'\xff\xd8\xff\xe0new-image')
    put(d / 'raw/avatars/abc123.jpg', b'\xff\xd8\xff\xe0avatar')
    put(d / 'raw/window.json', {'start': '2026-12-11 21:00', 'end': '2026-12-12 07:00'})
    put(d / 'raw/测试群.jsonl', json.dumps({'id': 1, 'text': SECRET}, ensure_ascii=False) + '\n')
    put(d / 'work/draft.json', {'issue': '12月12日 周六', 'today': '今天在聊定价。', 'secret': SECRET,
                                'leads': [{'id': 'L1', 'sources': ['t01'], 'title': '新工具定价'}], 'calendar': [],
                                'threads': [{'id': 'T1', 'sources': ['t02'], 'title': '换不换工具'}], 'notes': [{'id': 'N1', 'sources': ['t03'], 'title': '小技巧'}], 'news': []})
    put(d / 'work/topics.json', {'topics': [{'topic_id': 't01', 'selected_images': [{'file': 'x.jpg'}, {'file': 'gone.jpg'}]}, {'topic_id': 't02'}, {'topic_id': 't03'}]})
    put(d / 'work/messages.json', {'G01-1': {'g': 'G01', 'text': SECRET}, 'G01-2': {'g': 'G01'}, 'G02-1': {'g': 'G02'}})
    put(d / 'private/talk.json', [{'text': SECRET}])
    o = data_dir / 'issues' / OLD
    put(o / '运行记录.json', {'期号': OLD, '时间窗': ['2026-12-11 07:00', '2026-12-11 21:00'], '结束': '2026-12-11 21:38:00', '结果': {'条数': 2, '必看': 1}})
    put(o / '三栏阅读.html', '<!doctype html><title>旧版晚报</title>')
    put(o / '今日交流.js', 'window.CHAT = {};\n')
    put(o / '原始消息/图/old.jpg', b'\xff\xd8\xff\xe0old-image')
    put(o / '原始消息/头像/a.jpg', b'\xff\xd8\xff\xe0old-avatar')
    put(o / '原始消息/测试群.jsonl', SECRET)
    put(o / '中间/写稿结果.json', {'issue': '12月11日 晚报', 'editor_note': {'text': '今晚的导读[[t01]]。'}, 'secret': SECRET, 'items': [
        {'topic_id': 't01', 'section': '行业要闻', 'title': '旧头条', 'urgent': True, 'depth': 'full'}, {'topic_id': 't02', 'section': '产品与工具', 'title': '旧速记'}]})
    put(o / '中间/整理结果.json', {'topics': [{'topic_id': 't01', 'selected_images': [{'file': 'old.jpg'}]}]})
    put(o / '中间/消息表.json', {'G01-1': {'g': 'G01'}, 'G02-1': {'g': 'G02'}})
    put(data_dir / 'secret.txt', SECRET)

    monkeypatch.setattr(server, '_cache', {})
    monkeypatch.setattr(legacy, '_cache', {})
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.H)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    monkeypatch.setattr(server, 'HOSTS', {f'127.0.0.1:{port}', f'localhost:{port}'})
    t = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
    t.start()
    client = Client(port)
    client.data, client.issues = data_dir, data_dir / 'issues'
    yield client
    httpd.shutdown()
    httpd.server_close()
    t.join(timeout=5)


# ---------- 首页和往期列表 ----------
@pytest.mark.parametrize('path', ['/', '/index.html', '/?from=bookmark'])
def test_home_page_has_schedule_config_injected(site, path):
    """首页返回往期列表页，占位处换成了配置里的出报时刻、起始时刻、时区（页面靠它算「今天还没出的那期」）。"""
    status, headers, body = site.get(path)
    html = body.decode('utf-8')
    assert status == 200 and headers['Content-Type'].startswith('text/html')
    assert '/*CFG*/' not in html
    cfg = json.loads(re.search(r'const CFG = (\{.*?\});', html)[1])
    assert (cfg['run_at'], cfg['start'], cfg['tz']) == ('07:00', '2026-12-11 21:00', 8)
    assert cfg['demo'] is False


def test_issue_list_newest_first_including_legacy(site, put):
    """往期列表：新期号和 1.x 的早报晚报都列出来，新的在前（同一天晚报 > 每天一期 > 早报）；不是期号的文件夹和文件不列。"""
    put(site.issues / '20261211早' / '运行记录.json', {})
    put(site.issues / '20261210' / 'run.json', {'issue': '20261210', 'window': ['2026-12-09 07:00', '2026-12-10 07:00'], 'started': 'x'})
    put(site.issues / '20261211' / 'run.json', {})
    for junk in ('草稿', '2026121', '202612120', 'backup-20261212'):
        (site.issues / junk).mkdir()
    put(site.issues / '20261209', '这是个文件，不是一期')
    assert [p['n'] for p in site.json('/api/issues')] == ['20261212', '20261211晚', '20261211', '20261211早', '20261210']


def test_issue_list_describes_a_finished_issue(site):
    """出完的一期：状态、时间窗、条数、头条、各块条数、今日两句话、条目编号、读了几个群几条消息都带上；配图只列真有文件的。"""
    info = site.json('/api/issues')[0]
    assert (info['n'], info['state'], info['legacy']) == (NEW, 'done', False)
    assert info['win'] == ['2026-12-11 21:00', '2026-12-12 07:00'] and info['end'] == '2026-12-12 07:41:00'
    assert (info['count'], info['leads']) == (3, 1)
    assert (info['issue'], info['note']) == ('12月12日 周六', '今天在聊定价。')
    assert info['ids'] == ['L1', 'T1', 'N1']
    assert info['must'] == [{'id': 'L1', 't': '新工具定价'}]
    assert info['secs'] == [['头条', 1], ['主题', 1], ['速记', 1]]
    assert info['imgs'] == [{'f': 'x.jpg', 'id': 'L1', 't': '新工具定价'}]
    assert (info['groups'], info['messages']) == (2, 3)


def test_issue_list_describes_a_legacy_issue(site):
    """1.x 的晚报：从当时的中文文件里读出同样的信息，标上 legacy。"""
    info = site.json('/api/issues')[1]
    assert (info['n'], info['state'], info['legacy']) == (OLD, 'done', True)
    assert info['win'] == ['2026-12-11 07:00', '2026-12-11 21:00']
    assert (info['count'], info['leads']) == (2, 1)
    assert (info['issue'], info['note']) == ('12月11日 晚报', '今晚的导读。')
    assert info['ids'] == ['t01', 't02']
    assert info['must'] == [{'id': 't01', 't': '旧头条'}]
    assert info['secs'] == [['行业要闻', 1], ['产品与工具', 1]]
    assert info['imgs'] == [{'f': 'old.jpg', 'id': 't01', 't': '旧头条'}]
    assert (info['groups'], info['messages']) == (2, 2)


def test_issue_list_never_leaks_chat_text(site):
    """列表接口只给摘要，中间结果和消息表里别的内容不跟着出去。"""
    assert SECRET not in site.get('/api/issues')[2].decode('utf-8')


def test_issue_list_marks_unfinished_and_broken_issues_failed(site, put):
    """没跑完的、run.json 坏掉的那一期标成没出完，不连累整个列表。"""
    put(site.issues / '20261210' / 'run.json', {'issue': '20261210', 'window': ['2026-12-09 07:00', '2026-12-10 07:00'], 'started': 'x'})
    put(site.issues / '20261209' / 'run.json', '{"issue": "202612')
    (site.issues / '20261208').mkdir()
    state = {p['n']: p['state'] for p in site.json('/api/issues')}
    assert state == {NEW: 'done', OLD: 'done', '20261210': 'failed', '20261209': 'failed', '20261208': 'failed'}


def test_issue_list_marks_running_issue(site, put):
    """正在跑的那一期（.running 被锁着）标成 running；跑完放了锁就不是了。"""
    lock = put(site.issues / '20261213' / '.running')
    with open(lock, 'w') as h:
        fcntl.flock(h, fcntl.LOCK_EX)
        assert {p['n']: p['state'] for p in site.json('/api/issues')}['20261213'] == 'running'
        fcntl.flock(h, fcntl.LOCK_UN)
    assert {p['n']: p['state'] for p in site.json('/api/issues')}['20261213'] == 'failed'


def test_issue_list_reflects_updates(site, put):
    """一期重跑以后，列表上的摘要跟着变（不被缓存卡住）。"""
    assert site.json('/api/issues')[0]['note'] == '今天在聊定价。'
    f = site.issues / NEW / 'work/draft.json'
    draft = json.loads(f.read_text(encoding='utf-8')) | {'today': '重跑以后的两句话。'}
    put(f, draft)
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))   # 有的文件系统修改时间只到秒：手动往后拨一下
    assert site.json('/api/issues')[0]['note'] == '重跑以后的两句话。'


# ---------- 每期的文件：页面要用的给，别的不给 ----------
@pytest.mark.parametrize('path, ctype, content', [
    (f'/issues/{NEW}/reader.html', 'text/html; charset=utf-8', '新版三栏页'.encode()),
    (f'/issues/{NEW}/', 'text/html; charset=utf-8', '新版三栏页'.encode()),
    (f'/issues/{NEW}/talk.js', 'javascript', b'window.CHAT'),
    (f'/issues/{NEW}/raw/images/x.jpg', 'image/jpeg', b'new-image'),
    (f'/issues/{NEW}/raw/avatars/abc123.jpg', 'image/jpeg', b'avatar'),
    (f'/issues/{NEW}/reader.html?t=123', 'text/html', '新版三栏页'.encode()),
])
def test_serves_files_the_reader_page_needs(site, path, ctype, content):
    """三栏页、今日交流、图片、头像给，类型对（文字带 utf-8）。"""
    status, headers, body = site.get(path)
    assert status == 200
    assert ctype in headers['Content-Type'] and content in body
    assert headers['Cache-Control'] == 'no-store'


@pytest.mark.parametrize('rel', [
    'work/draft.json', 'work/messages.json', 'work/topics.json', 'private/talk.json', 'run.json', 'raw/window.json', 'raw/测试群.jsonl',
    'raw/images/', 'raw/images/none.jpg', 'raw', 'work/', 'reader.html/', 'reader.htmlx', 'xreader.html', 'raw/images/sub/x.jpg',
    '../../secret.txt', '../20261211晚/中间/写稿结果.json', 'raw/images/../../work/draft.json', 'raw/images/..', 'raw/avatars/../../private/talk.json',
    '%2e%2e/%2e%2e/secret.txt', 'raw/images/..%2f..%2fwork%2fdraft.json', 'raw/images/%2e%2e%2f%2e%2e%2fprivate%2ftalk.json', '..%2f..%2fsecret.txt',
])
def test_refuses_everything_else_under_an_issue(site, rel):
    """中间结果、私密目录、运行记录、原始消息正文，以及各种 ../ 穿越（含百分号编码的）一律不给，响应里也不带内容。"""
    status, _, body = site.get(f'/issues/{NEW}/{rel}')
    assert status == 404
    assert SECRET.encode() not in body


@pytest.mark.parametrize('path', ['/secret.txt', '/issues/', '/issues/../secret.txt', '/issues/20261212', '/issues/2026121/reader.html', '/feedback.jsonl', '/api/feedback', '/api/none', '//etc/passwd', '/issues/20261299/reader.html'])
def test_unknown_paths_are_404(site, path):
    """数据目录里别的东西、不存在的期、不认识的地址：404。"""
    assert site.get(path)[0] == 404


def test_symlink_out_of_data_dir_is_not_followed(site, tmp_path):
    """图片目录里有个软链接指到数据目录外面的文件：不给（名字合规也不行）。"""
    outside = tmp_path / 'outside.jpg'
    outside.write_text(SECRET, encoding='utf-8')
    (site.issues / NEW / 'raw/images/link.jpg').symlink_to(outside)
    status, _, body = site.get(f'/issues/{NEW}/raw/images/link.jpg')
    assert status == 404 and SECRET.encode() not in body


def test_head_request_has_no_body(site):
    """HEAD 请求只回头，不回正文。"""
    status, headers, body = site.request('HEAD', f'/issues/{NEW}/reader.html')
    assert status == 200 and body == b'' and int(headers['Content-Length']) > 0


def test_favicon_is_quietly_empty(site):
    """浏览器自己要的 favicon 回空，不让控制台报 404。"""
    assert site.get('/favicon.ico')[0] == 204


# ---------- 只认本机、只认同源 ----------
@pytest.mark.parametrize('path', ['/', '/api/issues', f'/issues/{NEW}/talk.js', f'/issues/{NEW}/raw/images/x.jpg'])
@pytest.mark.parametrize('host', ['evil.example', 'evil.example:80', '127.0.0.1', '127.0.0.1:1', 'localhost', '127.0.0.1.evil.example:{port}', '[::1]:{port}', '0.0.0.0:{port}', ''])
def test_wrong_host_is_forbidden(site, path, host):
    """Host 不是 127.0.0.1:<端口> / localhost:<端口> 的请求一律 403（挡 DNS 重绑定：别的域名解析到本机也读不到）。"""
    status, _, body = site.get(path, Host=host.format(port=site.port))
    assert status == 403 and body == b'forbidden'


def test_localhost_host_is_accepted(site):
    """用 localhost:<端口> 打开也行。"""
    assert site.get('/api/issues', Host=f'localhost:{site.port}')[0] == 200


@pytest.mark.parametrize('path', ['/api/issues', f'/issues/{NEW}/talk.js', f'/issues/{NEW}/raw/images/x.jpg', f'/issues/{NEW}/reader.html'])
@pytest.mark.parametrize('fetch_site, mode', [('cross-site', 'no-cors'), ('cross-site', 'cors'), ('same-site', 'no-cors'), ('cross-site', None)])
def test_cross_site_subresource_requests_are_forbidden(site, path, fetch_site, mode):
    """别的网页把本机的 talk.js、图片、接口引成 script / img / fetch（浏览器标了跨站、又不是整页跳转）：403，读不到私聊内容。"""
    headers = {'Sec_Fetch_Site': fetch_site} | ({'Sec_Fetch_Mode': mode} if mode else {})
    status, _, body = site.get(path, **headers)
    assert status == 403 and body == b'forbidden'


@pytest.mark.parametrize('headers', [
    {}, {'Sec_Fetch_Site': 'none', 'Sec_Fetch_Mode': 'navigate'}, {'Sec_Fetch_Site': 'same-origin', 'Sec_Fetch_Mode': 'no-cors'},
    {'Sec_Fetch_Site': 'same-origin', 'Sec_Fetch_Mode': 'cors'}, {'Sec_Fetch_Site': 'cross-site', 'Sec_Fetch_Mode': 'navigate'},
], ids=['没有这些头（命令行、旧浏览器）', '地址栏直接打开', '页面自己引的脚本', '页面自己发的请求', '从别的网站点链接整页跳过来'])
def test_same_origin_and_navigation_requests_pass(site, headers):
    """页面自己的请求、地址栏打开、从别处点链接整页跳转过来：都放行。"""
    assert site.get(f'/issues/{NEW}/talk.js', **headers)[0] == 200


# ---------- 多报、少报 ----------
def feedback_rows(site):
    f = site.data / 'feedback.jsonl'
    return [json.loads(l) for l in f.read_text(encoding='utf-8').splitlines()] if f.exists() else []


def test_feedback_is_appended(site):
    """页面上点多报、少报：一行一条追加到 feedback.jsonl，带时间；再点一次是再追加一行。"""
    assert site.post({'issue': NEW, 'id': 'L1', 'block': 'leads', 'title': '新工具定价', 'rating': 'more'}) == 200
    assert site.post({'issue': NEW, 'id': 'N1', 'block': 'notes', 'title': '小技巧', 'rating': 'less'}) == 200
    rows = feedback_rows(site)
    assert [{k: r[k] for k in ('issue', 'id', 'block', 'title', 'rating')} for r in rows] == [
        {'issue': NEW, 'id': 'L1', 'block': 'leads', 'title': '新工具定价', 'rating': 'more'},
        {'issue': NEW, 'id': 'N1', 'block': 'notes', 'title': '小技巧', 'rating': 'less'}]
    assert all(re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d', r['t']) for r in rows)


def test_feedback_written_by_page_is_read_by_next_curate(site):
    """页面写下的多报、少报，下一期选编读得到（两边用的是同一份文件、同一套键）；取消的不算。"""
    site.post({'issue': NEW, 'id': 'L1', 'block': 'leads', 'title': '新工具定价', 'rating': 'more'})
    site.post({'issue': NEW, 'id': 'N1', 'block': 'notes', 'title': '小技巧', 'rating': 'less'})
    site.post({'issue': NEW, 'id': 'N1', 'block': 'notes', 'title': '小技巧', 'rating': 'none'})
    assert [(r['issue'], r['id'], r['rating'], r['title']) for r in curate.load_feedback()] == [(NEW, 'L1', 'more', '新工具定价')]


def test_feedback_fields_are_bounded(site):
    """写进文件的字段有长度上限，不认识的评价当成取消，多余的字段不存。"""
    assert site.post({'issue': '9' * 50, 'id': 'L' * 50, 'block': 'b' * 50, 'title': '长' * 300, 'rating': 'love', 'extra': 'x' * 100}) == 200
    (row,) = feedback_rows(site)
    assert set(row) == {'t', 'issue', 'id', 'block', 'title', 'rating'}
    assert (len(row['issue']), len(row['id']), len(row['block']), len(row['title'])) == (12, 12, 12, 80)
    assert row['rating'] == 'none'


def test_demo_mode_accepts_feedback_but_writes_nothing(site, monkeypatch):
    """wgd demo 看的是装在包里的虚构数据：页面上点多报、少报照样成功，但不往数据目录写；首页知道自己是示例。"""
    monkeypatch.setattr(server, 'DEMO', True)
    assert site.post({'issue': NEW, 'id': 'L1', 'block': 'leads', 'title': '新工具定价', 'rating': 'more'}) == 200
    assert feedback_rows(site) == [] and not (site.data / 'feedback.jsonl').exists()
    assert json.loads(re.search(r'const CFG = (\{.*?\});', site.get('/')[2].decode('utf-8'))[1])['demo'] is True
    assert site.post({'issue': NEW, 'id': 'L1', 'rating': 'more'}, send_body=False, Sec_Fetch_Site='cross-site') == 403, '示例模式下也不收别的网站发来的写入'


@pytest.mark.parametrize('headers', [
    {'Sec_Fetch_Site': 'cross-site'}, {'Sec_Fetch_Site': 'same-site'}, {'Sec_Fetch_Site': 'none'}, {'Sec_Fetch_Site': ''},
    {'Host': 'evil.example'}, {'Host': 'evil.example', 'Origin': 'http://127.0.0.1'},
], ids=['跨站', '同站不同源', 'none', '空', 'Host 不对', 'Host 不对还伪装 Origin'])
def test_feedback_from_other_origins_is_forbidden(site, headers):
    """不是这个页面自己（同源）发来的写入一律 403，什么都不写。"""
    assert site.post({'issue': NEW, 'id': 'L1', 'rating': 'more'}, send_body=False, **headers) == 403
    assert feedback_rows(site) == []


def test_feedback_without_fetch_metadata_is_forbidden(site):
    """没带 Sec-Fetch-Site 的写入（脚本、命令行直接发的）也不收。"""
    status = site.request('POST', '/api/feedback', {'Content-Type': 'application/json', 'Content-Length': '2'}, b'{}', send_body=False)[0]
    assert status == 403 and feedback_rows(site) == []


@pytest.mark.parametrize('length', ['4097', '100000', '0', '', '-5', 'abc'], ids=['超长一点', '超长很多', '零', '没写', '负数', '不是数字'])
def test_feedback_with_bad_length_is_forbidden(site, length):
    """正文超过 4096 字节、或者长度没写对：403，连读都不读。"""
    headers = {'Sec-Fetch-Site': 'same-origin'} | ({'Content-Length': length} if length else {})
    assert site.request('POST', '/api/feedback', headers, None)[0] == 403
    assert feedback_rows(site) == []


def test_feedback_just_under_limit_is_accepted(site):
    """正好 4096 字节的正文收。"""
    body = json.dumps({'issue': NEW, 'id': 'L1', 'rating': 'more', 'title': ''}).encode()
    assert site.post(body + b' ' * (4096 - len(body))) == 200
    assert len(feedback_rows(site)) == 1


@pytest.mark.parametrize('path', ['/', '/api/issues', '/api/feedback/', '/api/feedbackx', f'/issues/{NEW}/reader.html'])
def test_post_elsewhere_is_forbidden(site, path):
    """POST 只有 /api/feedback 一个入口。"""
    assert site.post({'issue': NEW, 'id': 'L1', 'rating': 'more'}, path=path, send_body=False) == 403
    assert feedback_rows(site) == []


@pytest.mark.parametrize('body', [b'{"issue": "20261212", ', b'not json', b'\xff\xfe\x00', b'[1, 2]', b'"x"', b'null', b'{"id": "L1", "rating": "more"}', b'{"issue": "20261212", "rating": "more"}'],
                         ids=['半截 JSON', '不是 JSON', '不是 UTF-8', '是列表', '是字符串', '是 null', '缺 issue', '缺 id'])
def test_feedback_with_bad_body_is_rejected(site, body):
    """正文读不懂或缺必要的键：400，不写文件，服务也不挂。"""
    assert site.post(body) == 400
    assert feedback_rows(site) == []
    assert site.get('/api/issues')[0] == 200


# ---------- 1.x 的旧期号、旧地址 ----------
@pytest.mark.parametrize('path, content', [
    (f'/期/{OLD}/', '旧版晚报'.encode()),
    (f'/期/{OLD}/三栏阅读.html', '旧版晚报'.encode()),
    (f'/issues/{OLD}/', '旧版晚报'.encode()),
    (f'/issues/{OLD}/三栏阅读.html', '旧版晚报'.encode()),
    (f'/期/{OLD}/今日交流.js', b'window.CHAT'),
    (f'/期/{OLD}/原始消息/图/old.jpg', b'old-image'),
    (f'/issues/{OLD}/原始消息/头像/a.jpg', b'old-avatar'),
    (f'/期/{NEW}/', '新版三栏页'.encode()),
    (f'/期/{NEW}/raw/images/x.jpg', b'new-image'),
])
def test_legacy_issue_and_old_urls_still_work(site, path, content):
    """1.x 的早报晚报照样能看；它们的页面用的旧地址 /期/<期>/… 和新地址 /issues/<期>/… 都认（中文按百分号编码传）。"""
    status, _, body = site.get(path)
    assert status == 200 and content in body


@pytest.mark.parametrize('rel', ['中间/写稿结果.json', '中间/消息表.json', '运行记录.json', '原始消息/测试群.jsonl', '原始消息/图/../../中间/写稿结果.json', 'reader.html', '../../secret.txt'])
@pytest.mark.parametrize('prefix', ['期', 'issues'])
def test_legacy_issue_keeps_private_files_private(site, prefix, rel):
    """旧期号下同样只给页面要用的那几样，中间结果和原始消息正文不给。"""
    status, _, body = site.get(f'/{prefix}/{OLD}/{rel}')
    assert status == 404 and SECRET.encode() not in body


def test_old_list_api_for_legacy_pages(site, put):
    """1.x 的三栏页问的旧接口 /api/期：列出全部期号和它认识的状态写法（出完 / 没出完）。"""
    put(site.issues / '20261210' / 'run.json', {'started': 'x'})
    assert site.json('/api/期') == [{'n': NEW, 'state': '出完'}, {'n': OLD, 'state': '出完'}, {'n': '20261210', 'state': '没出完'}]
