"""预处理：把原始消息整理成一张消息表和一份花名册，给切段和后面各步用。只用代码，不调模型。

用法：python -m wgd.pipeline.preprocess <期号>
读：<期>/raw/*.jsonl、<期>/work/ocr.json（先跑 图片抽字）　写：<期>/work/messages.json、roster.json
做的事：过滤系统消息和纯表情；按回复关系连成回复链；给发言人按发言条数编号 P001…（模型只见编号，不见昵称）；
图片按 90 秒内同一人的文字绑定；@ 昵称换成 @昵称[Pxxx]；跨群重复的图、链接、长文标出来；每条消息生成给模型看的一行。
"""
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from wgd.common import BJ, Issue, read_json, selected_groups, write_json

INVISIBLE = '（昵称是不可见字符）'
PLACEHOLDERS = {'[图片]', '[分享消息]', '[引用消息]', '[视频]', '[文件]'}
SHARE_TYPES = {'引用消息', '公众号链接', '合并转发', '视频号'}
STATUS_TAIL = re.compile(r'[（(][^（）()]{0,12}(回复|感冒|忙|休假|勿扰|看到会回)[^（）()]*[）)]$')


def norm(s):
    return re.sub(r'\s+', ' ', (s or '').replace('&amp;', '&')).strip()


def clean_url(u):
    p = urlparse(u)
    if 'mp.weixin.qq.com' in p.netloc:
        q = parse_qs(p.query)
        keep = {k: q[k][0] for k in ('__biz', 'mid', 'idx', 'sn') if k in q}
        return f'{p.scheme}://{p.netloc}{p.path}?' + '&'.join(f'{k}={v}' for k, v in keep.items())
    return u


def ts(m):
    """导出时存了完整时间戳 ts，按配置时区换算（不再按月日拼一个写死的年份）。"""
    return datetime.fromtimestamp(m['ts'], BJ).replace(tzinfo=None)


def load(P):
    real = {stem: name for _, name, stem in selected_groups()}   # 导出文件名 → 群名（文件名里替换掉了 / : 这类字符）
    groups = []
    for f in P.raw.glob('*.jsonl'):
        rows = [json.loads(l) for l in f.read_text(encoding='utf-8').split('\n') if l.strip()]
        groups.append((real.get(f.stem, f.stem), rows))
    groups.sort(key=lambda g: -len(g[1]))
    msgs = []
    for i, (name, rows) in enumerate(groups, 1):
        g = f'G{i:02d}'
        for r in rows:
            msgs.append({**r, 'g': g, 'gname': name, 'mid': f"{g}-{r['id']}", 'dt': ts(r)})
    return [(f'G{i:02d}', n) for i, (n, _) in enumerate(groups, 1)], msgs


def main():
    P = Issue(sys.argv[1])
    RAW = P.raw
    gl, msgs = load(P)
    ocr = read_json(P.work / 'ocr.json', {})
    by_g = defaultdict(list)
    for m in msgs:
        by_g[m['g']].append(m)

    # 步骤 A 的原料：每个 sender_id 的昵称计数；每群 昵称 → sender_id
    nicks = defaultdict(Counter)
    for m in msgs:
        if m['sender_id'] and m['type'] != '系统消息':
            nicks[m['sender_id']][m['sender']] += 1
    aliases = defaultdict(set)

    def ids_for(g, name):
        """群里叫这个名字（昵称或已知别名）的人。"""
        return {m['sender_id'] for m in by_g[g] if m['sender_id'] and (m['sender'] == name or name in aliases[m['sender_id']])}

    # 步骤 D：回复链。两遍：第一遍按原文匹配（顺便收别名），第二遍处理占位符
    def l1(m, prev):
        q = m['quote']
        qt = norm(q['text'])
        if not qt or q['text'] in PLACEHOLDERS:
            return None
        hits = [x for x in prev if x['text'] and (norm(x['text']) == qt or norm(x['text']).startswith(qt))]
        if not hits:
            return None
        same = [x for x in hits if x['sender'] == q['sender'] or q['sender'] in aliases[x['sender_id']] or x['sender_id'] == q['sender']]
        t = (same or hits)[-1]
        if q['sender'] and q['sender'] not in (t['sender'], t['sender_id']):
            aliases[t['sender_id']].add(q['sender'])
        return t

    def l2(m, prev):
        q = m['quote']
        if q['text'] not in PLACEHOLDERS:
            return None
        who = ids_for(m['g'], q['sender']) if q['sender'] else set()
        cand = [x for x in prev if (not who or x['sender_id'] in who) and (m['dt'] - x['dt']).total_seconds() <= 86400]
        if q['text'] == '[图片]':
            cand = [x for x in cand if x['type'] == '图片']
        elif q['text'] in ('[分享消息]', '[引用消息]'):
            cand = [x for x in cand if x['type'] in SHARE_TYPES]
        elif q['text'] == '[视频]':
            cand = [x for x in cand if x['type'] in ('视频', '视频号')]
        else:
            cand = []
        return cand[-1] if cand else None

    for g, L in by_g.items():
        for i, m in enumerate(L):
            if 'quote' in m:
                t = l1(m, [x for x in L[:i] if x['type'] != '系统消息'])
                if t:
                    m['reply_to'] = t['mid']
    for g, L in by_g.items():
        for i, m in enumerate(L):
            if 'quote' in m and 'reply_to' not in m:
                t = l2(m, [x for x in L[:i] if x['type'] != '系统消息'])
                m['reply_to'] = t['mid'] if t else 'EXT'

    # 步骤 B：过滤（被有效消息引用的不删）
    referenced = {m['reply_to'] for m in msgs if m.get('reply_to') not in (None, 'EXT')}
    filt = Counter()
    for m in msgs:
        drop = None
        if m['type'] == '系统消息':
            drop = 'system'
        elif m['type'] == '表情包' and not m['text']:
            drop = 'sticker'
        elif m['type'] == '视频号' and not m['text'] and '不支持展示' in m.get('link', {}).get('title', ''):
            drop = 'unsupported'
        if drop and m['mid'] not in referenced:
            m['drop'] = drop
            filt[drop] += 1
    kept = [m for m in msgs if 'drop' not in m]

    # 步骤 A：编号（按有效发言条数，多的在前）、昵称、别名、身份硬信号
    cnt = Counter(m['sender_id'] for m in kept if m['sender_id'])
    first = {}
    for m in kept:
        first.setdefault(m['sender_id'], m['dt'])
    order = sorted(cnt, key=lambda s: (-cnt[s], first[s]))
    pid = {s: f'P{i:03d}' for i, s in enumerate(order, 1)}
    roster = {}
    for s in order:
        c = nicks[s]
        raw = c.most_common(1)[0][0]
        vis = [n for n in c if n != INVISIBLE]
        al = (set(c) | aliases[s]) - {raw}
        if raw == INVISIBLE and not vis:
            disp, status = '（无可见昵称）', 'invisible'
        else:
            base = min(vis, key=len) if vis else raw
            disp, status = STATUS_TAIL.sub('', base).strip() or base, 'normal'
        roster[s] = {'id': pid[s], 'display': disp, 'raw': raw, 'aliases': sorted(al - {INVISIBLE}), 'status': status,
                     'role_hint': '企业微信官方/社群号' if s.endswith('@openim') else ''}

    # 步骤 C：图片状态和绑定
    for m in kept:
        if m['type'] == '图片' and m.get('image'):
            o = ocr.get(m['image'], {'status': 'missing'})
            m['img'] = o
            if o.get('status') == 'readable':
                L = [x for x in by_g[m['g']] if 'drop' not in x and x['sender_id'] == m['sender_id'] and x['type'] in ('普通文本', '引用消息', '公众号链接')
                     and abs((x['dt'] - m['dt']).total_seconds()) <= 90]
                before = [x for x in L if x['dt'] <= m['dt']]
                after = [x for x in L if x['dt'] > m['dt']]
                t = before[-1] if before else (after[0] if after else None)
                if t:
                    m['attached_to'] = t['mid']

    # 连通分量 → 链号（≥2 条的才编号）
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x
    for m in kept:
        if m.get('reply_to') not in (None, 'EXT'):
            parent[find(m['mid'])] = find(m['reply_to'])
    comp = defaultdict(list)
    for m in kept:
        comp[find(m['mid'])].append(m)
    for g in by_g:
        n = 0
        for m in [x for x in by_g[g] if 'drop' not in x]:
            c = comp[find(m['mid'])]
            if len(c) >= 2 and 'chain' not in c[0]:
                n += 1
                for x in c:
                    x['chain'] = f'T{n:02d}'

    # 步骤 E：@提及、跨群重复
    dup_first = {}
    for m in sorted(kept, key=lambda x: x['dt']):
        key = None
        if m['type'] == '图片' and m.get('image'):
            o = ocr.get(m['image'], {})   # 同一张海报在不同群是不同文件，抽出来的字相同就算重复
            key = ('ocr:' + norm(o['ocr_text'])) if len(norm(o.get('ocr_text', ''))) >= 30 else 'img:' + hashlib.md5((RAW / 'images' / m['image']).read_bytes()).hexdigest()
        elif m.get('link', {}).get('url'):
            key = 'url:' + clean_url(m['link']['url'])
        elif len(norm(m['text'])) >= 30:
            key = 'txt:' + norm(m['text'])
        if key:
            if key in dup_first and dup_first[key]['g'] != m['g']:
                m['cross_dup'] = dup_first[key]['mid']
            dup_first.setdefault(key, m)
    for g, L in by_g.items():
        names = sorted({(n, s) for x in L if x['sender_id'] in roster for s in [x['sender_id']] for n in [roster[s]['raw'], *roster[s]['aliases']] if n and n != INVISIBLE},
                       key=lambda t: (-len(t[0]), t[0], pid[t[1]]))   # 长的在前；同样长的按昵称、编号排，每次跑结果一样
        who = dict(reversed(names))   # 昵称 → 是谁；同一个昵称两个人用时取编号小的
        at = re.compile('@(' + '|'.join(re.escape(n) for n, _ in names) + r')(?!\[P\d{3}\])') if names else None   # 昵称从长到短排着试：「@阿禾同学」不会被「阿禾」截走
        for m in L:
            if at and '@' in m['text'] and 'drop' not in m:
                m['text'] = at.sub(lambda x: f'@{x[1]}[{pid[who[x[1]]]}]', m['text'])

    # 步骤 F：每条一行
    def content(m, fold=True):
        if m['type'] == '图片':
            o = m.get('img', {})
            if o.get('status') == 'readable' and 'error' not in o:
                kind = o.get('img_kind', '')
                dense = kind in ('poster', 'ui_screenshot', 'chart_table', 'chat_doc') and o.get('ocr_text')
                head = f"[图:{m['image']} | {kind} | readable{' | info_dense=true' if dense else ''}]"
                if fold and m.get('cross_dup'):
                    return f"{head} 同 {m['cross_dup']} 图"
                return head + f" {o.get('summary', '')}" + (f"；图中文字：{o['ocr_text'].replace(chr(10), ' / ')}" if o.get('ocr_text') else '')
            if o.get('status') == 'thumb_unreadable':
                return f"[图:{m['image']} | thumb_unreadable | 仅缩略图({o['w']}x{o['h']})无法辨认文字]"
            return f"[图:{m.get('image', '')} | missing]"
        if m['type'] == '公众号链接' or (m.get('link') and m['type'] not in ('引用消息',)):
            lk = m.get('link', {})
            tag = '[视频号]' if m['type'] == '视频号' else '[合并转发]' if m['type'] == '合并转发' else '[链接]'
            s = f"{tag} {lk.get('title', '')}" + (f" | {clean_url(lk['url'])}" if lk.get('url') else '') + (f" | {lk['desc']}" if lk.get('desc') else '')
            return s
        if m['type'] in ('视频', '微信红包', '表情包') and not m['text']:
            return {'视频': '[视频]', '微信红包': '[红包]', '表情包': '[表情]'}[m['type']]
        if m['type'] == '合并转发':
            return '[合并转发] ' + m['text']
        if fold and m.get('cross_dup'):
            return norm(m['text'])[:20] + f"…（正文同 {m['cross_dup']}）"
        return m['text']

    def head(m):
        h = [m['mid'], m['dt'].strftime('%m-%d %H:%M'), pid.get(m['sender_id'], '?')]
        if m.get('reply_to') == 'EXT':
            q = m['quote']
            who = next((pid[s] for s in ids_for(m['g'], q['sender']) if s in pid), q['sender'] or '?')
            h.append(f'-> EXT({who}): "{norm(q["text"])[:60]}"')
        elif m.get('chain'):
            h.append(f"{m['chain']} -> {m['reply_to']}" if m.get('reply_to') else m['chain'])
        if m.get('attached_to'):
            h.append(f"attached_to={m['attached_to']}")
        return h

    def line(m):
        h = head(m)
        if m.get('cross_dup'):
            h.insert(-1 if m.get('attached_to') else len(h), f"cross_dup={m['cross_dup']}")
        return '[' + ' | '.join(h) + '] ' + content(m)


    table = {m['mid']: {'g': m['g'], 'group': m['gname'], 't': m['t'], 'pid': pid.get(m['sender_id']), 'sender': m['sender'], 'sender_id': m['sender_id'],
                        'type': m['type'], 'text': m['text'], 'image': m.get('image'), 'link': m.get('link'), 'cross_dup': m.get('cross_dup'),
                        'head': head(m), 'full': content(m, False), 'fold': content(m), 'chain': m.get('chain'), 'reply_to': m.get('reply_to'),
                        'attached_to': m.get('attached_to'), 'ts': m['ts']} for m in kept}
    write_json(P.work / 'messages.json', table, indent=0)
    write_json(P.work / 'roster.json', {r['id']: {**r, 'sender_id': s} for s, r in roster.items()})
    print('群', len(gl), '消息', len(msgs), '保留', len(kept), '过滤', dict(filt), '发言人', len(cnt),
          '回复链接上', sum(1 for m in kept if m.get('reply_to') not in (None, 'EXT')), 'EXT', sum(1 for m in kept if m.get('reply_to') == 'EXT'),
          '别名', sum(len(v) for v in aliases.values()), '跨群重复', sum(1 for m in kept if m.get('cross_dup')))


if __name__ == '__main__':
    main()
