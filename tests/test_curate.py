"""选编（wgd.pipeline.curate）里代码负责的部分：不管模型把计划写成什么样，每条话题都恰好有一个去处。"""
import json
import sys
from collections import Counter

import pytest

from wgd.pipeline import curate

TOPICS = {f't{i:02d}': {'h': f'标题{i}'} for i in range(1, 9)}   # normalize 只看话题编号
MANY = [f't{i:02d}' for i in range(1, 9)]


def placed(plan):
    """计划里安排了去处的话题编号（五块里的来源 + 没收的），带重复。"""
    return [s for k in curate.BLOCKS for it in plan[k] for s in it['sources']] + [d['id'] for d in plan['dropped']]


def item(*sources, angle='角度', why=''):
    return {'angle': angle, 'sources': list(sources), 'why': why}


WEIRD_PLANS = {
    '规规矩矩的计划': {'leads': [item('t01', 't02')], 'calendar': [item('t03')], 'threads': [item('t04')], 'notes': [item('t05'), item('t06')], 'news': [item('t07')],
                 'dropped': [{'id': 't08', 'reason': '闲聊'}]},
    '同一条话题排了两处': {'leads': [item('t01')], 'threads': [item('t01', 't02')], 'notes': [item('t02')]},
    '同一条里来源写了两遍': {'leads': [item('t01', 't01', 't02')]},
    '编造的话题编号': {'leads': [item('t01', 't99')], 'notes': [item('S01_t03')], 'dropped': [{'id': 't77', 'reason': '闲聊'}]},
    '来源是空列表': {'leads': [item()], 'notes': [item('t01')]},
    '来源写成了字符串': {'leads': [{'angle': 'x', 'sources': 't01'}]},
    '来源里混着数字和别的类型': {'leads': [{'angle': 'x', 'sources': [1, 't01', None, ['t02'], {'id': 't03'}, 2.5]}]},
    '一条塞了太多来源': {'threads': [item(*MANY)]},
    '速记里一条塞了太多来源': {'notes': [item(*MANY)]},
    '没收的理由不在允许的五种里': {'leads': [item('t01')], 'dropped': [{'id': 't02', 'reason': '不够重要'}, {'id': 't03', 'reason': '条数太多'}, {'id': 't04'}, {'id': 't05', 'reason': ['闲聊']}]},
    '没收了已经排进版面的话题': {'leads': [item('t01')], 'dropped': [{'id': 't01', 'reason': '闲聊'}, {'id': 't02', 'reason': '推广'}, {'id': 't02', 'reason': '推广'}]},
    '某一块不是列表': {'leads': {'angle': 'x', 'sources': ['t01']}, 'calendar': 't02', 'threads': None, 'notes': 5, 'news': [item('t03')], 'dropped': {'id': 't04', 'reason': '闲聊'}},
    '条目不是对象': {'leads': ['t01', None, 3, ['t02'], item('t03')], 'dropped': ['t04', None, {'id': 5, 'reason': '闲聊'}, {'reason': '闲聊'}]},
    '缺了几块': {'notes': [item('t01')]},
    '空计划': {},
    '整个计划是列表': [item('t01')],
    '整个计划是字符串': 't01',
    '整个计划是 None': None,
    '多出不认识的块': {'leads': [item('t01')], 'extra': [item('t02')], 'problems': 'x'},
    '角度和理由类型不对': {'leads': [{'angle': None, 'sources': ['t01'], 'why': 3}, {'angle': ['x'], 'sources': ['t02']}]},
}


@pytest.mark.parametrize('plan', WEIRD_PLANS.values(), ids=WEIRD_PLANS.keys())
def test_normalize_conserves_topics(plan):
    """守恒：不管模型的计划怎么走样，整理后每条话题要么恰好排进一处（五块或没收），要么记在「漏」里等着补，绝不重复、绝不凭空消失、绝不混进编造的编号。"""
    out, problems = curate.normalize(plan, TOPICS)
    got = placed(out)
    assert set(out) == {*curate.BLOCKS, 'dropped'}
    assert not [s for s, n in Counter(got).items() if n > 1], '有话题排了两处'
    assert set(got) <= set(TOPICS), '混进了编造的编号'
    assert sorted(got + problems['missing']) == sorted(TOPICS), '有话题既没排上也没记进「漏」'
    for k in curate.BLOCKS:
        for it in out[k]:
            assert 1 <= len(it['sources']) <= curate.MAX_SOURCES
            assert isinstance(it['angle'], str) and isinstance(it['why'], str)
    assert all(d['reason'] in curate.REASONS for d in out['dropped'])


def test_normalize_keeps_a_clean_plan_as_is():
    """计划本身没问题时原样保留（块、顺序、角度、理由都不动），问题清单是空的。"""
    plan = WEIRD_PLANS['规规矩矩的计划']
    out, problems = curate.normalize(plan, TOPICS)
    assert out == plan
    assert not any(problems.values())


def test_normalize_first_placement_wins_for_duplicates():
    """同一条话题被排了两处：留第一处，后面的记成「重复」；因此变空的条目去掉。"""
    out, problems = curate.normalize(WEIRD_PLANS['同一条话题排了两处'], TOPICS)
    assert [it['sources'] for it in out['leads']] == [['t01']]
    assert [it['sources'] for it in out['threads']] == [['t02']]
    assert out['notes'] == []
    assert sorted(problems['duplicate']) == ['t01', 't02']


def test_normalize_reports_invented_ids():
    """模型编造的话题编号不进计划，记成「不认识」。"""
    out, problems = curate.normalize(WEIRD_PLANS['编造的话题编号'], TOPICS)
    assert placed(out) == ['t01']
    assert sorted(problems['unknown']) == ['S01_t03', 't77', 't99']


def test_normalize_splits_oversized_item_into_notes():
    """一条内容塞了超过上限的来源：前几条留在原处，多出来的各自成一条速记，不丢。"""
    out, problems = curate.normalize(WEIRD_PLANS['一条塞了太多来源'], TOPICS)
    assert out['threads'][0]['sources'] == MANY[:curate.MAX_SOURCES]
    assert [it['sources'] for it in out['notes']] == [[s] for s in MANY[curate.MAX_SOURCES:]]
    assert problems['missing'] == []


def test_normalize_rescues_topics_dropped_for_bad_reasons():
    """「不够重要」「条数太多」、没写理由都不是拿掉话题的理由：这些话题捞回速记，并记下来。"""
    out, problems = curate.normalize(WEIRD_PLANS['没收的理由不在允许的五种里'], TOPICS)
    assert out['dropped'] == []
    assert [it['sources'] for it in out['notes']] == [['t02'], ['t03'], ['t04'], ['t05']]
    assert problems['bad_reason'] == ['t02', 't03', 't04', 't05']


@pytest.mark.parametrize('reason', curate.REASONS)
def test_normalize_accepts_each_allowed_reason(reason):
    """五种允许的理由都能把话题拿掉，理由原样留着（页面上「没收的」要显示）。"""
    out, problems = curate.normalize({'dropped': [{'id': 't01', 'reason': reason, 'note': '多余的字段'}]}, TOPICS)
    assert out['dropped'] == [{'id': 't01', 'reason': reason}]
    assert problems['bad_reason'] == []


@pytest.mark.parametrize('name', ['某一块不是列表', '整个计划是列表', '整个计划是字符串', '整个计划是 None', '来源写成了字符串'])
def test_normalize_counts_unreadable_parts_as_missing(name):
    """读不懂的部分当它没写：里面提到的话题算「漏」（之后会让模型重做或放进速记），而不是报错或被当成已安排。"""
    out, problems = curate.normalize(WEIRD_PLANS[name], TOPICS)
    assert 't01' in problems['missing']
    assert 't01' not in placed(out)


# ---------- parse_topics ----------
@pytest.fixture
def issue_with_topics(make_issue, write_materials):
    P = make_issue()
    write_materials(P, [
        dict(tid='t01', headline='新工具定价 &amp; 试用', summary='群里对比了\n      两档价格', facts=[('价格', '基础版 9 元'), ('时间', '周五上线')], gaps=['没说年付'], checks=['官网价格一致'],
             section='产品与工具', msg_type='经验', urgent=True, depth='full', groups=2, speakers=5, msgs=12),
        dict(tid='t02', headline='周六线下聚会', summary='在海淀', section='活动与机会', msg_type='活动/直播', depth='brief'),
        dict(tid='t03', headline='闲聊天气', summary='没什么信息'),
    ])
    return P


def test_parse_topics_reads_each_topic_in_file_order(issue_with_topics):
    """materials.xml 里的每条话题都读出来，顺序和文件一致，原文整段留着（成稿时原样交给模型）。"""
    topics = curate.parse_topics(issue_with_topics)
    assert list(topics) == ['t01', 't02', 't03']
    assert topics['t02']['xml'].startswith('<topic id="t02"') and topics['t02']['xml'].endswith('</topic>')
    assert 'id="t01"' not in topics['t02']['xml']


def test_parse_topics_extracts_fields(issue_with_topics):
    """属性、代码算的统计、标题、摘要（换行压成空格）、事实都取对。"""
    t = curate.parse_topics(issue_with_topics)['t01']
    assert t['attr'] == {'id': 't01', 'section': '产品与工具', 'msg_type': '经验', 'urgent': 'true', 'depth': 'full'}
    assert (t['stats']['groups'], t['stats']['speakers'], t['stats']['msgs']) == ('2', '5', '12')
    assert t['h'] == '新工具定价 &amp; 试用'
    assert t['s'] == '群里对比了 两档价格'
    assert t['f'] == ['基础版 9 元', '周五上线']


def test_parse_topics_handles_topic_without_optional_parts(issue_with_topics):
    """没有事实、缺口、核对的话题也读得出来，对应的是空列表。"""
    t = curate.parse_topics(issue_with_topics)['t03']
    assert (t['h'], t['s'], t['f'], t['g'], t['k']) == ('闲聊天气', '没什么信息', [], [], [])


def test_parse_topics_reads_gaps_and_checks_cleanly(issue_with_topics):
    """缺口和核对结论读出来是干净的文字，不带 XML 标签。"""
    t = curate.parse_topics(issue_with_topics)['t01']
    assert t['g'] == ['没说年付']
    assert t['k'] == ['官网价格一致']


# ---------- load_feedback ----------
def fb(issue, id, rating, title='标题', **more):
    return json.dumps({'t': '2026-12-11 22:00:00', 'issue': issue, 'id': id, 'block': 'leads', 'title': title, 'rating': rating, **more}, ensure_ascii=False)


def test_load_feedback_without_file(data_dir):
    """还没人点过多报、少报时是空的。"""
    assert curate.load_feedback() == []


def test_load_feedback_last_click_wins(data_dir, put):
    """同一期的同一条点了几次，只认最后一次；最后一次是取消（none）的不算。"""
    put(data_dir / 'feedback.jsonl', '\n'.join([
        fb('20261211', 'L1', 'more', '想多看的'),
        fb('20261211', 'N3', 'less', '先点了少报'),
        fb('20261211', 'N3', 'more', '后来改成多报'),
        fb('20261211', 'T2', 'less', '点了又取消'),
        fb('20261211', 'T2', 'none', '点了又取消'),
        fb('20261212', 'L1', 'less', '另一期的同编号是另一条'),
    ]) + '\n')
    got = {(r['issue'], r['id']): (r['rating'], r['title']) for r in curate.load_feedback()}
    assert got == {('20261211', 'L1'): ('more', '想多看的'), ('20261211', 'N3'): ('more', '后来改成多报'), ('20261212', 'L1'): ('less', '另一期的同编号是另一条')}


def test_load_feedback_skips_broken_lines(data_dir, put):
    """坏行、缺键的行、不认识的评价、没有标题的都跳过，不连累别的行。"""
    put(data_dir / 'feedback.jsonl', '\n'.join([
        '这行不是 JSON', '[1, 2]', '"字符串"', '{"issue": "20261211"}',
        fb('20261211', 'L1', 'great'), fb('20261211', 'L2', 'more', title=''),
        fb('20261211', 'L3', 'less', '好的那行'), '',
    ]))
    assert [(r['id'], r['rating'], r['title']) for r in curate.load_feedback()] == [('L3', 'less', '好的那行')]


def test_load_feedback_keeps_most_recent_n(data_dir, put):
    """只带最近的 n 条，免得提示词越攒越长。"""
    put(data_dir / 'feedback.jsonl', '\n'.join(fb('20261211', f'N{i}', 'more', f'第{i}条') for i in range(1, 11)))
    assert [r['id'] for r in curate.load_feedback(3)] == ['N8', 'N9', 'N10']
    assert len(curate.load_feedback()) == 10


# ---------- build_input ----------
def test_build_input_lists_every_candidate(issue_with_topics, data_dir):
    """给模型的输入：报头写明出报时刻（带星期）、时间窗和话题数；每条话题一个候选，带栏目、统计、标题、摘要、事实。"""
    topics = curate.parse_topics(issue_with_topics)
    text = curate.build_input(issue_with_topics, topics)
    assert '<issue_meta now="2026-12-12 07:00 周六" window="2026-12-11 21:00 ~ 2026-12-12 07:00" count="3"/>' in text
    assert [line.split('"')[1] for line in text.split('\n') if line.startswith('<c id=')] == ['t01', 't02', 't03']
    assert '<c id="t01" sec="产品与工具" type="经验" urgent="true" depth="full" groups="2" speakers="5" msgs="12">' in text
    assert '<h>新工具定价 &amp; 试用</h><s>群里对比了 两档价格</s>' in text
    assert '<f>基础版 9 元</f>' in text and '<f>周五上线</f>' in text
    assert '<reader_feedback>' not in text


def test_build_input_carries_reader_feedback(issue_with_topics, data_dir, put):
    """页面上标过多报、少报的标题带进输入，下一期选编时参考。"""
    put(data_dir / 'feedback.jsonl', fb('20261211', 'L1', 'more', '模型降价') + '\n' + fb('20261211', 'N2', 'less', '群友闲聊') + '\n')
    text = curate.build_input(issue_with_topics, curate.parse_topics(issue_with_topics))
    block = text[text.index('<reader_feedback>'):text.index('</reader_feedback>')]
    assert '<more>模型降价</more>' in block and '<less>群友闲聊</less>' in block
    assert text.index('</reader_feedback>') < text.index('<candidates>')


# ---------- main：模型换成预制回答 ----------
class FakeModel:
    """顶替 ask：按次序给出预制的回答（回答是异常就抛出来），记下被叫了几次。"""

    def __init__(self, *replies):
        self.replies, self.labels = list(replies), []

    def __call__(self, label, prompt, log_dir, attachments=(), timeout=1800):
        self.labels.append(label)
        r = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, str) else '想好了：\n```json\n' + json.dumps(r, ensure_ascii=False) + '\n```'


@pytest.fixture
def run_curate(issue_with_topics, monkeypatch):
    def run(*replies):
        model = FakeModel(*replies)
        monkeypatch.setattr(curate, 'ask', model)
        monkeypatch.setattr(sys, 'argv', ['curate', issue_with_topics.name])
        curate.main()
        f = issue_with_topics.work / 'plan.json'
        return model, json.loads(f.read_text(encoding='utf-8')) if f.exists() else None
    return run


def test_main_writes_numbered_plan(run_curate):
    """模型给了完整的计划：写出 plan.json，各块的条目按块编号（L1、C1、T1、N1、W1），没收的带理由，记下输入的哈希。"""
    model, plan = run_curate({'leads': [item('t01', angle='定价怎么选')], 'calendar': [item('t02', angle='')], 'threads': [], 'notes': [], 'news': [],
                              'dropped': [{'id': 't03', 'reason': '闲聊'}]})
    assert model.labels == ['curate1']
    assert plan['leads'] == [{'angle': '定价怎么选', 'sources': ['t01'], 'why': '', 'id': 'L1'}]
    assert plan['calendar'][0]['id'] == 'C1' and plan['calendar'][0]['sources'] == ['t02']
    assert plan['dropped'] == [{'id': 't03', 'reason': '闲聊'}]
    assert plan['problems']['missing'] == []
    assert plan['_input_hash']


def test_main_puts_topics_the_model_forgot_into_notes(run_curate):
    """模型漏了话题：先让它重做一次；还漏，就由代码放进速记，并把漏了哪条记在 plan.json 里。"""
    forgetful = {'leads': [item('t01')], 'calendar': [], 'threads': [], 'notes': [item('t02')], 'news': [], 'dropped': []}
    model, plan = run_curate(forgetful)
    assert model.labels == ['curate1', 'curate2']
    assert [(it['id'], it['sources']) for it in plan['notes']] == [('N1', ['t02']), ('N2', ['t03'])]
    assert plan['problems']['missing'] == ['t03']
    assert sorted(placed(plan)) == ['t01', 't02', 't03']


def test_main_uses_retry_when_it_misses_less(run_curate):
    """两次都有漏的，用漏得少的那次。"""
    first = {'leads': [item('t01')]}
    second = {'threads': [item('t01', angle='第二次的角度')], 'notes': [item('t02')]}
    model, plan = run_curate(first, second)
    assert plan['leads'] == [] and plan['threads'][0]['angle'] == '第二次的角度'
    assert plan['problems']['missing'] == ['t03']
    assert sorted(placed(plan)) == ['t01', 't02', 't03']


def test_main_keeps_first_plan_when_retry_is_worse_or_fails(run_curate):
    """重做的那次失败了（或漏得更多）：已经拿到的那份计划留着用，不白扔。"""
    first = {'leads': [item('t01', angle='第一次的角度')], 'notes': [item('t02')]}
    model, plan = run_curate(first, RuntimeError('超时'))
    assert model.labels == ['curate1', 'curate2']
    assert plan['leads'][0]['angle'] == '第一次的角度'
    assert sorted(placed(plan)) == ['t01', 't02', 't03']


def test_main_fills_empty_angle_of_leads_with_headline(run_curate):
    """头条、主题没写角度时，用第一条来源话题的标题顶上，成稿时不至于没有方向。"""
    model, plan = run_curate({'leads': [item('t02', 't03', angle='')], 'threads': [item('t01', angle='  ')], 'notes': [], 'calendar': [], 'news': [], 'dropped': []})
    assert plan['leads'][0]['angle'] == '周六线下聚会'
    assert plan['threads'][0]['angle'].startswith('新工具定价')


def test_main_fails_when_no_plan_at_all(run_curate, issue_with_topics):
    """两次都没拿到能读的计划：这一步算失败（退出），不写一份空计划冒充结果。"""
    with pytest.raises(SystemExit) as e:
        run_curate(RuntimeError('调模型失败'), '我想了想，还是不给 JSON 了')
    assert e.value.code not in (0, None)
    assert not (issue_with_topics.work / 'plan.json').exists()


def test_main_skips_when_input_unchanged(run_curate):
    """输入没变时不再问模型（重跑整期时省掉这一步），plan.json 原样。"""
    full = {'leads': [item('t01')], 'calendar': [item('t02')], 'threads': [], 'notes': [item('t03')], 'news': [], 'dropped': []}
    first_model, first = run_curate(full)
    second_model, second = run_curate({'leads': [item('t03')]})
    assert first_model.labels == ['curate1'] and second_model.labels == []
    assert second == first


def test_main_reruns_when_feedback_changes(run_curate, data_dir, put):
    """读者新标了多报、少报，输入就变了：要重新问模型。"""
    full = {'leads': [item('t01')], 'calendar': [item('t02')], 'threads': [], 'notes': [item('t03')], 'news': [], 'dropped': []}
    run_curate(full)
    put(data_dir / 'feedback.jsonl', fb('20261211', 'L1', 'more', '模型降价') + '\n')
    model, _ = run_curate(full)
    assert model.labels == ['curate1']


def test_main_with_no_topics_writes_empty_plan(make_issue, write_materials, monkeypatch):
    """这一期一条话题都没有：直接写一份空计划，不问模型。"""
    P = make_issue()
    write_materials(P, [])
    monkeypatch.setattr(curate, 'ask', lambda *a, **k: pytest.fail('不该问模型'))
    monkeypatch.setattr(sys, 'argv', ['curate', P.name])
    curate.main()
    plan = json.loads((P.work / 'plan.json').read_text(encoding='utf-8'))
    assert all(plan[k] == [] for k in (*curate.BLOCKS, 'dropped'))
