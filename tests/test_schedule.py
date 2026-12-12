"""定时出报（wgd.schedule）里算「现在该出哪一期」的部分。测试配置：每天 07:00 出报，第一期从 2026-12-11 21:00 开始算，东八区。"""
from datetime import datetime

import pytest

from wgd import schedule
from wgd.common import BJ


def at(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=BJ)


def show(due):
    return [(name, f'{start:%Y-%m-%d %H:%M}', f'{end:%Y-%m-%d %H:%M}') for name, start, end in due]


def test_due_before_todays_run_time_points_at_yesterdays_issue():
    """还没到今天的出报时刻：该出的是昨天那一期（睡过头补的就是它），期号是出报那天的年月日，覆盖整 24 小时。"""
    assert show(schedule.due(at('2026-12-14 06:59'))) == [('20261213', '2026-12-12 07:00', '2026-12-13 07:00')]


def test_due_exactly_at_run_time_is_todays_issue():
    """正好到出报时刻：就该出今天这一期了。"""
    assert show(schedule.due(at('2026-12-14 07:00'))) == [('20261214', '2026-12-13 07:00', '2026-12-14 07:00')]


@pytest.mark.parametrize('now', ['2026-12-14 07:01', '2026-12-14 12:30', '2026-12-14 23:59'])
def test_due_after_run_time_stays_on_todays_issue(now):
    """过了出报时刻，这一整天该出的都是今天这一期。"""
    assert show(schedule.due(at(now))) == [('20261214', '2026-12-13 07:00', '2026-12-14 07:00')]


def test_due_only_latest_issue_after_long_sleep():
    """睡了好几天醒来：只补最近的一期，不把中间每天的都补出来。"""
    assert [name for name, _, _ in schedule.due(at('2026-12-20 09:00'))] == ['20261220']


def test_first_issue_starts_at_configured_start():
    """配置的起始时刻晚于前一天的出报时刻：第一期从起始时刻开始，不满一天。"""
    assert show(schedule.due(at('2026-12-12 07:00'))) == [('20261212', '2026-12-11 21:00', '2026-12-12 07:00')]
    assert show(schedule.due(at('2026-12-13 06:00'))) == [('20261212', '2026-12-11 21:00', '2026-12-12 07:00')]


def test_second_issue_is_a_full_day():
    """第二期起就是整 24 小时，和第一期首尾相接、不重不漏。"""
    assert show(schedule.due(at('2026-12-13 07:00'))) == [('20261213', '2026-12-12 07:00', '2026-12-13 07:00')]


@pytest.mark.parametrize('now', ['2026-12-01 12:00', '2026-12-11 20:59', '2026-12-11 21:00', '2026-12-11 23:30', '2026-12-12 06:59'],
                         ids=['起始还在未来', '差一分钟到起始', '正好是起始', '过了起始但还没到第一个出报时刻', '第一个出报时刻前一分钟'])
def test_nothing_due_before_first_run_time_after_start(now):
    """起始时刻之后的第一个出报时刻还没到：什么都不出（起始之前的不补）。"""
    assert schedule.due(at(now)) == []


def test_due_window_carries_configured_timezone():
    """时间窗带着配置的时区，和导出、页面上用的是同一个。"""
    (_, start, end), = schedule.due(at('2026-12-14 08:00'))
    assert start.tzinfo is not None and start.utcoffset() == end.utcoffset() == BJ.utcoffset(None)


# ---------- done ----------
@pytest.fixture
def run_json(data_dir, put):
    def write(name, content):
        return put(data_dir / 'issues' / name / 'run.json', content)
    return write


def test_done_false_without_run_record(data_dir):
    """这一期还没跑过（没有 run.json，甚至没有文件夹）：没出完。"""
    assert schedule.done('20261212', at('2026-12-11 21:00')) is False


def test_done_true_when_finished_with_same_window(run_json):
    """run.json 写了 finished：出完了，不再跑。"""
    run_json('20261212', {'issue': '20261212', 'window': ['2026-12-11 21:00', '2026-12-12 07:00'], 'started': '2026-12-12 07:00:05', 'finished': '2026-12-12 07:45:00'})
    assert schedule.done('20261212', at('2026-12-11 21:00')) is True


def test_done_false_while_unfinished(run_json):
    """跑到一半断了（没有 finished）：没出完，下次检查会接着跑。"""
    run_json('20261212', {'issue': '20261212', 'window': ['2026-12-11 21:00', '2026-12-12 07:00'], 'started': '2026-12-12 07:00:05', 'steps': []})
    assert schedule.done('20261212', at('2026-12-11 21:00')) is False


def test_done_true_even_when_window_differs(run_json):
    """同一个期号手动按别的时间窗出过（wgd run）：也算这一期出完了，定时任务不再出一遍。"""
    run_json('20261212', {'issue': '20261212', 'window': ['2026-12-11 07:00', '2026-12-12 07:00'], 'finished': '2026-12-12 07:45:00'})
    assert schedule.done('20261212', at('2026-12-11 21:00')) is True


def test_done_only_looks_at_its_own_issue(run_json):
    """别的期出完了不算这一期出完。"""
    run_json('20261211', {'issue': '20261211', 'window': ['2026-12-10 07:00', '2026-12-11 07:00'], 'finished': '2026-12-11 07:45:00'})
    assert schedule.done('20261212', at('2026-12-11 21:00')) is False
