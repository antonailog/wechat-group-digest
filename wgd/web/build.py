"""生成页面：读成稿结果，生成这一期的三栏阅读页。

用法：python -m wgd.web.build <期号>
读：<期>/work/ 的 draft.json、topics.json、messages.json、roster.json；<期>/raw/images、avatars；<期>/private/talk*.json
写：<期>/reader.html；跑过今日交流的再写 talk.js（私聊内容单独一个文件，不进页面 HTML）
- 页面上的条目分五块（头条、日程、主题、速记、外部消息），外加没收的；一条内容可能由几条话题合成，右栏原话按话题一段一块。
- 右栏原话按 topics.json 里每条话题的全部 msg_ids 从 messages.json 取；图片按文件内容去重，链接按网址和标题去重。
- 页面左栏顶上的期数导航列出同一数据目录下的全部各期，点了切到那一期（相邻文件夹）；从本机网站打开时改用网站上现有的。
"""
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from wgd.common import BJ, CFG, ISSUES, Issue, read_json, scrub_codes
from wgd.web import legacy

HERE = Path(__file__).resolve().parent
P = Issue(sys.argv[1])
D, OUT = P.work, P.root
draft = read_json(D / 'draft.json')
res = {t['topic_id']: t for t in read_json(D / 'topics.json')['topics']}
table = read_json(D / 'messages.json')
NONAME = ('', '-', '一位无昵称群友', '（昵称是不可见字符）')
codes = set(read_json(D / 'roster.json', {})) | {m.get('g') for m in table.values()}
scrub = lambda t: scrub_codes(t, codes)   # 整理时的标题、摘要里带群友和群的编号，上页面前抹掉


def rough(ts):
    h = datetime.fromtimestamp(ts, BJ).hour
    return '凌晨' if h < 6 else '上午' if h < 11 else '中午' if h < 14 else '下午' if h < 18 else '晚上'


def av(sid):
    f = hashlib.md5(sid.encode()).hexdigest()[:12] + '.jpg' if sid else None
    return f if f and (P.avatars / f).exists() else None


def digest(f):
    p = P.images / f
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


def messages_of(tid):
    ids = sorted({i for i in res.get(tid, {}).get('msg_ids', []) if i in table}, key=lambda i: table[i]['ts'])
    out = []
    for i in ids:
        m = table[i]
        q = table.get(m.get('reply_to') or '', {})
        out.append({'g': m['group'], 'who': '群友' if (m['sender'] or '').strip() in NONAME else m['sender'], 't': m['t'][6:11], 'ts': m['ts'], 's': tid,
                    'text': m.get('text') or '', 'img': m.get('image'), 'link': m.get('link'), 'av': av(m.get('sender_id')),
                    'quote': f"{q.get('sender') or ''}：{(q.get('text') or ('[图片]' if q.get('image') else ''))[:60]}" if q else ''})
    return out


def shell(srcs):
    """一条内容的公共部分：几条来源话题的原话（一条话题一段）、链接、图、条数、图标用的类型。"""
    msgs = [m for s in srcs for m in messages_of(s)]
    links, seen_l = [], set()
    for m in msgs:
        lk = m.get('link') or {}
        key = (lk.get('url'), (lk.get('title') or '').strip())
        if lk.get('url') and key[0] not in seen_l and key[1] not in seen_l:
            seen_l.update(k for k in key if k)
            links.append(lk)
    imgs, seen_i = [], set()
    for m in msgs:
        if m.get('img') and (h := digest(m['img'])) and h not in seen_i:
            seen_i.add(h)
            imgs.append(m['img'])
    first = res.get(srcs[0], {}) if srcs else {}
    return {'msgs': msgs, 'links': links, 'imgs': imgs, 'n': len(msgs), 'groups': len({m['g'] for m in msgs}), 'when': rough(min(m['ts'] for m in msgs)) if msgs else '',
            'parts': [{'id': s, 'h': scrub(res.get(s, {}).get('headline', ''))} for s in srcs], 'section': first.get('section', ''), 'msg_type': first.get('msg_type', ''),
            'check': None, 'points': [], 'views': []}


items = []
for tier, key in (('lead', 'leads'), ('thread', 'threads')):
    for it in draft[key]:
        items.append(shell(it['sources']) | {'topic_id': it['id'], 'tier': tier, 'depth': 'full', 'title': it.get('title', ''), 'brief': it.get('lede', ''),
                                         'points': [{'label': p['k'], 'text': p['v']} for p in it.get('points') or []],
                                         'views': [{'tag': p['k'], 'text': p['v']} for p in it.get('views') or []],
                                         'check': {'status': '有出入', 'note': it['caveat']} if it.get('caveat') else None})
for it in draft['calendar']:
    items.append(shell(it['sources']) | {'topic_id': it['id'], 'tier': 'cal', 'msg_type': '活动/直播', 'depth': 'brief', 'title': it.get('what', ''),
                                     'brief': f"{it.get('when', '')}，{it.get('how', '')}", 'cal': {'when': it.get('when', ''), 'how': it.get('how', '')}})
for tier, key in (('note', 'notes'), ('news', 'news')):
    for it in draft[key]:
        items.append(shell(it['sources']) | {'topic_id': it['id'], 'tier': tier, 'depth': 'brief', 'title': it.get('title', ''), 'brief': it.get('text', '')})
for d in draft.get('dropped', []):   # 没收的：页面左栏最底下收成一行，点开能看，用整理时的标题和摘要
    t = res.get(d['id'])
    if t:
        items.append(shell([d['id']]) | {'topic_id': d['id'], 'tier': 'rest', 'reason': d['reason'], 'depth': 'brief', 'title': scrub(t.get('headline', '')), 'brief': scrub(t.get('topic_summary', ''))})

shown = sum(1 for c in items if c['tier'] != 'rest')
# 期数导航：同一数据目录下的全部各期（含这一期）
periods = sorted({d.name for d in ISSUES.iterdir() if (d / 'reader.html').exists() or (d / legacy.PAGE).exists()} | {P.name},
                 key=lambda n: (n[:8], {'早': 0, '晚': 2}.get(n[8:], 1)), reverse=True)   # 新的在前；1.x 的同一天里：晚报、（每天一期）、早报，和网站列表一致
meta = {'issue': draft.get('issue', ''), 'period': P.name, 'today': draft.get('today', ''),
        'stats': [[len({m['group'] for m in table.values()}), '个群'], [len(table), '条消息'], [len(res), '个话题'], [shown, '条', 'mu']],
        'img_base': os.path.relpath(P.images, OUT) + '/', 'av_base': os.path.relpath(P.avatars, OUT) + '/',
        'static': bool(os.environ.get('WGD_STATIC')),   # 给静态导出的示例用：页面不去问本机网站
        'periods': [{'n': n, 'href': f'../{n}/{legacy.PAGE if legacy.is_legacy(n) else "reader.html"}'} for n in periods]}
data = f'const ITEMS = {json.dumps(items, ensure_ascii=False)};\nconst META = {json.dumps(meta, ensure_ascii=False)};'.replace('<', '\\u003c')   # 聊天原文里的 </script>、<!--、<script 会打乱页面的脚本：所有 < 都写成转义

# 今日交流：私聊内容，单独写 talk.js；没跑今日交流（或配置里关了）就不写，页面上整块不显示
TALK = P.private / 'talk.json'
if not TALK.exists() or not CFG.get('talk', {}).get('enabled', True):
    (OUT / 'talk.js').unlink(missing_ok=True)   # 关掉今日交流以后，别让以前生成的还显示
else:
    raw = read_json(P.private / 'talk-raw.json', {'private': [], 'groups': []})
    avs = read_json(P.private / 'talk-avatars.json', {})
    m2 = lambda r, who: {'id': r.get('id'), 't': r['time'][6:] if r.get('id') else r['time'],   # 上下文常是前一天的，带上日期
                         'me': r['me'], 'who': r.get('sender') or who, 'text': r.get('text', ''), 'quote': r.get('quote', '')}
    sessions = [{'kind': '私聊', 'name': p['name'], 'av': avs.get(p['name']), 'msgs': [m2(r, p['name']) for r in p['context_before'] + p['messages']]}
                for p in raw.get('private', [])]
    for g in raw.get('groups', []):
        ms, seen = [], set()
        for r in g['messages']:
            for x in r.get('context_before', []) + [r]:
                k = (x['time'], x.get('sender'), x.get('text'))
                if k not in seen:
                    seen.add(k)
                    ms.append(m2(x, ''))
        sessions.append({'kind': '群', 'name': g['name'], 'msgs': ms})
    chat = {'rows': read_json(TALK), 'sessions': sessions}
    (OUT / 'talk.js').write_text('window.CHAT = ' + json.dumps(chat, ensure_ascii=False).replace('</', '<\\/') + ';\n', encoding='utf-8')
(OUT / 'reader.html').write_text((HERE / 'reader.html').read_text(encoding='utf-8').replace('/*DATA*/', data), encoding='utf-8')
print(shown, '条（另有没收的', len(items) - shown, '条）→', OUT / 'reader.html')
