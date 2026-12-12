"""wgd.common 里不靠模型、不靠微信的部分：从回答里取 JSON、认编号和抹编号、读名单、选群、提示词、路径、一期的目录。"""
import json
import os
import stat
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

import wgd
from wgd import common

CODES = {'P013', 'G02'}   # 这一期真有的编号
PROMPTS = ('extract', 'merge', 'curate', 'write', 'verify', 'talk', 'ocr')


# ---------- extract_json ----------
def test_extract_json_reads_fenced_block():
    """回答里带说明文字和一个 ```json 代码块时，取代码块里的 JSON。"""
    assert common.extract_json('整理好了：\n```json\n{"a": 1, "b": ["x"]}\n```\n以上。') == {'a': 1, 'b': ['x']}


def test_extract_json_reads_unlabelled_block():
    """代码块没写 json 也认。"""
    assert common.extract_json('```\n{"a": 2}\n```') == {'a': 2}


def test_extract_json_reads_bare_object():
    """没有代码块时取最外层的 {…}，前后的客套话不影响。"""
    assert common.extract_json('好的，结果是 {"a": {"b": 3}} 请查收') == {'a': {'b': 3}}


def test_extract_json_takes_last_block():
    """模型先写一版又改了一版时，以最后一个代码块为准。"""
    assert common.extract_json('```json\n{"v": 1}\n```\n改一下：\n```json\n{"v": 2}\n```') == {'v': 2}


def test_extract_json_reads_multiline_block():
    """多行的 JSON、字符串里带大括号都能取出来。"""
    body = '```json\n{\n  "title": "用 {x} 占位",\n  "n": [1, 2]\n}\n```'
    assert common.extract_json(body) == {'title': '用 {x} 占位', 'n': [1, 2]}


@pytest.mark.parametrize('body', ['', '我做不到', '```json\n{"a": \n```', '{"a": 1'])
def test_extract_json_raises_on_garbage(body):
    """回答里没有能读的 JSON 时抛 ValueError（调用方靠它判断「这次没拿到」），不返回半截结果。"""
    with pytest.raises(ValueError):
        common.extract_json(body)


def test_extract_json_ignores_other_language_block_before_json():
    """JSON 代码块前面还有一个 ```text 代码块（比如模型先贴了一段草稿）时，仍然取到最后那个 JSON 代码块。"""
    body = '先打个草稿：\n```text\n草稿\n```\n正式结果：\n```json\n{"a": 1}\n```\n'
    assert common.extract_json(body) == {'a': 1}


# ---------- find_codes / scrub_codes ----------
@pytest.mark.parametrize('text, found, scrubbed', [
    ('P013 说 G02 群里在聊', ['P013', 'G02'], '有人 说 群里在聊'),
    ('G02 群里有人说', ['G02'], '群里有人说'),
    ('G02群内讨论', ['G02'], '群里讨论'),
    ('G02 的讨论', ['G02'], '群里的讨论'),
    ('按P013的说法', ['P013'], '按有人的说法'),
])
def test_codes_of_this_issue_are_found_and_scrubbed(text, found, scrubbed):
    """这一期真有的群友编号换成「有人」、群编号（连同后面的「群 / 里 / 内」）换成「群里」。"""
    assert common.find_codes(text, CODES) == found
    assert common.scrub_codes(text, CODES) == scrubbed
    assert common.find_codes(scrubbed, CODES) == [], '抹过以后不该再认出编号'


@pytest.mark.parametrize('text', [
    'G20 峰会开幕',              # 两位数的 G 开头名词，后面不是「群 / 里 / 内 / 中 / 的」
    'Tesla P100 很快',           # P100 不在这一期的编号表里
    'GPT-4 发布，GPT4 也行',
    'P999 和 G07 群里都没这回事',  # 形状像编号，但这一期没有
    'XP013、P0130、AG02 群',      # 前后粘着别的字母数字
    '在 G02 讨论',               # 群编号后面没跟「群 / 里 / 内 / 中 / 的」，不敢断定是群
])
def test_lookalikes_are_left_alone(text):
    """长得像编号但不是这一期编号的词（产品型号、G20、GPT-4）原样留着，不误伤。"""
    assert common.find_codes(text, CODES) == []
    assert common.scrub_codes(text, CODES) == text


def test_g20_summit_survives_even_when_g20_is_a_group_code():
    """就算这一期真有 G20 这个群，「G20 峰会」也不动；「G20 的议程」这种说法才当成群。"""
    assert common.find_codes('G20 峰会开幕', {'G20'}) == []
    assert common.scrub_codes('G20 峰会开幕', {'G20'}) == 'G20 峰会开幕'


def test_p100_is_scrubbed_only_when_it_is_a_real_code():
    """同一句「Tesla P100」：P100 是这一期的群友编号才抹。"""
    assert common.scrub_codes('Tesla P100', CODES) == 'Tesla P100'
    assert common.scrub_codes('Tesla P100', CODES | {'P100'}) == 'Tesla 有人'


@pytest.mark.parametrize('text', [None, ''])
def test_codes_tolerate_empty_text(text):
    """字段是空的（None、空串）时不报错。"""
    assert common.find_codes(text, CODES) == []
    assert common.scrub_codes(text, CODES) == ''


# ---------- read_list / selected_groups ----------
def test_read_list_parses_tab_separated_lines(tmp_path):
    """名单一行一个「wxid<Tab>说明」：# 开头的注释和空行跳过，第三列起忽略，没写说明的给空串。"""
    f = tmp_path / '名单.txt'
    f.write_text('# 注释\n\n111@chatroom\t甲群\t# 最近 7 天 20 条\n222@chatroom\t 乙群 \nwxid_x\n', encoding='utf-8')
    assert common.read_list(f) == {'111@chatroom': '甲群', '222@chatroom': '乙群', 'wxid_x': ''}


def test_read_list_missing_file_is_empty(tmp_path):
    """名单文件不存在当成空名单，不报错。"""
    assert common.read_list(tmp_path / '没有.txt') == {}


def test_read_list_relative_to_config_dir(tmp_path, monkeypatch):
    """配置里写的相对路径按配置文件所在目录算。"""
    monkeypatch.setattr(common, 'CONFIG_FILE', tmp_path / 'config.toml')
    (tmp_path / 'blocklist.txt').write_text('wxid_a\t不读的人\n', encoding='utf-8')
    assert common.read_list('blocklist.txt') == {'wxid_a': '不读的人'}


@pytest.fixture
def groups_file(tmp_path, monkeypatch):
    """让配置的选群名单指到这个测试自己的文件。"""
    f = tmp_path / 'groups.txt'
    monkeypatch.setitem(common.CFG, 'groups', {'file': str(f)})
    return f


def test_selected_groups_basic(groups_file):
    """选群名单 → (wxid, 群名, 导出文件名)；没写群名的用 wxid 当名字；文件名里的 / : 这类字符换成下划线。"""
    groups_file.write_text('111@chatroom\t甲群\n222@chatroom\n333@chatroom\tAI/产品: 交流\n', encoding='utf-8')
    assert common.selected_groups() == [('111@chatroom', '甲群', '甲群'), ('222@chatroom', '222@chatroom', '222@chatroom'), ('333@chatroom', 'AI/产品: 交流', 'AI_产品_ 交流')]


def test_selected_groups_disambiguates_same_name(groups_file):
    """两个群重名时，导出文件名各带上 wxid 的前 6 位，免得后导出的盖掉先导出的；不重名的不加后缀。"""
    groups_file.write_text('11111111@chatroom\t同名群\n22222222@chatroom\t同名群\n33333333@chatroom\t别的群\n', encoding='utf-8')
    rows = common.selected_groups()
    assert [r[1] for r in rows] == ['同名群', '同名群', '别的群']
    assert [r[2] for r in rows] == ['同名群-111111', '同名群-222222', '别的群']


def test_selected_groups_empty_without_file(groups_file):
    """还没建选群名单时是空列表。"""
    assert common.selected_groups() == []


def test_selected_groups_file_names_never_collide(groups_file):
    """不管群名怎么起，每个群的导出文件名都不一样。"""
    groups_file.write_text('11111111@chatroom\tAI/产品\n22222222@chatroom\tAI:产品\n', encoding='utf-8')
    stems = [r[2] for r in common.selected_groups()]
    assert len(set(stems)) == len(stems)


# ---------- load_prompt ----------
@pytest.mark.parametrize('name', PROMPTS)
def test_every_prompt_loads_without_placeholders(name):
    """七份提示词都读得出来，读出来以后没有残留的 {{占位}}。"""
    text = common.load_prompt(name)
    assert text.strip()
    assert '{{' not in text and '}}' not in text


def test_prompts_carry_reader_profile_from_config():
    """提示词里的读者画像、读者认识的名字来自配置 [reader]，不是写死的默认值。"""
    assert '做测试的读者，关心守恒和回归' in common.load_prompt('curate')
    write = common.load_prompt('write')
    assert '做测试的读者，关心守恒和回归' in write
    assert '甲工具、乙工具' in write


# ---------- resolve_path / find_command ----------
def test_resolve_path(tmp_path, monkeypatch):
    """配置里的路径：绝对路径原样，~ 展开成家目录，相对路径按配置文件所在目录算。"""
    monkeypatch.setattr(common, 'CONFIG_FILE', tmp_path / 'cfg' / 'config.toml')
    assert common.resolve_path('/var/x/y') == Path('/var/x/y')
    assert common.resolve_path('~/wgd-data') == Path.home() / 'wgd-data'
    assert common.resolve_path('data/sub') == (tmp_path / 'cfg' / 'data' / 'sub').resolve()
    assert common.resolve_path(tmp_path / 'a') == tmp_path / 'a'


def test_find_command(tmp_path):
    """命令可以写全路径、带 * 的通配路径（按版本号挑最新的，1.10 比 1.9 新）；找不到返回 None。"""
    for ver in ('1.9.0', '1.10.2', '1.2.30'):
        f = tmp_path / f'tool-{ver}' / 'bin' / 'agy'
        f.parent.mkdir(parents=True)
        f.write_text('#!/bin/sh\n')
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    assert common.find_command(tmp_path / 'tool-1.9.0' / 'bin' / 'agy') == str(tmp_path / 'tool-1.9.0' / 'bin' / 'agy')
    assert common.find_command(str(tmp_path / 'tool-*' / 'bin' / 'agy')) == str(tmp_path / 'tool-1.10.2' / 'bin' / 'agy')
    assert common.find_command(tmp_path / 'nowhere' / 'agy') is None
    assert common.find_command(str(tmp_path / 'none-*' / 'agy')) is None
    assert common.find_command('wgd-no-such-command-xyz') is None


# ---------- module_cmd ----------
def test_module_cmd_runs_package_module_without_install(tmp_path, monkeypatch):
    """起子进程跑包里的模块：用当前这个 Python、不把当前目录混进模块搜索路径，并且不靠包已经安装或外面设好的 PYTHONPATH 也找得到 wgd。"""
    monkeypatch.delenv('PYTHONPATH', raising=False)
    cmd, env = common.module_cmd('wgd.cli', '--version')
    assert cmd[0] == sys.executable and cmd[-3:] == ['-m', 'wgd.cli', '--version']
    r = subprocess.run(cmd, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == wgd.__version__


def test_module_cmd_keeps_existing_pythonpath(monkeypatch):
    """原来设着的 PYTHONPATH 不丢（排在包目录后面），别的环境变量原样带上。"""
    monkeypatch.setenv('PYTHONPATH', '/some/where/else')
    monkeypatch.setenv('WGD_TEST_MARK', 'x')
    _, env = common.module_cmd('wgd.cli')
    parts = env['PYTHONPATH'].split(os.pathsep)
    assert parts[-1] == '/some/where/else' and len(parts) == 2 and (Path(parts[0]) / 'wgd' / '__init__.py').exists()
    assert env['WGD_TEST_MARK'] == 'x'


# ---------- Issue ----------
def test_issue_directory_layout(data_dir):
    """一期的目录：issues/<期号>/ 下 raw、work、private 三个文件夹建好，图片和头像在 raw 里。"""
    P = common.Issue('20261212')
    assert P.name == '20261212'
    assert P.root == data_dir / 'issues' / '20261212'
    assert (P.raw, P.work, P.private) == (P.root / 'raw', P.root / 'work', P.root / 'private')
    assert all(d.is_dir() for d in (P.raw, P.work, P.private))
    assert (P.images, P.avatars) == (P.raw / 'images', P.raw / 'avatars')
    common.Issue('20261212')   # 再建一次不报错（各步都是这样拿目录的）


def test_issue_window_uses_configured_timezone(make_issue):
    """时间窗从 raw/window.json 读，带上配置里的时区（东八区）。"""
    start, end = make_issue('20261212', '2026-12-11 21:00', '2026-12-12 07:00').window()
    assert (start.year, start.month, start.day, start.hour, start.minute) == (2026, 12, 11, 21, 0)
    assert end - start == timedelta(hours=10)
    assert start.utcoffset() == end.utcoffset() == timedelta(hours=8)


# ---------- read_json / write_json ----------
def test_json_roundtrip_and_default(tmp_path):
    """写出去的 JSON 中文不转义、能原样读回；文件不存在时给了默认值就用默认值，没给就报错。"""
    f = tmp_path / 'a.json'
    common.write_json(f, {'标题': '中文', 'n': [1, 2]})
    assert '中文' in f.read_text(encoding='utf-8')
    assert common.read_json(f) == {'标题': '中文', 'n': [1, 2]}
    assert common.read_json(tmp_path / 'none.json', {}) == {}
    assert common.read_json(f, {}) == json.loads(f.read_text(encoding='utf-8'))
    with pytest.raises(FileNotFoundError):
        common.read_json(tmp_path / 'none.json')


# ---------- 开跑前自检（进程内这份配置是 api 通道） ----------
def test_preflight_passes_for_api_backend_with_key(fake_api):
    """api 通道配了地址、模型、key 文件，又不需要 TraceMemo 时，自检没有问题。"""
    assert common.preflight(need_tracememo=False) == []


def test_preflight_reports_tracememo_down_then_up(fake_api):
    """TraceMemo 连不上时自检说出来；连得上就不提，并且请求带着 token 文件里的 token。"""
    problems = common.preflight()
    assert len(problems) == 1 and 'TraceMemo' in problems[0]
    fake_api.tracememo_up = True
    assert common.preflight() == []
    assert fake_api.tm_requests[-1]['path'].startswith('/tm/recent_chat')
    assert fake_api.tm_requests[-1]['auth'] == 'Bearer test-token'
