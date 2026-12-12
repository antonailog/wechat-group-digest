"""预处理和切段的冒烟测试：手造一小份原始消息（raw/<群>.jsonl、work/ocr.json），用子进程跑这两步，看产出文件的形状。
这两步只用代码、不调模型；它们的产出（messages.json、roster.json、segments/）是后面每一步的输入。"""
import json
from datetime import datetime, timedelta, timezone

import pytest

NAME = '20261212'
T0 = int(datetime(2026, 12, 11, 22, 0, tzinfo=timezone(timedelta(hours=8))).timestamp())
LONG = '这是一段在两个群里都发了一遍的长通知：周六下午两点在海淀有一场线下交流，名额三十人，先到先得。'


def row(id, sec, sender, text, type='普通文本', **more):
    t = datetime.fromtimestamp(T0 + sec, timezone(timedelta(hours=8)))
    return {'id': id, 'ts': T0 + sec, 't': t.strftime('%m-%d %H:%M:%S'), 'sender': sender, 'sender_id': f'wxid_{sender}' if sender else '', 'type': type, 'text': text, **more}


GROUP_A = [
    row(1, 0, '老王', '今晚聊聊新工具的定价，有人试过吗'),
    row(2, 60, '小李', '试过，一个月九块', type='引用消息', quote={'sender': '老王', 'text': '今晚聊聊新工具的定价，有人试过吗'}),
    row(3, 120, '老王', '', type='图片', image='a-3.jpg'),
    row(4, 130, '老王', '价格表见上图 @小李 你看看'),
    row(5, 200, '', '"老王"邀请"小张"加入了群聊', type='系统消息'),
    row(6, 210, '小李', '', type='表情包'),
    row(7, 300, '小张', '', type='公众号链接', link={'title': '定价指南', 'url': 'https://mp.weixin.qq.com/s?__biz=A1&mid=2&idx=1&sn=abc&chksm=tracking&scene=21', 'desc': '讲定价的'}),
    row(8, 360, '小张', LONG),
]
GROUP_B = [
    row(1, 400, '小张', LONG),
    row(2, 460, '小赵', '收到', type='引用消息', quote={'sender': '路人', 'text': '昨天那条通知'}),
    row(3, 500, '小张', '到时候见'),
]


def jsonl(rows):
    return ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)


@pytest.fixture
def issue(sandbox, put):
    sandbox.write_config()
    (sandbox.config_dir / 'groups.txt').write_text('111@chatroom\tAI/产品群\n222@chatroom\t乙群\n', encoding='utf-8')
    d = sandbox.issues / NAME
    put(d / 'raw/window.json', {'start': '2026-12-11 21:00', 'end': '2026-12-12 07:00'})
    put(d / 'raw/AI_产品群.jsonl', jsonl(GROUP_A))   # 导出时群名里的 / 换成了下划线
    put(d / 'raw/乙群.jsonl', jsonl(GROUP_B))
    put(d / 'raw/images/a-3.jpg', b'\xff\xd8\xff\xe0price-table')
    put(d / 'work/ocr.json', {'a-3.jpg': {'w': 800, 'h': 600, 'status': 'readable', 'img_kind': 'chart_table', 'summary': '两档价格表', 'ocr_text': '基础版 9 元\n专业版 29 元'}})
    return d


def run_step(sandbox, module, name=NAME):
    r = sandbox.run('-m', f'wgd.pipeline.{module}', name)
    assert r.returncode == 0, r.stderr[-2000:]
    return r


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def test_preprocess_builds_message_table_and_roster(sandbox, issue):
    """预处理：系统消息和纯表情滤掉，其余每条进消息表（按「群编号-消息号」编号，带后面各步要用的字段）；发言人按发言条数编号进花名册。"""
    run_step(sandbox, 'preprocess')
    table, roster = load(issue / 'work/messages.json'), load(issue / 'work/roster.json')
    assert set(table) == {'G01-1', 'G01-2', 'G01-3', 'G01-4', 'G01-7', 'G01-8', 'G02-1', 'G02-2', 'G02-3'}
    for m in table.values():
        assert {'g', 'group', 't', 'ts', 'pid', 'sender', 'sender_id', 'type', 'text', 'head', 'full', 'fold', 'chain', 'reply_to', 'attached_to', 'cross_dup', 'image', 'link'} <= set(m)
    assert {m['group'] for m in table.values() if m['g'] == 'G01'} == {'AI/产品群'}, '消息多的群编号在前；群名用选群名单里的原名，不是文件名'
    assert {m['group'] for m in table.values() if m['g'] == 'G02'} == {'乙群'}
    assert set(roster) == {'P001', 'P002', 'P003', 'P004'}
    assert (roster['P001']['display'], roster['P001']['sender_id']) == ('小张', 'wxid_小张'), '发言最多的人是 P001'
    assert {r['display'] for r in roster.values()} == {'小张', '老王', '小李', '小赵'}
    assert all({'id', 'display', 'raw', 'aliases', 'status', 'role_hint', 'sender_id'} <= set(r) for r in roster.values())
    assert {m['pid'] for m in table.values()} == set(roster)


def test_preprocess_links_replies_images_mentions_and_duplicates(sandbox, issue):
    """预处理连起来的关系：引用接到原消息上成回复链；找不到原消息的标成外部；图片挂到同一人紧跟着的文字上并带上抽出的字；@昵称后面补上编号；链接去掉跟踪参数；跨群重复的标出来。"""
    run_step(sandbox, 'preprocess')
    table, roster = load(issue / 'work/messages.json'), load(issue / 'work/roster.json')
    pid = {r['display']: p for p, r in roster.items()}
    assert table['G01-2']['reply_to'] == 'G01-1'
    assert table['G01-1']['chain'] and table['G01-1']['chain'] == table['G01-2']['chain']
    assert table['G02-2']['reply_to'] == 'EXT' and any('EXT' in h for h in table['G02-2']['head'])
    assert table['G01-3']['attached_to'] == 'G01-4'
    assert '基础版 9 元' in table['G01-3']['full'] and '专业版 29 元' in table['G01-3']['full']
    assert f'@小李[{pid["小李"]}]' in table['G01-4']['text']
    assert 'https://mp.weixin.qq.com/s?__biz=A1&mid=2&idx=1&sn=abc' in table['G01-7']['full'] and 'chksm' not in table['G01-7']['full']
    assert table['G02-1']['cross_dup'] == 'G01-8' and table['G01-8']['cross_dup'] is None
    assert 'G01-8' in table['G02-1']['fold'] and LONG not in table['G02-1']['fold'] and table['G02-1']['full'] == LONG


def test_segment_covers_every_message_once(sandbox, issue):
    """切段：消息表里的每条消息恰好进一段；每段一份 XML，里面有本段的消息、用到的花名册和交给模型的任务行；有跨群重复的两个小群并在同一段。"""
    run_step(sandbox, 'preprocess')
    run_step(sandbox, 'segment')
    table = load(issue / 'work/messages.json')
    meta = load(issue / 'work/segments/segments.json')
    assert set(meta['seg_of']) == set(table)
    assert [s['segment_id'] for s in meta['segments']] == ['S01']
    assert meta['segments'][0]['groups'] == ['G01', 'G02'] and meta['segments'][0]['msgs'] == len(table)
    xml = (issue / 'work/segments/S01.xml').read_text(encoding='utf-8')
    assert xml.startswith('<segment_meta segment_id="S01"')
    for tag in ('<groups>', '<group id="G01" name="AI/产品群"', '<group id="G02" name="乙群"', '<roster ', '<task_trigger>'):
        assert tag in xml
    lines = xml.split('\n')
    for mid in table:
        assert sum(l.startswith(f'[{mid} |') for l in lines) == 1, f'{mid} 在段里应该正好出现一行'
    assert all(any(l.startswith(f'{p} | display=') for l in lines) for p in ('P001', 'P002', 'P003', 'P004'))
    assert 'cross_dup=G01-8' in xml


def test_big_group_is_split_without_losing_or_reordering(sandbox, put):
    """一个 600 条消息的大群：切成几段，每段不超过条数上限；所有消息恰好出现一次，段内段间都保持时间顺序。"""
    sandbox.write_config()
    d = sandbox.issues / NAME
    rows = [row(i, i * 20, f'群友{i % 7}', f'第 {i} 条：' + '内容' * (5 + i % 9)) for i in range(1, 601)]
    put(d / 'raw/window.json', {'start': '2026-12-11 21:00', 'end': '2026-12-12 07:00'})
    put(d / 'raw/大群.jsonl', jsonl(rows))
    put(d / 'raw/小群.jsonl', jsonl([row(1, 5, '路人', '小群里的一句话')]))
    run_step(sandbox, 'preprocess')
    run_step(sandbox, 'segment')
    table = load(d / 'work/messages.json')
    meta = load(d / 'work/segments/segments.json')
    assert len(table) == 601 and set(meta['seg_of']) == set(table)
    assert sum(s['msgs'] for s in meta['segments']) == 601
    big = [s for s in meta['segments'] if s['groups'] == ['G01']]
    assert len(big) >= 3 and all(s['msgs'] <= 250 for s in big)
    order = []
    for s in big:
        xml = (d / 'work/segments' / f'{s["segment_id"]}.xml').read_text(encoding='utf-8')
        order += [int(l[1:l.index(' |')].split('-')[1]) for l in xml.split('\n') if l.startswith('[G01-')]
    assert order == list(range(1, 601))


def test_steps_are_repeatable(sandbox, issue):
    """同样的输入重跑预处理和切段，产出一字不差（下游靠输入的哈希判断要不要重做）。"""
    def snapshot():
        run_step(sandbox, 'preprocess')
        run_step(sandbox, 'segment')
        return {p.name: p.read_bytes() for p in [issue / 'work/messages.json', issue / 'work/roster.json', *sorted((issue / 'work/segments').iterdir())]}
    assert snapshot() == snapshot()


def test_mention_of_longer_nickname_is_not_hijacked_by_its_prefix(sandbox, put):
    """群里同时有「阿禾」和「阿禾同学」：@阿禾同学 只标成阿禾同学的编号，文字里不出现阿禾的编号。"""
    sandbox.write_config()
    d = sandbox.issues / NAME
    put(d / 'raw/window.json', {'start': '2026-12-11 21:00', 'end': '2026-12-12 07:00'})
    put(d / 'raw/甲群.jsonl', jsonl([row(1, 0, '阿禾', '我先说一句'), row(2, 10, '阿禾同学', '我也说一句'), row(3, 20, '老王', '@阿禾同学 你怎么看')]))
    run_step(sandbox, 'preprocess')
    table, roster = load(d / 'work/messages.json'), load(d / 'work/roster.json')
    pid = {r['display']: p for p, r in roster.items()}
    assert table['G01-3']['text'] == f'@阿禾同学[{pid["阿禾同学"]}] 你怎么看'
