"""生成页面：读写稿结果，生成这一期的三栏阅读页；加「海报」参数时再出电脑版、手机版两张海报（网页，截图或打印成图）。

用法：python3 -I 页面/生成页面.py <期号> [海报]
读：<期>/中间/ 的 写稿结果.json、整理结果.json、消息表.json、花名册.json；<期>/原始消息/图、头像；<期>/私密/今日交流*.json
写：<期>/三栏阅读.html；跑过今日交流的再写 今日交流.js（私聊内容单独一个文件，不进页面 HTML，也不进海报）
- 右栏原话按整理结果里这条话题的全部 msg_ids 从消息表取；图片按文件内容去重，链接按网址和标题去重。
- 页面左边的期数栏列出最近 10 期，点了切到那一期（同一个数据目录下的相邻文件夹）。
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '流水线'))
from 公共 import BJ, CFG, 数据, 期, 读  # noqa: E402

HERE = Path(__file__).resolve().parent
P = 期(sys.argv[1])
POSTER = sys.argv[2:] == ['海报']
D, OUT = P.中间, P.根
out = 读(D / '写稿结果.json')
res = {t['topic_id']: t for t in 读(D / '整理结果.json')['topics']}
table = 读(D / '消息表.json')
roster = 读(D / '花名册.json')
NONAME = ('', '-', '一位无昵称群友', '（昵称是不可见字符）')
people = {k: ('群友' if v['status'] == 'invisible' or v['display'] in NONAME else v['display']) for k, v in roster.items()}
day = lambda m: datetime.fromtimestamp(m['ts'], BJ).date()
last_day = max((day(m) for m in table.values()), default=None)


def rough(m):
    """大概的时间：比这一期最后一天早的写「昨晚」，否则按钟点写凌晨、上午……"""
    if day(m) < last_day:
        return '昨晚'
    h = datetime.fromtimestamp(m['ts'], BJ).hour
    return '凌晨' if h < 6 else '上午' if h < 11 else '中午' if h < 14 else '下午' if h < 18 else '晚上'


def av(sid):
    f = hashlib.md5(sid.encode()).hexdigest()[:12] + '.jpg' if sid else None
    return f if f and (P.头像 / f).exists() else None


def digest(f):
    p = P.图 / f
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


items = []
for c in out['items']:
    ids = sorted({i for i in res[c['topic_id']].get('msg_ids', []) if i in table}, key=lambda i: table[i]['ts'])
    msgs = []
    for i in ids:
        m = table[i]
        q = table.get(m.get('reply_to') or '', {})
        msgs.append({'g': m['group'], 'who': '群友' if (m['sender'] or '').strip() in NONAME else m['sender'], 't': m['t'][6:11],
                     'text': m.get('text') or '', 'img': m.get('image'), 'link': m.get('link'), 'av': av(m.get('sender_id')), 'p': m.get('pid'),
                     'quote': f"{q.get('sender') or ''}：{(q.get('text') or ('[图片]' if q.get('image') else ''))[:60]}" if q else ''})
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
    items.append({k: c.get(k) for k in ('topic_id', 'section', 'urgent', 'depth', 'title', 'brief', 'points', 'check', 'sides', 'views')}
                 | {'n': len(ids), 'groups': len({table[i]['g'] for i in ids}), 'when': rough(table[ids[0]]) if ids else '',
                    'msgs': msgs, 'links': links, 'imgs': imgs})

# 期数栏：同一数据目录下最近 10 期（含这一期）
periods = sorted({d.name for d in (数据 / '期').iterdir() if (d / '三栏阅读.html').exists()} | {P.号}, reverse=True)[:10]
label = lambda n: f'{int(n[4:6])}/{int(n[6:8])} {n[8:]}' if len(n) >= 9 and n[:8].isdigit() else n
meta = {'issue': out.get('issue', ''), 'period': P.号, 'sub': f'读了 {len({m["g"] for m in table.values()})} 个群 {len(table)} 条消息，整理出 {len(items)} 条',
        'people': people, 'editor_note': out.get('editor_note'), 'img_base': os.path.relpath(P.图, OUT) + '/', 'av_base': os.path.relpath(P.头像, OUT) + '/',
        'periods': [{'n': n, 'label': label(n), 'href': f'../{n}/三栏阅读.html'} for n in periods]}
data = f'const ITEMS = {json.dumps(items, ensure_ascii=False)};\nconst META = {json.dumps(meta, ensure_ascii=False)};'.replace('</', '<\\/')   # 聊天原文里的 </script> 会提前结束脚本

# 今日交流：私聊内容，单独写 今日交流.js；没跑今日交流（或配置里关了）就不写，页面上整块不显示
TALK = P.私密 / '今日交流.json'
if not TALK.exists() or not CFG.get('今日交流', {}).get('开启', True):
    (OUT / '今日交流.js').unlink(missing_ok=True)   # 关掉今日交流以后，别让以前生成的还显示
else:
    raw = 读(P.私密 / '今日交流-原始.json', {'private': [], 'groups': []})
    avs = 读(P.私密 / '今日交流-头像.json', {})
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
    chat = {'rows': 读(TALK), 'sessions': sessions}
    (OUT / '今日交流.js').write_text('window.CHAT = ' + json.dumps(chat, ensure_ascii=False).replace('</', '<\\/') + ';\n', encoding='utf-8')
(OUT / '三栏阅读.html').write_text((HERE / '三栏阅读.模板.html').read_text(encoding='utf-8').replace('/*DATA*/', data), encoding='utf-8')
if POSTER:   # 对外的海报：电脑版、手机版各一份。HTML 可能被整份发出去，所以只放海报上显示的东西：不带群聊原话、图片、链接和今日交流
    p_items = [{k: v for k, v in it.items() if k not in ('msgs', 'links', 'imgs')} for it in items]
    used = set(re.findall(r'\[\[(P\d{3})\]\]', json.dumps(p_items, ensure_ascii=False)))
    p_meta = {k: v for k, v in meta.items() if k not in ('img_base', 'av_base', 'periods')} | {'people': {k: v for k, v in people.items() if k in used}}
    p_data = f'const ITEMS = {json.dumps(p_items, ensure_ascii=False)};\nconst META = {json.dumps(p_meta, ensure_ascii=False)};'.replace('</', '<\\/')
    poster = (HERE / '海报.模板.html').read_text(encoding='utf-8').replace('/*DATA*/', p_data)
    (OUT / '海报.html').write_text(poster, encoding='utf-8')
    (OUT / '海报-手机.html').write_text(poster.replace("const VIEW = 'pc';", "const VIEW = 'm';"), encoding='utf-8')
print(len(items), '条 →', OUT / '三栏阅读.html')
