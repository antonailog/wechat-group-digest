"""图片抽字（wgd.pipeline.ocr）的调度部分：哪些图要抽、抽过的不重抽、失败的下次补。模型换成预制回答，读图片尺寸（macOS 的 sips）换成查表。"""
import json
import sys

import pytest

from wgd.pipeline import ocr

GOOD = '```json\n{"img_kind": "poster", "summary": "活动海报", "ocr_text": "周六 14:00 海淀"}\n```'


class Killed(BaseException):
    """模拟这一步被中途杀掉（超时被总入口停掉、Ctrl+C）：不是普通的调用失败。"""


class FakeModel:
    """顶替 ask：按文件名给预制的回答（没列的给 GOOD），记下看了哪些图。"""

    def __init__(self, **by_file):
        self.by_file, self.seen, self.vision = by_file, [], []

    def __call__(self, label, prompt, log_dir, attachments=(), timeout=1800, vision=False):
        name = attachments[0].name
        self.seen.append(name)
        self.vision.append(vision)
        r = self.by_file.get(name.split('.')[0], GOOD)
        if isinstance(r, BaseException):
            raise r
        return r


@pytest.fixture
def run_ocr(make_issue, put, monkeypatch):
    """三张够大的图 a、b、c 和一张缩略图 thumb。run(...) 跑一遍图片抽字（并发 1，顺序固定），返回 (看了哪些图, ocr.json)。"""
    P = make_issue()
    sizes = {'a.jpg': (1080, 1920), 'b.jpg': (800, 600), 'c.jpg': (640, 480), 'thumb.jpg': (150, 150)}
    for name in sizes:
        put(P.images / name, b'\xff\xd8\xff\xe0' + name.encode())
    monkeypatch.setattr(ocr, 'size', lambda p: sizes[p.name])
    monkeypatch.setattr(sys, 'argv', ['ocr', P.name, '1'])

    def run(**by_file):
        model = FakeModel(**by_file)
        monkeypatch.setattr(ocr, 'ask', model)
        try:
            ocr.main()
        except Killed:
            pass
        f = P.work / 'ocr.json'
        return model, json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
    return run


def test_ocr_reads_every_big_image_and_skips_thumbnails(run_ocr):
    """够清楚的图每张都交给模型（按看图的用法调），结果连同尺寸记进 ocr.json；缩略图不调模型，记成看不清。"""
    model, res = run_ocr()
    assert sorted(model.seen) == ['a.jpg', 'b.jpg', 'c.jpg'] and all(model.vision)
    assert res['a.jpg'] == {'w': 1080, 'h': 1920, 'status': 'readable', 'img_kind': 'poster', 'summary': '活动海报', 'ocr_text': '周六 14:00 海淀'}
    assert res['thumb.jpg'] == {'w': 150, 'h': 150, 'status': 'thumb_unreadable'}
    assert set(res) == {'a.jpg', 'b.jpg', 'c.jpg', 'thumb.jpg'}


def test_ocr_does_not_redo_finished_images(run_ocr):
    """抽过的图重跑时不再问模型，结果原样。"""
    _, first = run_ocr()
    model, second = run_ocr()
    assert model.seen == [] and second == first


def test_ocr_failure_is_recorded_and_retried_next_run(run_ocr):
    """某张图调模型失败：记下 error、不拦别的图；下次跑只补这一张，补上以后 error 没了。"""
    model, res = run_ocr(b=RuntimeError('调模型失败（HTTP 500）'))
    assert 'HTTP 500' in res['b.jpg']['error'] and 'summary' not in res['b.jpg']
    assert res['a.jpg']['summary'] == res['c.jpg']['summary'] == '活动海报'
    model, res = run_ocr()
    assert model.seen == ['b.jpg']
    assert 'error' not in res['b.jpg'] and res['b.jpg']['summary'] == '活动海报'


def test_ocr_unreadable_answer_counts_as_failure(run_ocr):
    """模型的回答读不出 JSON：这张图记 error，别的照常。"""
    model, res = run_ocr(b='这张图我看不了')
    assert 'error' in res['b.jpg'] and res['c.jpg']['summary'] == '活动海报'


def test_ocr_non_object_answer_counts_as_failure(run_ocr):
    """模型的回答是 JSON、但不是一个对象：同样只算这张图失败，不让整步崩掉。"""
    model, res = run_ocr(b='```json\n[1, 2]\n```')
    assert 'error' in res['b.jpg'] and res['c.jpg']['summary'] == '活动海报'


def test_ocr_interrupted_run_is_resumed(run_ocr):
    """抽到一半被停掉（超时、Ctrl+C）：重跑时把没抽完的补上，而不是当它们已经抽过。"""
    run_ocr(b=Killed(), c=Killed())
    model, res = run_ocr()
    assert sorted(model.seen) == ['b.jpg', 'c.jpg']
    assert res['b.jpg'].get('summary') == res['c.jpg'].get('summary') == '活动海报'
