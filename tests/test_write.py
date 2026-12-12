"""成稿（wgd.pipeline.write）里代码负责的部分：把模型写的条目规整、挑毛病、分批、顶上；以及整步在模型出各种状况时的结果。"""
import json
import sys

import pytest

from wgd import common
from wgd.pipeline import curate, write

CODES = {'P001', 'G01'}


# ---------- coerce ----------
def test_coerce_keeps_a_well_formed_lead():
    """模型老老实实写的头条：各字段原样留下（两头的空白去掉）。"""
    x = {'id': 'L1', 'title': ' 标题 ', 'lede': '导语', 'kind': '能照做', 'points': [{'k': '做法', 'v': '第一步'}], 'views': [{'k': '赞成', 'v': '可行'}], 'caveat': '有出入'}
    assert write.coerce('leads', x) == {'title': '标题', 'lede': '导语', 'kind': '能照做', 'points': [{'k': '做法', 'v': '第一步'}], 'views': [{'k': '赞成', 'v': '可行'}], 'caveat': '有出入'}


@pytest.mark.parametrize('points', [
    ['第一点', '第二点'],                 # 字符串列表
    '第一点；第二点',                     # 一整个字符串
    {'k': '做法', 'v': '第一步'},         # 单个对象
    None, 7, [None, 3, ['x']],
    [{'k': '只有小标题'}, {'k': 'x', 'v': ''}, {'k': 'x', 'v': '   '}, {'k': 'x', 'v': 5}],   # 没有正文的要点
], ids=['字符串列表', '字符串', '单个对象', 'None', '数字', '乱七八糟的列表', '没有正文的要点'])
@pytest.mark.parametrize('block', ['leads', 'threads'])
def test_coerce_treats_malformed_points_as_missing(block, points):
    """要点、看法的类型不对（不是 [{k, v}]）时当它没写：得到空列表，而不是报错或把怪东西带上页面。"""
    x = write.coerce(block, {'title': '标题', 'lede': '导语', 'points': points, 'views': points})
    assert x['points'] == [] and x['views'] == []
    assert (x['title'], x['lede']) == ('标题', '导语')


def test_coerce_keeps_good_points_among_bad_ones():
    """要点列表里混着坏的：好的留下，坏的去掉；小标题类型不对的给空小标题。"""
    x = write.coerce('threads', {'title': 't', 'lede': 'l', 'points': ['坏的', {'k': '好的', 'v': ' 正文 '}, {'k': 3, 'v': '没有小标题'}, {'v': '只有正文'}]})
    assert x['points'] == [{'k': '好的', 'v': '正文'}, {'k': '', 'v': '没有小标题'}, {'k': '', 'v': '只有正文'}]


@pytest.mark.parametrize('field, value', [('title', None), ('title', 12), ('title', ['标题']), ('lede', {'text': '导语'}), ('lede', False)])
def test_coerce_blanks_non_string_text(field, value):
    """该是文字的字段写成了别的类型：当成空的（之后会被判成缺字段），不把 "None"、"12" 这种东西当正文。"""
    assert write.coerce('leads', {'title': '标题', 'lede': '导语', field: value})[field] == ''


@pytest.mark.parametrize('kind', [None, '', '重磅', 5, ['能照做']])
def test_coerce_defaults_unknown_kind(kind):
    """类型标签不在允许的几种里时，落到「值得知道」。"""
    assert write.coerce('leads', {'title': 't', 'lede': 'l', 'kind': kind})['kind'] == '值得知道'


@pytest.mark.parametrize('caveat', [None, '', '  ', 3, []])
def test_coerce_empty_caveat_is_none(caveat):
    """没有「有出入」的说明时是 None（页面上据此不显示那一栏）。"""
    assert write.coerce('leads', {'title': 't', 'lede': 'l', 'caveat': caveat})['caveat'] is None


@pytest.mark.parametrize('block, fields', [('calendar', ('when', 'what', 'how')), ('notes', ('title', 'text')), ('news', ('title', 'text'))])
def test_coerce_short_blocks(block, fields):
    """日程、速记、外部消息只留各自的字段，都是字符串；多写的字段不要，类型不对的当空。"""
    x = write.coerce(block, {f: f' {f} 的内容 ' for f in fields} | {'id': 'X1', 'extra': '多余', fields[-1]: 42})
    assert set(x) == set(fields)
    assert x[fields[0]] == f'{fields[0]} 的内容'
    assert x[fields[-1]] == ''


# ---------- find_faults ----------
def lead(**over):
    return write.coerce('leads', {'title': '标题', 'lede': '导语', 'kind': '能照做', 'points': [{'k': '做法', 'v': '第一步'}], 'views': [], **over})


def test_find_faults_accepts_a_good_item():
    """没毛病的条目返回空列表。"""
    assert write.find_faults('leads', lead(), CODES) == []
    assert write.find_faults('notes', {'title': '速记', 'text': '一句话'}, CODES) == []
    assert write.find_faults('calendar', {'when': '周六 14:00', 'what': '线下聚会', 'how': '群里报名'}, CODES) == []


@pytest.mark.parametrize('block, item, missing', [
    ('leads', lead(title=''), 'title'),
    ('leads', lead(lede=None), 'lede'),
    ('threads', lead(points=['字符串要点']), 'points'),
    ('calendar', {'when': '', 'what': '聚会', 'how': '报名'}, 'when'),
    ('notes', {'title': '速记', 'text': ''}, 'text'),
])
def test_find_faults_flags_missing_required_fields_as_hard(block, item, missing):
    """缺必填字段是硬伤：毛病以「缺」打头并点出是哪个字段（整步靠这个决定用整理结果顶上）。"""
    faults = write.find_faults(block, item, CODES)
    assert any(f.startswith('缺') and missing in f for f in faults)


def test_find_faults_flags_overlong_text_as_soft():
    """超过字数上限太多的字段会被点出来，但不算硬伤（退回重写，写不好也照样上页面）。"""
    faults = write.find_faults('leads', lead(title='长' * (write.LIMITS['title'] + 1)), CODES)
    assert len(faults) == 1 and 'title' in faults[0] and not faults[0].startswith('缺')
    assert write.find_faults('leads', lead(title='长' * write.LIMITS['title']), CODES) == []


@pytest.mark.parametrize('over', [
    {'title': 'P001 的经验'}, {'lede': '在 G01 群里讨论'}, {'caveat': 'P001 说法有出入'},
    {'points': [{'k': '做法', 'v': 'P001 建议先试'}]}, {'views': [{'k': '反对', 'v': 'G01 群里有人不同意'}]},
], ids=['标题', '导语', '有出入', '要点', '看法'])
def test_find_faults_flags_codes_anywhere_in_the_item(over):
    """正文任何一处带了这一期的群友编号、群编号都会被点出来（读者看不懂编号）。"""
    faults = write.find_faults('leads', lead(**over), CODES)
    assert len(faults) == 1 and ('P001' in faults[0] or 'G01' in faults[0])


def test_find_faults_ignores_lookalike_codes():
    """不是这一期编号的 P100、G20 不算毛病。"""
    assert write.find_faults('notes', {'title': 'Tesla P100 降价', 'text': 'G20 峰会上宣布的'}, CODES) == []


# ---------- make_batches ----------
def plan_of(sizes):
    """sizes：{块: [每条的来源字数列表, …]} → (计划, 话题)。每个来源是一条指定字数的话题。"""
    plan, topics, n = {k: [] for k in write.BLOCKS}, {}, 0
    for k, items in sizes.items():
        for i, srcs in enumerate(items, 1):
            ids = []
            for size in srcs:
                n += 1
                ids.append(f't{n:02d}')
                topics[ids[-1]] = {'xml': f'<topic id="{ids[-1]}" section="x">' + '字' * size + '</topic>'}
            plan[k].append({'id': f'{curate.PREFIX[k]}{i}', 'angle': '', 'sources': ids})
    return plan, topics


def test_make_batches_small_issue_is_one_batch():
    """材料不多时一批写完。"""
    plan, topics = plan_of({'leads': [[1000]], 'notes': [[500], [500]], 'news': [[300]]})
    batches = write.make_batches(plan, topics)
    assert [[it['id'] for _, it in b] for b in batches] == [['L1', 'N1', 'N2', 'W1']]


def test_make_batches_splits_by_material_size_without_losing_items():
    """材料多了按字数分批：每条恰好在一批里、顺序和计划一致（先按块、块内按原顺序），每批的材料不超过上限。"""
    big = write.BATCH_CHARS // 3 + 10
    plan, topics = plan_of({'leads': [[big], [big, big]], 'calendar': [[100]], 'threads': [[big], [big]], 'notes': [[big], [50], [50]], 'news': [[big]]})
    batches = write.make_batches(plan, topics)
    flat = [(k, it['id']) for b in batches for k, it in b]
    assert flat == [(k, it['id']) for k in write.BLOCKS for it in plan[k]]
    assert len(batches) > 1 and all(batches)
    for b in batches:
        assert sum(len(write.material(topics[s])) for _, it in b for s in it['sources']) <= write.BATCH_CHARS
    assert write.make_batches(plan, topics) == batches, '同样的输入分法要一样（重跑时每批的标签才对得上）'


def test_make_batches_gives_an_oversized_item_its_own_batch():
    """单独一条就超过上限的，自己占一批，不拆也不丢，也不拖着别的条目。"""
    plan, topics = plan_of({'leads': [[100], [write.BATCH_CHARS + 500], [100]]})
    assert [[it['id'] for _, it in b] for b in write.make_batches(plan, topics)] == [['L1'], ['L2'], ['L3']]


def test_make_batches_empty_plan():
    """一条都没有时没有批次。"""
    assert write.make_batches({k: [] for k in write.BLOCKS}, {}) == []


# ---------- fallback ----------
TOPICS = {
    't01': {'h': 'A &amp; B 的对比 &lt;草稿&gt;', 's': 'P001 说 &quot;够用&quot;，G01 群里不同意'},
    't02': {'h': '第二条标题', 's': '第二条 &amp; 摘要'},
}


def scrub(t):
    return common.scrub_codes(t, CODES)


@pytest.mark.parametrize('block', ['leads', 'threads'])
def test_fallback_for_long_items_restores_entities_and_scrubs_codes(block):
    """头条、主题没写出来时用整理时的标题和摘要顶上：XML 转义还原成原字符、编号抹掉、别的来源各成一段要点，并标上 fallback。"""
    x = write.fallback(block, {'id': 'L1', 'sources': ['t01', 't02']}, TOPICS, scrub)
    assert x['title'] == 'A & B 的对比 <草稿>'
    assert x['lede'] == '有人 说 "够用"，群里不同意'
    assert [p['v'] for p in x['points']] == ['第二条 & 摘要']
    assert x['fallback'] is True


def test_fallback_for_single_source_lead_has_no_points():
    """只有一条来源的头条顶上时没有额外的要点。"""
    assert write.fallback('leads', {'id': 'L1', 'sources': ['t02']}, TOPICS, scrub)['points'] == []


@pytest.mark.parametrize('block', ['notes', 'news'])
def test_fallback_for_short_items(block):
    """速记、外部消息顶上时是标题加一句话，同样还原转义、抹编号。"""
    assert write.fallback(block, {'id': 'N1', 'sources': ['t01']}, TOPICS, scrub) == {'title': 'A & B 的对比 <草稿>', 'text': '有人 说 "够用"，群里不同意', 'fallback': True}


def test_fallback_for_calendar_points_reader_to_the_source():
    """日程顶上时不编时间和参加方式，写「见原消息」。"""
    x = write.fallback('calendar', {'id': 'C1', 'sources': ['t02']}, TOPICS, scrub)
    assert x['what'] == '第二条标题' and x['fallback'] is True
    assert x['when'] == x['how'] and x['when']


# ---------- main：模型换成预制回答 ----------
PLAN = {
    'leads': [{'id': 'L1', 'angle': '定价怎么选', 'sources': ['t01', 't02'], 'why': ''}],
    'calendar': [{'id': 'C1', 'angle': '', 'sources': ['t03'], 'why': ''}],
    'threads': [{'id': 'T1', 'angle': '要不要换工具', 'sources': ['t04'], 'why': ''}],
    'notes': [{'id': 'N1', 'angle': '', 'sources': ['t05'], 'why': ''}],
    'news': [{'id': 'W1', 'angle': '', 'sources': ['t06'], 'why': ''}],
    'dropped': [{'id': 't07', 'reason': '闲聊'}],
}
GOOD = {
    'today': '今天主要在聊定价。',
    'leads': [{'id': 'L1', 'title': '新工具两档定价怎么选', 'lede': '多数人觉得基础版够用。', 'kind': '能照做', 'points': [{'k': '做法', 'v': '先用基础版'}], 'views': [{'k': '反对', 'v': '有人嫌贵'}], 'caveat': ''}],
    'calendar': [{'id': 'C1', 'when': '12月13日 14:00', 'what': '线下聚会', 'how': '群里接龙'}],
    'threads': [{'id': 'T1', 'title': '要不要换工具', 'lede': '意见不一。', 'points': [{'k': '结论', 'v': '先观望'}], 'views': []}],
    'notes': [{'id': 'N1', 'title': '一个小技巧', 'text': '快捷键能省事。'}],
    'news': [{'id': 'W1', 'title': '某公司发新模型', 'text': '价格降了一半。'}],
}


def without(answer, block):
    return {k: ([] if k == block else v) for k, v in answer.items()}


def patched(answer, block, **over):
    return {k: ([{**v[0], **over}] if k == block else v) for k, v in answer.items()}


class FakeModel:
    """顶替 ask：第一轮（批…）和退回重写那一轮（退回…）各给预制的回答，记下被叫的标签。"""

    def __init__(self, first, retry=None):
        self.first, self.retry, self.labels = first, first if retry is None else retry, []

    def __call__(self, label, prompt, log_dir, attachments=(), timeout=1800):
        self.labels.append(label)
        r = self.first if label.startswith('批') else self.retry
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else '```json\n' + json.dumps(r, ensure_ascii=False) + '\n```'


@pytest.fixture
def issue(make_issue, write_materials, put):
    P = make_issue()
    write_materials(P, [
        dict(tid='t01', headline='定价 &amp; 试用', summary='P001 说基础版够用'), dict(tid='t02', headline='年付折扣', summary='年付打八折'),
        dict(tid='t03', headline='周六线下聚会', summary='在海淀'), dict(tid='t04', headline='换不换工具', summary='G01 群里意见不一'),
        dict(tid='t05', headline='快捷键技巧', summary='省事 &lt;很多&gt;'), dict(tid='t06', headline='新模型发布', summary='降价一半'),
        dict(tid='t07', headline='闲聊天气', summary='没信息'),
    ])
    put(P.work / 'plan.json', PLAN)
    put(P.work / 'roster.json', {'P001': {'id': 'P001', 'display': '老王'}})
    put(P.work / 'messages.json', {'G01-1': {'g': 'G01', 'group': '测试群'}})
    return P


@pytest.fixture
def run_write(issue, monkeypatch):
    def run(first, retry=None):
        model = FakeModel(first, retry)
        monkeypatch.setattr(write, 'ask', model)
        monkeypatch.setattr(sys, 'argv', ['write', issue.name])
        try:
            write.main()
            failed = False
        except SystemExit as e:
            failed = e.code not in (0, None)
        f = issue.work / 'draft.json'
        return model, json.loads(f.read_text(encoding='utf-8')) if f.exists() else None, failed
    return run


def ids_of(draft):
    return [x['id'] for k in write.BLOCKS for x in draft[k]]


def test_main_writes_draft_from_model_answer(run_write):
    """模型都写对了：draft.json 里五块齐全，每条带着编号和来源，没收的原样带过去，报头是出报那天，记下输入哈希；只问了一轮。"""
    model, draft, failed = run_write(GOOD)
    assert not failed and model.labels == ['批1']
    assert draft['issue'] == '12月12日 周六' and draft['today'] == '今天主要在聊定价。'
    assert ids_of(draft) == ['L1', 'C1', 'T1', 'N1', 'W1']
    assert draft['leads'][0] == {'id': 'L1', 'sources': ['t01', 't02'], 'title': '新工具两档定价怎么选', 'lede': '多数人觉得基础版够用。', 'kind': '能照做',
                                 'points': [{'k': '做法', 'v': '先用基础版'}], 'views': [{'k': '反对', 'v': '有人嫌贵'}], 'caveat': None}
    assert draft['calendar'][0] == {'id': 'C1', 'sources': ['t03'], 'when': '12月13日 14:00', 'what': '线下聚会', 'how': '群里接龙'}
    assert draft['notes'][0] == {'id': 'N1', 'sources': ['t05'], 'title': '一个小技巧', 'text': '快捷键能省事。'}
    assert draft['dropped'] == PLAN['dropped']
    assert draft['problems_left'] == {}
    assert draft['_input_hash']


def test_main_fills_in_item_the_model_skipped(run_write):
    """模型漏写一条（退回重写还是漏）：用整理时的标题和摘要顶上、标 fallback，页面上不缺条；并且不记输入哈希，下次重跑会再写一遍。"""
    model, draft, failed = run_write(without(GOOD, 'notes'))
    assert not failed
    assert model.labels == ['批1', '退回1']
    assert ids_of(draft) == ['L1', 'C1', 'T1', 'N1', 'W1']
    assert draft['notes'][0] == {'id': 'N1', 'sources': ['t05'], 'title': '快捷键技巧', 'text': '省事 <很多>', 'fallback': True}
    assert [x['id'] for k in write.BLOCKS for x in draft[k] if x.get('fallback')] == ['N1']
    assert 'N1' in draft['problems_left']
    assert '_input_hash' not in draft


def test_main_survives_points_written_as_strings(run_write):
    """模型把要点写成字符串列表：整步不崩；这条等于没写出要点，用整理结果顶上，别的条目照常。"""
    model, draft, failed = run_write(patched(GOOD, 'leads', points=['先用基础版', '再看年付']))
    assert not failed
    lead0 = draft['leads'][0]
    assert lead0['fallback'] is True and lead0['title'] == '定价 & 试用'
    assert lead0['lede'] == '有人 说基础版够用', '顶上的内容也要抹掉编号'
    assert [p['v'] for p in lead0['points']] == ['年付打八折']
    assert draft['threads'][0]['title'] == '要不要换工具' and 'fallback' not in draft['threads'][0]


def test_main_takes_the_rewrite_when_it_fixes_the_item(run_write):
    """第一轮缺字段的条目退回重写后写对了：用重写的，不用顶上，照常记输入哈希。"""
    model, draft, failed = run_write(patched(GOOD, 'threads', lede=''), GOOD)
    assert not failed and model.labels == ['批1', '退回1']
    assert draft['threads'][0]['lede'] == '意见不一。' and 'fallback' not in draft['threads'][0]
    assert draft['problems_left'] == {}
    assert draft['_input_hash']


def test_main_keeps_original_when_rewrite_is_worse(run_write):
    """重写的比原来差（原来只是标题超长，重写的反而缺了导语）：留原来那版，毛病记在 problems_left 里。"""
    long_title = '很长的标题' * 10
    model, draft, failed = run_write(patched(GOOD, 'threads', title=long_title), patched(GOOD, 'threads', lede=''))
    assert not failed
    assert draft['threads'][0]['title'] == long_title and draft['threads'][0]['lede'] == '意见不一。'
    assert 'fallback' not in draft['threads'][0]
    assert list(draft['problems_left']) == ['T1']


def test_main_scrubs_codes_the_model_left_in(run_write):
    """模型两轮都把群友编号、群编号写进正文：代码抹掉再上页面（「有人」「群里」），并记在 problems_left 里。"""
    dirty = patched(patched(GOOD, 'notes', text='P001 说 G01 群里在传。'), 'leads', points=[{'k': '做法', 'v': 'P001 建议先用基础版'}])
    model, draft, failed = run_write({**dirty, 'today': 'P001 今天很活跃。'})
    assert not failed
    assert draft['notes'][0]['text'] == '有人 说 群里在传。'
    assert draft['leads'][0]['points'] == [{'k': '做法', 'v': '有人 建议先用基础版'}]
    assert draft['today'] == '有人 今天很活跃。'
    assert sorted(draft['problems_left']) == ['L1', 'N1']
    assert 'fallback' not in draft['notes'][0]


@pytest.mark.parametrize('answer', [RuntimeError('调模型失败（HTTP 500）'), '抱歉，我写不出来', [1, 2, 3], {'leads': 'L1', 'notes': {'id': 'N1'}}, {'leads': [None, 'L1', {'id': 7}, {'title': '没有编号'}]}],
                         ids=['调用失败', '回答不是 JSON', '回答是列表', '各块不是列表', '条目不是对象或没有编号'])
def test_main_fails_but_still_writes_fallback_draft_when_model_is_useless(run_write, answer):
    """模型整个没用（调用失败、回答读不出来、类型全错）：整步不崩，每条都用整理结果顶上写出 draft.json，但这一步算失败（退出码非 0）、不记哈希，稍后重跑。"""
    model, draft, failed = run_write(answer)
    assert failed
    assert ids_of(draft) == ['L1', 'C1', 'T1', 'N1', 'W1']
    assert all(x.get('fallback') for k in write.BLOCKS for x in draft[k])
    assert draft['today'] == '定价 & 试用', '没有今日两句话时用第一条头条的标题'
    assert '_input_hash' not in draft


def test_main_ignores_items_the_plan_did_not_ask_for(run_write):
    """模型多写了计划里没有的条目、或者把条目写到了别的块：不采用，页面上只有计划里的那几条。"""
    extra = {**GOOD, 'notes': GOOD['notes'] + [{'id': 'N9', 'title': '凭空多出来的', 'text': 'x'}, {'id': 'L1', 'title': '放错块的', 'text': 'x'}]}
    model, draft, failed = run_write(extra)
    assert ids_of(draft) == ['L1', 'C1', 'T1', 'N1', 'W1']
    assert draft['leads'][0]['title'] == '新工具两档定价怎么选'


def test_main_skips_when_input_unchanged(run_write):
    """输入没变、上次也没有顶上的条目：不再问模型，draft.json 原样。"""
    _, first, _ = run_write(GOOD)
    model, second, failed = run_write(patched(GOOD, 'notes', title='不该出现'))
    assert model.labels == [] and second == first and not failed


def test_main_rewrites_after_a_fallback_run(run_write):
    """上次有条目是顶上的：重跑时会再问模型，写出来了就换掉顶上的。"""
    run_write(without(GOOD, 'notes'))
    model, draft, failed = run_write(GOOD)
    assert model.labels == ['批1']
    assert draft['notes'][0]['title'] == '一个小技巧' and 'fallback' not in draft['notes'][0]
    assert draft['_input_hash']


def test_main_with_empty_plan_writes_empty_draft(issue, put, monkeypatch):
    """计划里一条都没有（这一期没内容）：直接写一份空的 draft.json，不问模型。"""
    put(issue.work / 'plan.json', {k: [] for k in write.BLOCKS} | {'dropped': [{'id': 't07', 'reason': '闲聊'}]})
    monkeypatch.setattr(write, 'ask', lambda *a, **k: pytest.fail('不该问模型'))
    monkeypatch.setattr(sys, 'argv', ['write', issue.name])
    write.main()
    draft = json.loads((issue.work / 'draft.json').read_text(encoding='utf-8'))
    assert all(draft[k] == [] for k in write.BLOCKS)
    assert draft['dropped'] == [{'id': 't07', 'reason': '闲聊'}]
