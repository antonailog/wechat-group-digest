"""从 1.x 版搬过来（wgd.migrate）：停掉旧定时任务、中文键的配置转成新配置、中文目录和文件名改成英文、页面重新生成，并且可以重复跑。
launchctl 一律换成假的（见 launchctl 这个 fixture），HOME 指到临时目录：测试碰不到这台机器上真的定时任务。"""
import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from wgd import migrate

OLD_LABEL = 'local.wgd-test-nonexistent'
OLD_CONFIG = f'''# 1.x 的配置
["路径"]
"数据目录" = "../旧数据"

[tracememo]
"地址" = "http://127.0.0.1:7001/api/v1/"   # 本机 HTTP API 的地址
"token文件" = "~/.config/tracememo/旧token"

["群"]
"选群文件" = "选群.txt"

["我"]
"昵称" = ["一颗石头", "石头"]
"不读名单" = "不读名单.txt"

["今日交流"]
"开启" = false

["时间"]
"时区小时" = 9
"出报" = "06:30"
"起始" = "2026-11-01 06:30"

["模型"]
agy = "/opt/tools/agy-*/bin/agy"
gemini = "gemini-old-model"
claude = "/opt/tools/claude"
"核对模型" = "claude-old"

["定时"]
"标识" = "{OLD_LABEL}"
"日志" = "~/Library/Logs/old.log"

["网页"]
"端口" = 4399

["网络"]
"代理" = "http://127.0.0.1:7890"
'''
TEMPLATES = Path(migrate.__file__).resolve().parent / 'templates'


def tree(root):
    """目录树的快照：{相对路径: 文件内容 或 None（文件夹）}。"""
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None) for p in sorted(root.rglob('*'))}


@pytest.fixture
def launchctl(monkeypatch, tmp_path):
    """把 migrate 里起的 launchctl 换成假的（一律回「没有这个任务」）并记下参数，别的子进程照常起；HOME 指到临时目录。"""
    calls, real = [], subprocess.run

    def run(cmd, *a, **k):
        if cmd and cmd[0] == 'launchctl':
            calls.append(list(cmd[1:]))
            return subprocess.CompletedProcess(cmd, 3, b'', b'Boot-out failed: 3: No such process')
        return real(cmd, *a, **k)
    monkeypatch.setattr(migrate.subprocess, 'run', run)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    return calls


# ---------- rename_tree ----------
@pytest.fixture
def old_issue(tmp_path, put):
    d = tmp_path / '20261210'
    put(d / '原始消息/窗口.json', {'start': '2026-12-09 07:00', 'end': '2026-12-10 07:00'})
    put(d / '原始消息/图/a-1.jpg', b'img')
    put(d / '原始消息/头像/abc.jpg', b'av')
    put(d / '原始消息/某某 AI 交流群.jsonl', '{"id": 1}\n')
    put(d / '中间/消息表.json', {'G01-1': {}})
    put(d / '中间/花名册.json', {})
    put(d / '中间/图片抽字.json', {})
    put(d / '中间/整理结果.json', {'topics': []})
    put(d / '中间/写稿输入.xml', '<briefing_input/>')
    put(d / '中间/选编.json', {'_输入哈希': 'abc'})
    put(d / '中间/成稿.json', {'leads': []})
    put(d / '中间/分段/切段.json', {'segments': []})
    put(d / '中间/分段/S01.xml', '<segment_meta/>')
    put(d / '中间/分段/S01-结果.json', {})
    put(d / '中间/分段/S01-发出的提示词.md', '提示词')
    put(d / '中间/分段/S01-模型回答.md', '回答')
    put(d / '中间/选编/curate1-发出的提示词.md', '提示词')
    put(d / '中间/图片抽字/img-a-1.jpg-模型回答.md', '回答')
    put(d / '中间/写稿图/a-1.jpg', b'img')
    put(d / '私密/今日交流.json', [])
    put(d / '私密/今日交流-原始.json', {})
    put(d / '运行记录.json', {'期号': '20261210'})
    put(d / '三栏阅读.html', '旧页面')
    put(d / '今日交流.js', 'window.CHAT = {};')
    put(d / '备注.txt', '用户自己放的文件')
    return d


def test_rename_tree_maps_chinese_names_to_english(old_issue):
    """一期文件夹里 1.x 的中文目录名、文件名都改成 2.x 各步要读的英文名（从深到浅，不漏嵌套的），内容不变；旧页面先留着（新页面生成出来才删）。"""
    assert migrate.rename_tree(old_issue) == []
    assert set(tree(old_issue)) == {
        'raw', 'raw/window.json', 'raw/images', 'raw/images/a-1.jpg', 'raw/avatars', 'raw/avatars/abc.jpg', 'raw/某某 AI 交流群.jsonl',
        'work', 'work/messages.json', 'work/roster.json', 'work/ocr.json', 'work/topics.json', 'work/materials.xml', 'work/plan.json', 'work/draft.json',
        'work/segments', 'work/segments/segments.json', 'work/segments/S01.xml', 'work/segments/S01-result.json', 'work/segments/S01-prompt.md', 'work/segments/S01-response.md',
        'work/curate', 'work/curate/curate1-prompt.md', 'work/ocr', 'work/ocr/img-a-1.jpg-response.md', 'work/material-images', 'work/material-images/a-1.jpg',
        'private', 'private/talk.json', 'private/talk-raw.json', 'run.json', '三栏阅读.html', '今日交流.js', '备注.txt'}
    assert json.loads((old_issue / 'raw/window.json').read_text(encoding='utf-8'))['end'] == '2026-12-10 07:00'
    assert (old_issue / 'raw/images/a-1.jpg').read_bytes() == b'img'


def test_rename_tree_is_idempotent(old_issue):
    """改过名的文件夹再改一次：什么都不变。"""
    migrate.rename_tree(old_issue)
    before = tree(old_issue)
    assert migrate.rename_tree(old_issue) == []
    assert tree(old_issue) == before


def test_rename_tree_never_overwrites_existing_target(old_issue, put):
    """新名字已经有文件了（搬到一半又跑过新版）：不覆盖，旧文件留着，并在返回值里报出来让人处理。"""
    put(old_issue / '中间/draft.json', {'leads': ['新版写的']})
    stuck = migrate.rename_tree(old_issue)
    assert len(stuck) == 1 and stuck[0].endswith('成稿.json')
    assert json.loads((old_issue / 'work/draft.json').read_text(encoding='utf-8')) == {'leads': ['新版写的']}
    assert json.loads((old_issue / 'work/成稿.json').read_text(encoding='utf-8')) == {'leads': []}


# ---------- convert_config / copy_lists ----------
@pytest.fixture
def old_config(tmp_path, put):
    f = put(tmp_path / '旧仓库/配置/配置.toml', OLD_CONFIG)
    put(f.parent / '选群.txt', '111@chatroom\t甲群\n')
    put(f.parent / '不读名单.txt', 'wxid_x\t不读的人\n')
    return f


def test_convert_config_carries_every_setting(old_config, tmp_path):
    """1.x 的中文键配置转成新配置：tomllib 读得出来，每个值都搬到了对应的新键上；数据目录按旧配置文件的位置算成绝对路径。"""
    new_dir = tmp_path / 'new' / 'wgd'
    data, copied = migrate.convert_config(old_config, new_dir)
    cfg = tomllib.loads((new_dir / 'config.toml').read_text(encoding='utf-8'))
    assert data == (tmp_path / '旧仓库/旧数据').resolve()
    assert Path(cfg['paths']['data_dir']) == data
    assert cfg['tracememo'] == {'url': 'http://127.0.0.1:7001/api/v1/', 'token_file': '~/.config/tracememo/旧token'}
    assert cfg['me']['nicknames'] == ['一颗石头', '石头']
    assert cfg['talk']['enabled'] is False
    assert (cfg['schedule']['timezone_hours'], cfg['schedule']['run_at'], cfg['schedule']['start']) == (9, '06:30', '2026-11-01 06:30')
    assert (cfg['model']['claude'], cfg['model']['verify_model']) == ('/opt/tools/claude', 'claude-old')
    assert cfg['model']['agy'] == {'command': '/opt/tools/agy-*/bin/agy', 'model': 'gemini-old-model'}
    assert cfg['model']['backend'] == 'agy', '1.x 只有 agy 一条通道'
    assert cfg['web']['port'] == 4399
    assert cfg['network']['proxy'] == 'http://127.0.0.1:7890'
    assert sorted(copied) == ['blocklist.txt', 'groups.txt']


def test_convert_config_copies_list_files(old_config, tmp_path):
    """选群名单、不读名单拷到新配置旁边，改成新配置默认找的文件名。"""
    new_dir = tmp_path / 'new'
    migrate.convert_config(old_config, new_dir)
    cfg = tomllib.loads((new_dir / 'config.toml').read_text(encoding='utf-8'))
    assert (new_dir / cfg['groups']['file']).read_text(encoding='utf-8') == '111@chatroom\t甲群\n'
    assert (new_dir / cfg['me']['blocklist']).read_text(encoding='utf-8') == 'wxid_x\t不读的人\n'


def test_copy_lists_replaces_init_samples_but_not_edited_files(old_config, tmp_path):
    """新位置的名单如果还是 wgd init 放的样例就换成旧名单；用户已经改过的不覆盖。返回值只列真拷了的。"""
    new_dir = tmp_path / 'new'
    new_dir.mkdir()
    (new_dir / 'groups.txt').write_bytes((TEMPLATES / 'groups.txt').read_bytes())
    (new_dir / 'blocklist.txt').write_text('wxid_y\t我在新版里填的\n', encoding='utf-8')
    old = tomllib.loads(old_config.read_text(encoding='utf-8'))
    assert migrate.copy_lists(old, old_config, new_dir) == ['groups.txt']
    assert (new_dir / 'groups.txt').read_text(encoding='utf-8') == '111@chatroom\t甲群\n'
    assert (new_dir / 'blocklist.txt').read_text(encoding='utf-8') == 'wxid_y\t我在新版里填的\n'


def test_copy_lists_without_old_files_copies_nothing(tmp_path, put):
    """旧配置旁边没有名单文件：什么都不拷，也不报错。"""
    old = put(tmp_path / 'old/配置.toml', '["路径"]\n"数据目录" = "数据"\n')
    (tmp_path / 'new').mkdir()
    assert migrate.copy_lists(tomllib.loads(old.read_text(encoding='utf-8')), old, tmp_path / 'new') == []
    assert list((tmp_path / 'new').iterdir()) == []


def test_convert_config_keeps_template_comments(old_config, tmp_path):
    """新配置是在模板上换值，模板里教人怎么填的注释还在（包括被换了值的那一行后面的）。"""
    migrate.convert_config(old_config, tmp_path / 'new')
    text = (tmp_path / 'new' / 'config.toml').read_text(encoding='utf-8')
    assert text.count('#') == (TEMPLATES / 'config.toml').read_text(encoding='utf-8').count('#')
    port_line = next(l for l in text.split('\n') if l.startswith('port = '))
    assert port_line.startswith('port = 4399') and '#' in port_line


def test_convert_config_fills_defaults_for_missing_keys(tmp_path, put):
    """旧配置只写了数据目录（绝对路径）：其余用默认值，新配置照样读得出来。"""
    old = put(tmp_path / 'old' / '配置.toml', f'["路径"]\n"数据目录" = "{tmp_path / "数据"}"\n')
    data, copied = migrate.convert_config(old, tmp_path / 'new')
    cfg = tomllib.loads((tmp_path / 'new' / 'config.toml').read_text(encoding='utf-8'))
    assert data == tmp_path / '数据' and Path(cfg['paths']['data_dir']) == data and copied == []
    assert (cfg['schedule']['run_at'], cfg['schedule']['timezone_hours'], cfg['web']['port'], cfg['talk']['enabled']) == ('07:00', 8, 4360, True)
    assert cfg['network']['proxy'] == '' and cfg['me']['nicknames'] == []


# ---------- main：整个数据目录搬一遍 ----------
DRAFT = {'issue': '12月10日 周四', 'today': '', '_输入哈希': 'h1', 'leads': [{'id': 'L1', 'sources': ['t01'], 'title': '旧头条', 'lede': '导语', 'points': [], 'views': []}],
         'calendar': [], 'threads': [], 'notes': [], 'news': [], 'dropped': []}


def old_daily_issue(put, d, draft=DRAFT):
    """一期 1.x 后期「每天一期」格式的数据（中文文件名），够重新生成页面用。"""
    put(d / '原始消息/窗口.json', {'start': '2026-12-09 06:30', 'end': '2026-12-10 06:30'})
    put(d / '原始消息/图/a.jpg', b'img')
    put(d / '中间/成稿.json', draft)
    put(d / '中间/选编.json', {'leads': [], '_输入哈希': 'h0'})
    put(d / '中间/分段/S01-结果.json', {'topics': [], '_输入哈希': 'h2'})
    put(d / '中间/整理结果.json', {'topics': [{'topic_id': 't01', 'headline': '旧话题', 'topic_summary': '摘要', 'msg_ids': ['G01-1']}]})
    put(d / '中间/消息表.json', {'G01-1': {'g': 'G01', 'group': '甲群', 't': '12-09 22:00:00', 'ts': 1796824800, 'sender': '老王', 'sender_id': 'wxid_w', 'text': '旧消息'}})
    put(d / '中间/花名册.json', {'P001': {}})
    put(d / '中间/选编/curate1-发出的提示词.md', '提示词')
    put(d / '三栏阅读.html', '1.x 生成的页面')
    put(d / '今日交流.js', 'window.CHAT = {};')
    put(d / '运行记录.json', {'期号': d.name, '时间窗': ['2026-12-09 06:30', '2026-12-10 06:30'], '开始': '2026-12-10 06:30:02', '结束': '2026-12-10 07:10:00',
                              '步骤': [{'步骤': '导出原始消息', '结果': '成功', '秒': 12, '输出末尾': ['3 个群']}, {'步骤': '联网核对', '结果': '跳过（没配核对模型）'},
                                     {'步骤': '今日交流', '结果': '失败（退出码 1），跳过接着跑', '秒': 3}, {'步骤': '成稿', '结果': '失败（退出码 2）', '秒': 40}],
                              '结果': {'条数': 1, '头条': 1, '日程': 0, '主题': 0, '速记': 0, '外部消息': 0, '没收': 0, '用整理结果顶上的': [], '退回后仍不合格': 0, '不认识的键': 9}})


@pytest.fixture
def old_install(tmp_path, put, monkeypatch, launchctl):
    """一套 1.x 的安装：配置 + 数据目录（一期每天一期格式的、一期晚报、定时状态、多报少报）。新配置的位置指到临时目录。"""
    cfg = put(tmp_path / 'old/配置/配置.toml', OLD_CONFIG.replace('"../旧数据"', '"../数据"').replace('"开启" = false', '"开启" = true'))
    put(cfg.parent / '选群.txt', '111@chatroom\t甲群\n')
    data = tmp_path / 'old/数据'
    old_daily_issue(put, data / '期/20261210')
    o = data / '期/20261209晚'
    put(o / '中间/写稿结果.json', {'items': []})
    put(o / '三栏阅读.html', '旧版晚报')
    put(o / '运行记录.json', {'期号': '20261209晚', '结束': 'x'})
    put(data / '定时状态.json', {'2026-12-09 06:30': {'期号': '20261210', '次数': 1, '上次': 1796850000.5}})
    put(data / '偏好.jsonl', json.dumps({'t': '2026-12-10 08:00:00', '期': '20261210', 'id': 'L1', '块': 'leads', '标题': '旧头条', '评': 'more'}, ensure_ascii=False) + '\n'
        + json.dumps({'t': '2026-12-10 08:01:00', '期': '20261210', 'id': 'N2', '块': 'notes', '标题': '旧速记', '评': 'less'}, ensure_ascii=False) + '\n')
    new_cfg = tmp_path / 'new/wgd/config.toml'
    monkeypatch.setenv('WGD_CONFIG', str(new_cfg))
    monkeypatch.delenv('PYTHONPATH', raising=False)   # 重新生成页面的子进程要自己找得到 wgd，不靠外面设好的 PYTHONPATH
    return cfg, new_cfg, data


def test_main_stops_old_scheduled_jobs_first(old_install, launchctl, tmp_path, put):
    """搬之前先停掉旧配置里写的那两个定时任务（出报的、网站的）并删掉它们的 plist，免得旧任务用旧脚本再出一遍；别的任务不碰。"""
    old_cfg, _, _ = old_install
    agents = tmp_path / 'home/Library/LaunchAgents'
    put(agents / f'{OLD_LABEL}.plist', '<plist/>')
    put(agents / f'{OLD_LABEL}-web.plist', '<plist/>')
    put(agents / 'com.example.other.plist', '<plist/>')
    migrate.main([str(old_cfg)])
    assert [c[0] for c in launchctl] == ['bootout', 'bootout']
    assert [c[1].split('/')[-1] for c in launchctl] == [OLD_LABEL, f'{OLD_LABEL}-web']
    assert [p.name for p in agents.iterdir()] == ['com.example.other.plist']


def test_main_moves_everything(old_install):
    """搬一遍：写出新配置；期/ 改名 issues/；每天一期的那期文件名改成英文、各层记哈希的键换成新的、页面用新版重新生成、旧页面删掉。"""
    old_cfg, new_cfg, data = old_install
    migrate.main([str(old_cfg)])
    assert tomllib.loads(new_cfg.read_text(encoding='utf-8'))['schedule']['run_at'] == '06:30'
    assert (new_cfg.parent / 'groups.txt').read_text(encoding='utf-8') == '111@chatroom\t甲群\n'
    assert not (data / '期').exists()
    d = data / 'issues/20261210'
    assert {p.name for p in d.iterdir()} == {'raw', 'work', 'private', 'run.json', 'reader.html'}
    assert (d / 'raw/images/a.jpg').read_bytes() == b'img'
    draft = json.loads((d / 'work/draft.json').read_text(encoding='utf-8'))
    assert draft['_input_hash'] == 'h1' and '_输入哈希' not in draft and draft['leads'][0]['title'] == '旧头条'
    assert json.loads((d / 'work/plan.json').read_text(encoding='utf-8'))['_input_hash'] == 'h0'
    assert json.loads((d / 'work/segments/S01-result.json').read_text(encoding='utf-8'))['_input_hash'] == 'h2'
    html = (d / 'reader.html').read_text(encoding='utf-8')
    assert 'const ITEMS = ' in html and '旧头条' in html and '1.x 生成的页面' not in html


def test_main_converts_run_record(old_install):
    """运行记录换成新版的键和写法：本机网站、定时任务认得出这一期已经出完、几条。"""
    old_cfg, _, data = old_install
    migrate.main([str(old_cfg)])
    run = json.loads((data / 'issues/20261210/run.json').read_text(encoding='utf-8'))
    assert (run['issue'], run['window'], run['started'], run['finished']) == ('20261210', ['2026-12-09 06:30', '2026-12-10 06:30'], '2026-12-10 06:30:02', '2026-12-10 07:10:00')
    assert run['steps'] == [{'name': '导出原始消息', 'status': 'ok', 'seconds': 12, 'tail': ['3 个群']}, {'name': '联网核对', 'status': 'skipped'},
                            {'name': '今日交流', 'status': 'failed (exit 1), skipped', 'seconds': 3}, {'name': '成稿', 'status': 'failed (exit 2)', 'seconds': 40}]
    assert run['result'] == {'items': 1, 'leads': 1, 'calendar': 0, 'threads': 0, 'notes': 0, 'news': 0, 'dropped': 0, 'fallback': [], 'problems_left': 0}


def test_main_leaves_legacy_issues_untouched(old_install):
    """早报、晚报（期号带早、晚）原样不动：文件名还是中文的，网站按旧格式读。"""
    old_cfg, _, data = old_install
    before = tree(data / '期/20261209晚')
    migrate.main([str(old_cfg)])
    assert tree(data / 'issues/20261209晚') == before


def test_main_converts_schedule_state_and_feedback(old_install):
    """定时状态、多报少报的记录换成新文件名和新键，旧文件不留。"""
    old_cfg, _, data = old_install
    migrate.main([str(old_cfg)])
    assert json.loads((data / 'schedule-state.json').read_text(encoding='utf-8')) == {'2026-12-09 06:30': {'issue': '20261210', 'tries': 1, 'last': 1796850000.5}}
    rows = [json.loads(l) for l in (data / 'feedback.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows == [{'t': '2026-12-10 08:00:00', 'issue': '20261210', 'id': 'L1', 'block': 'leads', 'title': '旧头条', 'rating': 'more'},
                    {'t': '2026-12-10 08:01:00', 'issue': '20261210', 'id': 'N2', 'block': 'notes', 'title': '旧速记', 'rating': 'less'}]
    assert not (data / '定时状态.json').exists() and not (data / '偏好.jsonl').exists()


def test_main_twice_changes_nothing_the_second_time(old_install, tmp_path):
    """重复跑不出错，第二遍什么都不改：配置不动、文件不动、多报少报不会翻倍。"""
    old_cfg, _, _ = old_install
    migrate.main([str(old_cfg)])
    before = tree(tmp_path)
    migrate.main([str(old_cfg)])
    assert tree(tmp_path) == before


def test_main_keeps_old_page_when_new_page_cannot_be_built(old_install, put):
    """新页面生成不出来（成稿结果是坏的）：旧页面留着还能看，命令以失败退出并说是哪一期；问题修好后再跑一遍就接着搬完。"""
    old_cfg, _, data = old_install
    put(data / '期/20261210/中间/成稿.json', {'issue': '只有报头，没有各块'})
    with pytest.raises(SystemExit) as e:
        migrate.main([str(old_cfg)])
    d = data / 'issues/20261210'
    assert e.value.code not in (0, None) and '20261210' in str(e.value.code)
    assert (d / '三栏阅读.html').read_text(encoding='utf-8') == '1.x 生成的页面' and (d / '今日交流.js').exists()
    assert not (d / 'reader.html').exists()
    put(d / 'work/draft.json', DRAFT)
    migrate.main([str(old_cfg)])
    assert (d / 'reader.html').exists() and not (d / '三栏阅读.html').exists() and not (d / '今日交流.js').exists()


def test_main_merges_into_existing_issues_dir(old_install, put):
    """期/ 和 issues/ 都在（搬到一半，或者新版已经出过几期）：issues/ 里没有的那几期挪过去，已经有的两边都不动。"""
    old_cfg, _, data = old_install
    old_daily_issue(put, data / '期/20261208')
    put(data / 'issues/20261208/reader.html', '新版已经出过的这一期')
    put(data / 'issues/20261211/reader.html', '新版出的')
    migrate.main([str(old_cfg)])
    assert sorted(p.name for p in (data / 'issues').iterdir()) == ['20261208', '20261209晚', '20261210', '20261211']
    assert (data / 'issues/20261210/work/draft.json').exists()
    assert (data / 'issues/20261208/reader.html').read_text(encoding='utf-8') == '新版已经出过的这一期'
    assert [p.name for p in (data / '期').iterdir()] == ['20261208'] and (data / '期/20261208/中间/成稿.json').exists()
    assert (data / 'issues/20261211/reader.html').read_text(encoding='utf-8') == '新版出的'


def test_main_keeps_existing_new_config(old_install, put):
    """新配置已经有了（用户先跑过 wgd init 并改过）：配置不覆盖，名单还是样例的话换成旧名单；搬的仍然是旧配置里写的那个数据目录。"""
    old_cfg, new_cfg, data = old_install
    put(new_cfg, '[paths]\ndata_dir = "别处的数据"\n# 用户自己改过的配置\n')
    (new_cfg.parent / 'groups.txt').write_bytes((TEMPLATES / 'groups.txt').read_bytes())
    migrate.main([str(old_cfg)])
    assert '用户自己改过的配置' in new_cfg.read_text(encoding='utf-8')
    assert (new_cfg.parent / 'groups.txt').read_text(encoding='utf-8') == '111@chatroom\t甲群\n'
    assert (data / 'issues/20261210/reader.html').exists()
    assert not (new_cfg.parent / '别处的数据').exists()


@pytest.mark.parametrize('argv', [[], ['a.toml', 'b.toml'], ['没有这个文件.toml']])
def test_main_wrong_arguments_shows_usage(argv, tmp_path, monkeypatch, launchctl):
    """参数不对（没给、给多了、文件不存在）：打印用法退出，什么都不动（连旧定时任务也不碰）。"""
    monkeypatch.setenv('WGD_CONFIG', str(tmp_path / 'new/config.toml'))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as e:
        migrate.main(argv)
    assert 'wgd migrate' in str(e.value.code)
    assert list(tmp_path.iterdir()) == [] and launchctl == []
