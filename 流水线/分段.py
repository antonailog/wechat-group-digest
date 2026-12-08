"""切段：把整期消息切成若干段，每段一份分段整理的输入，让每次交给模型的量不超过上限。只用代码。

用法：python3 -I 流水线/分段.py <期号>   （先跑 预处理）
写：<期>/中间/分段/S01.xml …（<segment_meta> <carryover_refs> <groups> <roster scope="segment"> <task_trigger>）、切段.json
大群（超过约 2.8 万字符或 220 条）按字符和条数均分，切点尽量不切断回复链、挑停顿最长的地方；
中小群有跨群重复或群名前缀相同的先并在一起，再按字符数装箱，一段最多 6 个群。
"""
import json
import math
from html import escape
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import 期, 读  # noqa: E402

MAX_CHARS, MAX_MSGS, MAX_GROUPS = 28_000, 220, 6


def main():
    P = 期(sys.argv[1])
    OUT = P.中间 / '分段'
    table = 读(P.中间 / '消息表.json')
    roster = 读(P.中间 / '花名册.json')
    by_g = defaultdict(list)
    for mid, m in table.items():
        by_g[m['g']].append(mid)
    names = {table[v[0]]['g']: table[v[0]]['group'] for v in by_g.values()}
    for g in by_g:
        by_g[g].sort(key=lambda i: table[i]['ts'])
    L = lambda i: len(table[i]['full']) + 40   # 一行的字符数（含行头）

    stat = {}
    for g, ids in by_g.items():
        chars = sum(L(i) for i in ids)
        longest = max(len(table[i]['full']) for i in ids)
        eq = max(len(ids), math.ceil(chars / 120)) if longest >= 1200 else len(ids)
        stat[g] = {'chars': chars, 'msgs': len(ids), 'eq': eq}

    segs = []   # 每段：[(g, [mid…])]
    big = [g for g in by_g if stat[g]['chars'] > MAX_CHARS or stat[g]['eq'] > MAX_MSGS]
    small = [g for g in by_g if g not in big]

    # 大群：均分；切点在目标位置 ±15% 里找，先少断链，再找停顿最长的
    def split(ids, n, span):
        """按「字符、条数各占一半」的累计负载均分成 n 段，切点在目标 ±15% 窗口里挑：先少断链，再挑停顿最长的。"""
        chars = sum(L(i) for i in ids)
        cum, s = [], 0.0
        for i in ids:
            s += 0.5 * L(i) / chars + 0.5 / len(ids)
            cum.append(s)
        cuts, lo = [], 0
        for j in range(1, n):
            win = [k for k in range(lo, len(ids) - 1) if abs(cum[k] - j / n) <= 0.15 / n] or list(range(lo, len(ids) - 1))   # 有一条超长消息时目标窗口可能是空的
            win = [k for k in win if table[ids[k + 1]].get('attached_to') != ids[k] and table[ids[k]].get('attached_to') != ids[k + 1]] or win
            best = min(win, key=lambda k: (sum(1 for a, b in span.values() if a <= k < b), -(table[ids[k + 1]]['ts'] - table[ids[k]]['ts'])))
            cuts.append(best)
            lo = best + 1
        bounds = [0] + [k + 1 for k in cuts] + [len(ids)]
        return [ids[a:b] for a, b in zip(bounds, bounds[1:])]

    for g in sorted(big):
        ids = by_g[g]
        span = {}
        for k, i in enumerate(ids):
            c = table[i]['chain']
            if c:
                span.setdefault(c, [k, k])[1] = k
        n = max(math.ceil(stat[g]['chars'] / MAX_CHARS), math.ceil(stat[g]['msgs'] / MAX_MSGS))
        while True:   # 切完还超硬上限（3.2 万字符、250 条）就多切一段
            parts = split(ids, n, span)
            if all(sum(L(i) for i in x) <= 32_000 and len(x) <= 250 for x in parts):
                break
            n += 1
        segs += [[(g, x)] for x in parts]

    # 中小群：有跨群重复或群名前缀相同的先并成亲和包，再按字符数降序装箱
    def prefix(g):
        return re.split(r'[\s:：·]', names[g])[0]
    pack = {g: {g} for g in small}
    for i in small:
        for j in small:
            if i < j and (prefix(i) == prefix(j) or any(table[x].get('cross_dup', '') and table[x]['cross_dup'].startswith(j + '-') for x in by_g[i])
                          or any(table[x].get('cross_dup', '') and table[x]['cross_dup'].startswith(i + '-') for x in by_g[j])):
                u = pack[i] | pack[j]
                if sum(stat[x]['chars'] for x in u) <= MAX_CHARS and sum(stat[x]['eq'] for x in u) <= MAX_MSGS and len(u) <= MAX_GROUPS:
                    for x in u:
                        pack[x] = u
    units = []
    for p in pack.values():
        if p not in units:
            units.append(p)
    units.sort(key=lambda u: -sum(stat[x]['chars'] for x in u))
    bins = []
    for u in units:
        for b in bins:
            if (sum(stat[x]['chars'] for x in b | u) <= MAX_CHARS and sum(stat[x]['eq'] for x in b | u) <= MAX_MSGS
                    and len(b | u) <= MAX_GROUPS):
                b |= u
                break
        else:
            bins.append(set(u))
    for b in bins:
        segs.append([(g, by_g[g]) for g in sorted(b)])

    OUT.mkdir(exist_ok=True)
    seg_of = {}
    for n, sg in enumerate(segs, 1):
        for g, ids in sg:
            for i in ids:
                seg_of[i] = f'S{n:02d}'
    meta = []
    for n, sg in enumerate(segs, 1):
        sid = f'S{n:02d}'
        here = {i for _, ids in sg for i in ids}
        lines, used, carry = [], set(), []
        for g, ids in sg:
            lines.append(f'  <group id="{g}" name="{escape(names[g])}" msgs="{len(ids)}" speakers="{len({table[i]["pid"] for i in ids})}" threads="{len({table[i]["chain"] for i in ids if table[i]["chain"]})}">')
            for i in ids:
                m = table[i]
                h = list(m['head'])
                cd = m.get('cross_dup')
                body = m['full']
                if cd and cd in here:
                    h.insert(len(h) - (1 if m.get('attached_to') else 0), f'cross_dup={cd}')
                    body = m['fold']
                elif cd:
                    h.insert(len(h) - (1 if m.get('attached_to') else 0), f'cross_dup_hint={cd}')
                rt = m.get('reply_to')
                if rt and rt not in ('EXT',) and rt not in here and rt in table and rt not in carry:
                    carry.append(rt)
                lines.append('[' + ' | '.join(h) + '] ' + body)
                used.add(m['pid'])
                used.update(re.findall(r'\[(P\d{3})\]', body))
            lines.append('  </group>')
        for c in carry:
            used.add(table[c]['pid'])
        out = [f'<segment_meta segment_id="{sid}" readonly="true">',
               f'  <groups>{"、".join(f"{g}({names[g]})" for g, _ in sg)}</groups>',
               f'  <stats msgs="{len(here)}" chars="{sum(L(i) for i in here)}" speakers="{len({table[i]["pid"] for i in here})}"/>',
               '</segment_meta>', '']
        if carry:
            out.append('<carryover_refs>')
            for c in carry:
                m = table[c]
                out.append(f'  <ref mid="{c}" t="{m["t"][:11]}" speaker="{m["pid"]}" context_only="true">{m["full"][:150]}</ref>')
            out += ['</carryover_refs>', '']
        out += ['<groups>', *lines, '</groups>', '', '<roster role="reference_appendix" scope="segment">']
        for p, r in roster.items():
            if p in used:
                out.append(' | '.join([p, f"display={r['display']}", f"raw={r['raw']}"] + ([f"aliases={'、'.join(r['aliases'])}"] if r['aliases'] else [])
                                      + [f"status={r['status']}"] + ([f"role_hint={r['role_hint']}"] if r['role_hint'] else [])))
        out += ['</roster>', '', '<task_trigger>按上面的规则整理本段消息，只输出最后那个 JSON 代码块。</task_trigger>']
        (OUT / f'{sid}.xml').write_text('\n'.join(out) + '\n', encoding='utf-8')
        meta.append({'segment_id': sid, 'groups': [g for g, _ in sg], 'msgs': len(here), 'chars': sum(L(i) for i in here), 'carry': len(carry)})
        print(sid, [f'{g}({len(ids)})' for g, ids in sg], len(here), '条', sum(L(i) for i in here), '字符', '前情', len(carry))
    (OUT / '切段.json').write_text(json.dumps({'segments': meta, 'seg_of': seg_of}, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
