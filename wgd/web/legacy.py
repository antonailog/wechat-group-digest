"""1.x 版出的早报、晚报：期号带「早」「晚」（20261208早），文件夹里的文件名是中文，页面是当时生成好的。
这里只负责把它们列进往期列表、把页面要的文件给出去；不再生成这种格式。
"""
import re

from wgd.common import read_json

PAGE = '三栏阅读.html'
ALLOWED = re.compile(r'^(三栏阅读\.html|今日交流\.js|原始消息/(图|头像)/[^/]+)$')
SECTIONS = ['风险与变动', '活动与机会', '宏观与市场', '行业要闻', '产品与工具', '实战与复盘', '资料与讨论']
_cache = {}


def is_legacy(name):
    return name[8:] in ('早', '晚')


def _summary(d):
    """当时的写稿结果里列表页要的：必看标题、7 个栏目各几条、配图、编者导读、读了几个群几条消息。"""
    fs = [d / '中间/写稿结果.json', d / '中间/整理结果.json', d / '中间/消息表.json']
    key = tuple(f.stat().st_mtime if f.exists() else 0 for f in fs)
    if _cache.get(d.name, (None,))[0] == key:
        return _cache[d.name][1]
    w = read_json(fs[0], {}) if fs[0].exists() else {}
    topics = {t['topic_id']: t for t in (read_json(fs[1], {}) if fs[1].exists() else {}).get('topics', [])}
    items = [it for it in w.get('items', []) if it.get('topic_id')]
    table = read_json(fs[2], {}) if fs[2].exists() else {}
    cnt = {}
    for it in items:
        cnt[it['section']] = cnt.get(it['section'], 0) + 1
    imgs = []
    for it in sorted(items, key=lambda it: (not it.get('urgent'), it.get('depth') != 'full')):
        for x in topics.get(it['topic_id'], {}).get('selected_images') or []:
            f = x.get('file', '') if isinstance(x, dict) else x
            if f and f not in {i['f'] for i in imgs} and (d / '原始消息/图' / f).is_file():
                imgs.append({'f': f, 'id': it['topic_id'], 't': it.get('title', '')})
    out = {'issue': w.get('issue', ''), 'note': re.sub(r'\[\[t\d+\]\]', '', (w.get('editor_note') or {}).get('text', '')),
           'ids': [it['topic_id'] for it in items],
           'must': [{'id': it['topic_id'], 't': it.get('title', '')} for it in items if it.get('urgent')],
           'secs': [[k, cnt[k]] for k in [*SECTIONS, *sorted(set(cnt) - set(SECTIONS))] if cnt.get(k)],
           'imgs': imgs[:6], 'groups': len({m.get('g') for m in table.values()}) if table else None, 'messages': len(table) if table else None}
    _cache[d.name] = (key, out)
    return out


def issue_info(d):
    r = read_json(d / '运行记录.json', {})
    res = r.get('结果') or {}
    ok = (d / PAGE).exists() and '结束' in r
    empty = {'issue': '', 'note': '', 'ids': [], 'must': [], 'secs': [], 'imgs': [], 'groups': None, 'messages': None}
    return {'n': d.name, 'win': r.get('时间窗', []), 'end': r.get('结束', ''), 'state': 'done' if ok else 'failed',
            'count': res.get('条数'), 'leads': res.get('必看'), 'legacy': True} | (_summary(d) if ok else empty)


def old_list(issues):
    """1.x 的三栏页问 /api/期 时要的样子：只用到期号和「出完」没有。"""
    return [{'n': p['n'], 'state': {'done': '出完', 'running': '在跑'}.get(p['state'], '没出完')} for p in issues]
