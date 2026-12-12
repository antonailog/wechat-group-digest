"""生成三栏页（wgd.web.build）。它是「import 即执行、读 sys.argv[1]」的脚本，所以和总入口一样用子进程跑：python -P -m wgd.web.build <期号>。
守的是：成稿结果里的每一条都按对的层级进了页面数据、原话跟着来源走、编号抹掉、聊天原文里的 </script> 不会把页面弄坏、私聊内容只在开了今日交流时才写出去。"""
import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import wgd

NAME = '20261212'
WEB = Path(wgd.__file__).resolve().parent / 'web'
NASTY = '看这段 </script><script>alert("x")</script> 还有 <!-- 和   行分隔符'
T0 = int(datetime(2026, 12, 11, 22, 0, tzinfo=timezone(timedelta(hours=8))).timestamp())


def msg(group, g, n, sender, text, minute, **more):
    return {'g': g, 'group': group, 't': f'12-11 22:{minute:02d}:00', 'ts': T0 + minute * 60, 'pid': 'P001', 'sender': sender, 'sender_id': f'wxid_{sender}',
            'type': '普通文本', 'text': text, 'image': None, 'link': None, 'reply_to': None, **more}


DRAFT = {
    'issue': '12月12日 周六', 'today': '今天在聊定价。',
    'leads': [{'id': 'L1', 'sources': ['t01', 't02'], 'title': '新工具两档定价怎么选', 'lede': '多数人觉得基础版够用。', 'kind': '能照做',
               'points': [{'k': '做法', 'v': '先用基础版'}], 'views': [{'k': '反对', 'v': '有人嫌贵'}], 'caveat': '官网价格和群里说的不一样'}],
    'calendar': [{'id': 'C1', 'sources': ['t03'], 'when': '12月13日 14:00', 'what': '线下聚会', 'how': '群里接龙'}],
    'threads': [{'id': 'T1', 'sources': ['t04'], 'title': '要不要换工具', 'lede': '意见不一。', 'kind': '在讨论', 'points': [{'k': '结论', 'v': '先观望'}], 'views': [], 'caveat': None}],
    'notes': [{'id': 'N1', 'sources': ['t05'], 'title': '一个小技巧', 'text': '快捷键能省事。'}],
    'news': [{'id': 'W1', 'sources': ['t06'], 'title': '某公司发新模型', 'text': '价格降了一半。'}],
    'dropped': [{'id': 't07', 'reason': '闲聊'}, {'id': 't99', 'reason': '闲聊'}],
    'problems_left': {},
}
TOPICS = {'topics': [
    {'topic_id': 't01', 'headline': 'P001 在 G01 群里说的定价', 'topic_summary': '摘要一', 'msg_ids': ['G01-2', 'G01-1', 'G01-404'], 'section': '产品与工具', 'msg_type': '经验'},
    {'topic_id': 't02', 'headline': '年付折扣', 'topic_summary': '摘要二', 'msg_ids': ['G02-1'], 'section': '产品与工具', 'msg_type': '经验'},
    {'topic_id': 't03', 'headline': '周六聚会', 'topic_summary': '摘要三', 'msg_ids': ['G01-3'], 'section': '活动与机会', 'msg_type': '活动/直播'},
    {'topic_id': 't04', 'headline': '换不换', 'topic_summary': '摘要四', 'msg_ids': ['G01-4'], 'section': '产品与工具', 'msg_type': '讨论'},
    {'topic_id': 't05', 'headline': '快捷键', 'topic_summary': '摘要五', 'msg_ids': ['G01-5'], 'section': '产品与工具', 'msg_type': '经验'},
    {'topic_id': 't06', 'headline': '新模型', 'topic_summary': '摘要六', 'msg_ids': ['G02-2'], 'section': '行业要闻', 'msg_type': '新闻'},
    {'topic_id': 't07', 'headline': 'P001 聊天气', 'topic_summary': 'G02 群里在闲聊，P001 说要降温', 'msg_ids': ['G02-3'], 'section': '资料与讨论', 'msg_type': '闲聊'},
]}
MESSAGES = {
    'G01-1': msg('甲群', 'G01', 1, '老王', '基础版一个月九块', 0),
    'G01-2': msg('甲群', 'G01', 2, '小李', NASTY, 1, reply_to='G01-1', link={'url': 'https://example.com/price', 'title': '价格页'}),
    'G02-1': msg('乙群', 'G02', 1, '小张', '年付打八折', 2, link={'url': 'https://example.com/price', 'title': '价格页'}),
    'G01-3': msg('甲群', 'G01', 3, '', '周六下午海淀见', 3),
    'G01-4': msg('甲群', 'G01', 4, '老王', '我再看看', 4),
    'G01-5': msg('甲群', 'G01', 5, '小李', '按两下就行', 5),
    'G02-2': msg('乙群', 'G02', 2, '小张', '新模型降价了', 6),
    'G02-3': msg('乙群', 'G02', 3, '小张', '明天降温', 7),
}


@pytest.fixture
def issue(sandbox, put):
    sandbox.write_config()
    d = sandbox.issues / NAME
    put(d / 'work/draft.json', DRAFT)
    put(d / 'work/topics.json', TOPICS)
    put(d / 'work/messages.json', MESSAGES)
    put(d / 'work/roster.json', {'P001': {'id': 'P001', 'display': '老王'}})
    (d / 'raw').mkdir()
    return d


def build(sandbox, name=NAME, **env):
    r = sandbox.run('-m', 'wgd.web.build', name, env=sandbox.env(**env))
    assert r.returncode == 0, r.stderr
    return r


def page_data(d):
    """从生成的 reader.html 里取出 ITEMS、META（就是浏览器会执行的那两行）。"""
    html = (d / 'reader.html').read_text(encoding='utf-8')
    m = re.search(r'^const ITEMS = (.*);\nconst META = (.*);$', html, re.M)
    assert m, '页面里没有 const ITEMS = …; const META = …;'
    return json.loads(m[1]), json.loads(m[2]), html


def test_build_writes_reader_with_parseable_data(sandbox, issue):
    """生成 reader.html：占位换成了数据，ITEMS、META 都是能解析的 JSON。"""
    build(sandbox)
    items, meta, html = page_data(issue)
    assert '/*DATA*/' not in html
    assert isinstance(items, list) and isinstance(meta, dict)
    assert (meta['period'], meta['issue'], meta['today']) == (NAME, '12月12日 周六', '今天在聊定价。')


def test_build_puts_every_item_in_its_tier(sandbox, issue):
    """五块各自对上页面的层级（头条 lead、主题 thread、日程 cal、速记 note、外部消息 news），没收的是 rest 并带着理由；编号不认识的没收项不上页面。"""
    build(sandbox)
    items, meta, _ = page_data(issue)
    assert [(c['topic_id'], c['tier']) for c in items] == [('L1', 'lead'), ('T1', 'thread'), ('C1', 'cal'), ('N1', 'note'), ('W1', 'news'), ('t07', 'rest')]
    assert Counter(c['tier'] for c in items) == {'lead': 1, 'thread': 1, 'cal': 1, 'note': 1, 'news': 1, 'rest': 1}
    assert items[-1]['reason'] == '闲聊'
    assert meta['stats'] == [[2, '个群'], [8, '条消息'], [7, '个话题'], [5, '条', 'mu']]


def test_build_carries_written_content(sandbox, issue):
    """成稿写的标题、导语、要点、看法、「有出入」、日程的时间和参加方式都带进页面数据。"""
    build(sandbox)
    by_id = {c['topic_id']: c for c in page_data(issue)[0]}
    lead = by_id['L1']
    assert (lead['title'], lead['brief']) == ('新工具两档定价怎么选', '多数人觉得基础版够用。')
    assert lead['points'] == [{'label': '做法', 'text': '先用基础版'}] and lead['views'] == [{'tag': '反对', 'text': '有人嫌贵'}]
    assert lead['check']['note'] == '官网价格和群里说的不一样'
    assert by_id['T1']['check'] is None
    assert by_id['C1']['title'] == '线下聚会' and by_id['C1']['cal'] == {'when': '12月13日 14:00', 'how': '群里接龙'}
    assert (by_id['N1']['title'], by_id['N1']['brief']) == ('一个小技巧', '快捷键能省事。')
    assert (by_id['W1']['title'], by_id['W1']['brief']) == ('某公司发新模型', '价格降了一半。')


def test_build_attaches_messages_per_source_topic(sandbox, issue):
    """一条内容由几条话题合成时，右栏原话按话题一段一块（parts 有几段）、每段内按时间排；消息表里没有的编号跳过；同一个链接只列一次。"""
    build(sandbox)
    by_id = {c['topic_id']: c for c in page_data(issue)[0]}
    lead = by_id['L1']
    assert [p['id'] for p in lead['parts']] == ['t01', 't02']
    assert [(m['s'], m['text']) for m in lead['msgs']] == [('t01', '基础版一个月九块'), ('t01', NASTY), ('t02', '年付打八折')]
    assert (lead['n'], lead['groups']) == (3, 2)
    assert lead['msgs'][1]['quote'].startswith('老王：基础版一个月九块')
    assert [m['t'] for m in lead['msgs']] == ['22:00', '22:01', '22:02']
    assert lead['links'] == [{'url': 'https://example.com/price', 'title': '价格页'}]
    assert len(by_id['T1']['parts']) == 1 and [m['text'] for m in by_id['T1']['msgs']] == ['我再看看']
    assert by_id['C1']['msgs'][0]['who'] == '群友', '没有昵称的发言人显示成「群友」'


def test_build_scrubs_codes_from_extraction_text(sandbox, issue):
    """整理阶段的标题、摘要里带着群友编号、群编号：上页面前抹掉（每段的小标题、没收项的标题和摘要）。"""
    build(sandbox)
    items, _, html = page_data(issue)
    by_id = {c['topic_id']: c for c in items}
    assert by_id['L1']['parts'][0]['h'] == '有人 在 群里说的定价'
    assert (by_id['t07']['title'], by_id['t07']['brief']) == ('有人 聊天气', '群里在闲聊，有人 说要降温')
    assert 'P001' not in json.dumps([{k: v for k, v in c.items() if k != 'msgs'} for c in items], ensure_ascii=False)


def test_chat_text_cannot_break_out_of_the_script(sandbox, issue):
    """聊天原文里的 </script> 不会提前结束页面脚本：生成的页面里 </script> 的个数和模板一样多，原文读回来一字不差。"""
    build(sandbox)
    items, _, html = page_data(issue)
    template = (WEB / 'reader.html').read_text(encoding='utf-8')
    assert html.count('</script>') == template.count('</script>')
    assert items[0]['msgs'][1]['text'] == NASTY


def script_end(html, start):
    """按 HTML 标准里 script 内容的三种状态，找出从 start 开始的脚本实际在哪结束（返回那个 </script> 的位置，没结束返回 -1）：
    普通；遇到 <!-- 之后（escaped）；<!-- 之后又遇到 <script（double escaped，这时的 </script> 只是退回 escaped，不结束脚本）；--> 回到普通。"""
    state = 0
    for m in re.finditer(r'<!--|-->|<script[\s/>]|</script[\s/>]', html[start:], re.I):
        tok = m[0].lower()
        if tok == '<!--':
            state = max(state, 1)
        elif tok == '-->':
            state = 0
        elif tok.startswith('<script'):
            state = 2 if state else 0
        elif state == 2:
            state = 1
        else:
            return start + m.start()
    return -1


def test_script_end_helper_matches_browser_behaviour():
    """上面这个小状态机自己的校验（对照过真浏览器）：只有「<!-- 之后又出现 <script」会把收尾的 </script> 吃掉。"""
    end = lambda body: script_end(f'<script>{body}</script><p>后面</p>', 8) == 8 + len(body)
    assert end('var a = 1;') and end('a = "<!-- x";') and end('b = "<script>"; a = "<!-- x";') and end('a = "<!-- x -->"; b = "<script>";')
    assert not end('a = "<!-- x"; b = "<script>";')


def test_html_comment_plus_script_tag_in_chat_cannot_swallow_the_closing_tag(sandbox, issue, put):
    """一条消息里有 <!--、后面另一条里有 <script>（开发群里贴代码很常见）：页面的数据脚本仍然在模板自己的 </script> 处结束。"""
    put(issue / 'work/messages.json', MESSAGES | {'G01-1': MESSAGES['G01-1'] | {'text': 'HTML 注释是 <!-- 开头的'}, 'G01-2': MESSAGES['G01-2'] | {'text': '然后写 <script> 标签'}})
    build(sandbox)
    html = (issue / 'reader.html').read_text(encoding='utf-8')
    assert script_end(html, html.index('const ITEMS = ')) == html.rindex('</script>')


def test_static_export_flag(sandbox, issue):
    """平时 META.static 是假；导出静态示例（WGD_STATIC=1）时是真，页面据此不去问本机网站。"""
    build(sandbox)
    assert page_data(issue)[1]['static'] is False
    build(sandbox, WGD_STATIC='1')
    assert page_data(issue)[1]['static'] is True


def test_period_navigation_lists_sibling_issues(sandbox, issue, put):
    """期数导航列出同一数据目录下出过页面的各期（新的在前、含这一期），1.x 的旧期指向它当时的中文文件名；没出页面的不列。"""
    put(sandbox.issues / '20261211晚' / '三栏阅读.html', '旧')
    put(sandbox.issues / '20261210' / 'reader.html', '新')
    (sandbox.issues / '20261209' / 'work').mkdir(parents=True)
    put(sandbox.issues / '.DS_Store', '')
    build(sandbox)
    assert page_data(issue)[1]['periods'] == [
        {'n': '20261212', 'href': '../20261212/reader.html'}, {'n': '20261211晚', 'href': '../20261211晚/三栏阅读.html'}, {'n': '20261210', 'href': '../20261210/reader.html'}]


def test_images_and_avatars_resolve_relative_to_the_page(sandbox, issue, put):
    """图片、头像的地址是相对页面的（页面挪到哪都能显示）；同一张图在两个群里各发一次只显示一张；有头像文件的发言人带上头像。"""
    put(issue / 'raw/images/a.jpg', b'same-bytes')
    put(issue / 'raw/images/b.jpg', b'same-bytes')
    avatar = hashlib.md5('wxid_老王'.encode()).hexdigest()[:12] + '.jpg'
    put(issue / 'raw/avatars' / avatar, b'avatar')
    put(issue / 'work/messages.json', MESSAGES | {'G01-1': MESSAGES['G01-1'] | {'image': 'a.jpg'}, 'G02-1': MESSAGES['G02-1'] | {'image': 'b.jpg'}})
    build(sandbox)
    items, meta, _ = page_data(issue)
    assert (meta['img_base'], meta['av_base']) == ('raw/images/', 'raw/avatars/')
    assert items[0]['imgs'] == ['a.jpg']
    assert items[0]['msgs'][0]['av'] == avatar and items[0]['msgs'][1]['av'] is None


def test_build_is_repeatable(sandbox, issue):
    """同样的输入再生成一次，页面一字不差。"""
    build(sandbox)
    first = (issue / 'reader.html').read_bytes()
    build(sandbox)
    assert (issue / 'reader.html').read_bytes() == first


# ---------- 今日交流（私聊内容）：单独一个 talk.js ----------
TALK_RAW = {'private': [{'name': '甲', 'context_before': [{'time': '12-10 23:50', 'me': True, 'text': '前一天说的'}],
                         'messages': [{'id': 'p1', 'time': '12-11 22:30', 'me': False, 'text': '明天聊 </script> 一下'}]}],
            'groups': [{'name': '甲群', 'messages': [{'id': 'g1', 'time': '12-11 22:40', 'sender': '老王', 'me': False, 'text': '@你 看看', 'context_before': []}]}]}


def test_talk_js_written_only_when_talk_ran(sandbox, issue, put):
    """跑过今日交流：私聊内容写进单独的 talk.js（不进 reader.html），里面的 </script> 同样转义；没跑过就没有这个文件。"""
    build(sandbox)
    assert not (issue / 'talk.js').exists()
    put(issue / 'private/talk.json', [{'who': '甲', 'what': '约了明天聊'}])
    put(issue / 'private/talk-raw.json', TALK_RAW)
    build(sandbox)
    js = (issue / 'talk.js').read_text(encoding='utf-8')
    assert js.startswith('window.CHAT = ') and js.rstrip().endswith(';') and '</script>' not in js
    chat = json.loads(js[len('window.CHAT = '):].rstrip().rstrip(';'))
    assert chat['rows'] == [{'who': '甲', 'what': '约了明天聊'}]
    assert [(s['kind'], s['name'], len(s['msgs'])) for s in chat['sessions']] == [('私聊', '甲', 2), ('群', '甲群', 1)]
    assert chat['sessions'][0]['msgs'][1]['text'] == '明天聊 </script> 一下'
    assert '约了明天聊' not in (issue / 'reader.html').read_text(encoding='utf-8')


def test_talk_js_removed_when_talk_is_switched_off(sandbox, issue, put):
    """配置里关掉今日交流以后重新生成：以前写的 talk.js 删掉，私聊内容不再留在页面旁边。"""
    put(issue / 'private/talk.json', [{'who': '甲', 'what': '约了明天聊'}])
    put(issue / 'private/talk-raw.json', TALK_RAW)
    build(sandbox)
    assert (issue / 'talk.js').exists()
    sandbox.write_config(extra='[talk]\nenabled = false\n')
    build(sandbox)
    assert not (issue / 'talk.js').exists()
    assert (issue / 'reader.html').exists()


def test_build_fails_loudly_without_draft(sandbox):
    """成稿结果还没有就生成页面：失败退出，不写一个空页面出来。"""
    sandbox.write_config()
    r = sandbox.run('-m', 'wgd.web.build', '20261213')
    assert r.returncode != 0
    assert not (sandbox.issues / '20261213' / 'reader.html').exists()


# ---------- 页面里的脚本语法（要本机有 node；没有就跳过） ----------
def check_scripts(html, tmp_path, label):
    """把页面里的内联 <script> 逐个交给 node --check。"""
    scripts = re.findall(r'<script>(.*?)</script>', html, re.S)
    assert scripts, f'{label} 里没找到内联脚本'
    for i, js in enumerate(scripts):
        f = tmp_path / f'{label}-{i}.js'
        f.write_text(js, encoding='utf-8')
        r = subprocess.run(['node', '--check', str(f)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f'{label} 第 {i + 1} 段脚本语法不对：\n{r.stderr[-1500:]}'


needs_node = pytest.mark.skipif(shutil.which('node') is None, reason='本机没有 node，跳过页面脚本的语法检查')


@needs_node
@pytest.mark.parametrize('page, placeholder, data', [('reader.html', '/*DATA*/', 'const ITEMS = [];\nconst META = {};'), ('index.html', '/*CFG*/', 'const CFG = {};')])
def test_page_templates_are_valid_javascript(tmp_path, page, placeholder, data):
    """两份页面模板里的脚本语法没问题（占位换成空数据）。"""
    html = (WEB / page).read_text(encoding='utf-8')
    assert html.count(placeholder) == 1, f'{page} 里的占位 {placeholder} 应该正好一处'
    check_scripts(html.replace(placeholder, data), tmp_path, page.split('.')[0])


@needs_node
def test_generated_reader_is_valid_javascript(sandbox, issue, tmp_path, put):
    """填进真数据（含 </script>、引号、行分隔符这些难缠的聊天原文）以后，生成的页面脚本语法仍然没问题。"""
    put(issue / 'private/talk.json', [{'who': '甲', 'what': NASTY}])
    put(issue / 'private/talk-raw.json', TALK_RAW)
    build(sandbox)
    check_scripts((issue / 'reader.html').read_text(encoding='utf-8'), tmp_path, 'generated')
    js = tmp_path / 'talk.js'
    shutil.copy(issue / 'talk.js', js)
    r = subprocess.run(['node', '--check', str(js)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
