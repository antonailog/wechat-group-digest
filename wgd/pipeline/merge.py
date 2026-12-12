"""合并（Reduce）：把各段的候选话题合成整期的话题清单。
1. 代码：各段候选编号成 Sxx_tyy，算硬关联线索（共享消息、共享链接、跨段的同一条回复链），生成精简的 <reduce_input>；
2. 模型：合并提示词 + <reduce_input> 交给模型，回 keep / merge / drop 计划（同一件事合成一条、校准栏目和必看、淘汰噪声）；
3. 代码：按计划拼回完整的话题包，写 topics.json。

用法：python -m wgd.pipeline.merge <期号>      merge-plan.json 记着输入的哈希：输入没变就直接用它拼，变了（上游重做过）才重问模型
计划先校验结构再缓存，不合格重问一次；计划里漏掉的候选按「单独保留」补回，记在 topics.json 的 reduce_problems 里。
"""
import hashlib
import sys
from collections import defaultdict
from itertools import combinations

from wgd.common import Issue, ask, extract_json, load_prompt, read_json, write_json
from wgd.pipeline.preprocess import clean_url

PROMPT = load_prompt('merge')


def load(P):
    SEG = P.work / 'segments'
    table = read_json(P.work / 'messages.json')
    segs = read_json(SEG / 'segments.json')['segments']
    cands = {}
    for s in segs:
        d = read_json(SEG / f"{s['segment_id']}-result.json")
        for t in d.get('topics', []):
            t = dict(t, msg_ids=[i for i in t.get('msg_ids', []) if i in table])
            cands[f"{s['segment_id']}_{t['topic_id']}"] = t
    return table, segs, cands


def reduce_input(table, segs, cands):
    names = {m['g']: m['group'] for m in table.values()}
    cov = defaultdict(int)
    for c in cands.values():
        for g in {i.split('-')[0] for i in c['msg_ids']}:
            cov[g] += 1
    links = []
    for (a, A), (b, B) in combinations(cands.items(), 2):
        ma, mb = set(A['msg_ids']), set(B['msg_ids'])
        hint = (set(A.get('cross_dup_hints', [])) & (mb | set(B.get('cross_dup_hints', [])))) | (set(B.get('cross_dup_hints', [])) & ma)
        hint |= {table[i]['cross_dup'] for i in ma if table[i].get('cross_dup') in mb} | {table[i]['cross_dup'] for i in mb if table[i].get('cross_dup') in ma}
        if hint:
            links.append(('cross_dup_hint', a, b, f"共享消息 {'、'.join(sorted(hint)[:3])}"))
        ua, ub = {clean_url(x['url']) for x in A.get('links', []) if x.get('url')}, {clean_url(x['url']) for x in B.get('links', []) if x.get('url')}
        if ua & ub:
            links.append(('shared_url', a, b, f"共享链接 {sorted(ua & ub)[0]}"))
        ca = {(i.split('-')[0], table[i]['chain']) for i in ma if table[i]['chain']}
        cb = {(i.split('-')[0], table[i]['chain']) for i in mb if table[i]['chain']}
        if a.split('_')[0] != b.split('_')[0] and ca & cb:
            g, t = sorted(ca & cb)[0]
            links.append(('same_thread', a, b, f"{g} 的回复链 {t} 跨段延续"))
    out = ['<reduce_input>', f'  <issue_stats total_segments="{len(segs)}" total_groups="{len(names)}" total_candidates="{len(cands)}">',
           '    <group_coverage>', '      ' + ' | '.join(f'{g}({names[g]}): {cov[g]} candidates' for g in sorted(names)), '    </group_coverage>',
           '  </issue_stats>', '', '  <hard_merge_links>']
    out += [f'    <link type="{t}" candidates="{a},{b}" note="{n}"/>' for t, a, b, n in links]
    out += ['  </hard_merge_links>', '', '  <candidates>']
    for cid, c in cands.items():
        ms = [table[i] for i in c['msg_ids']]
        ts = sorted(m['t'] for m in ms)
        groups = sorted({m['g'] for m in ms})
        out.append(f'    <cand id="{cid}" groups="{",".join(groups)}" time="{ts[0][:11]}~{ts[-1][:11] if ts else ""}" msgs="{len(ms)}" '
                   f'speakers="{len({m["pid"] for m in ms})}" section="{c.get("section", "")}" msg_type="{c.get("msg_type", "")}"'
                   + (f' custom_type="{c["custom_type"]}"' if c.get('custom_type') else '') + f' urgent="{str(bool(c.get("urgent"))).lower()}" depth="{c.get("depth", "full")}" '
                   f'images="{len(c.get("selected_images", []))}" links="{len(c.get("links", []))}">' if ts else f'    <cand id="{cid}" msgs="0">')
        out.append(f"      <headline>{c.get('headline', '')}</headline>")
        out.append(f"      <merge_keys>{', '.join(c.get('merge_keys', []))}</merge_keys>")
        out.append(f"      <summary>{c.get('topic_summary', '')}</summary>")
        out.append(f"      <key_facts>{'；'.join(f.get('value', '') for f in c.get('key_facts', []))}</key_facts>")
        out.append(f"      <speakers>{', '.join(p.get('speaker_id', '?') + '(' + p.get('stance', '') + ')' for p in c.get('perspectives', []))}</speakers>")
        out.append('    </cand>')
    out += ['  </candidates>', '</reduce_input>']
    return '\n'.join(out) + '\n', links


def plan_ok(plan):
    """计划的结构对不对：final_topics 是列表，每条有 action 和 source_cand_ids 列表。"""
    ft = plan.get('final_topics') if isinstance(plan, dict) else None
    dr = plan.get('dropped_candidates', []) if isinstance(plan, dict) else None
    return (isinstance(ft, list) and isinstance(dr, list) and all(isinstance(d, dict) and d.get('cand_id') for d in dr)
            and all(isinstance(t, dict) and t.get('action') in ('keep', 'merge') and isinstance(t.get('source_cand_ids'), list) and t['source_cand_ids'] for t in ft))


def run_model(P, text):
    for k in range(2):
        try:
            plan = extract_json(ask('merge', PROMPT + '\n\n' + text, P.work / 'merge'))
            if plan_ok(plan):
                return plan
            print(f'第 {k + 1} 次计划结构不对，重问', flush=True)
        except Exception as e:
            print(f'第 {k + 1} 次不行：{str(e)[-200:]}', flush=True)
    sys.exit('合并两次都没拿到结构正确的计划')


def assemble(table, cands, plan):
    seen = [c for t in plan['final_topics'] for c in t['source_cand_ids']] + [d['cand_id'] for d in plan.get('dropped_candidates', [])]
    problems = {'漏掉': sorted(set(cands) - set(seen)), '重复': sorted({c for c in seen if seen.count(c) > 1}), '编造': sorted(set(seen) - set(cands))}
    order = lambda i: (i.split('-')[0], table[i]['ts'])
    finals = []
    for f in plan['final_topics']:   # keep 只该有一个来源；给了好几个就拆开各自保留，别丢
        finals += [dict(f, source_cand_ids=[c]) for c in f['source_cand_ids']] if f['action'] == 'keep' else [f]
    finals += [{'action': 'keep', 'source_cand_ids': [c], **{k: cands[c][k] for k in ('section', 'msg_type', 'custom_type', 'urgent', 'depth') if k in cands[c]}}
                                           for c in problems['漏掉']]   # 计划漏掉的候选单独保留，宁多勿漏
    topics = []
    for n, f in enumerate(finals, 1):
        src = [cands[c] for c in f['source_cand_ids'] if c in cands]
        if not src:
            continue
        if f['action'] == 'keep':   # 单源也可能用 merge 来重写干净的标题和摘要（比如纠纷里只留事实）
            t = dict(src[0])
        else:
            t = {k: f.get(k, '') for k in ('headline', 'goal', 'topic_summary')}
            t['msg_ids'] = sorted({i for s in src for i in s['msg_ids']}, key=order)
            old = [k for s in src for k in s.get('key_facts', []) if isinstance(k, dict)]
            t['key_facts'] = [dict(k, msg_ids=sorted({i for o in old if o.get('label') == k.get('label') for i in o.get('msg_ids', []) if i in table}, key=order))
                              for k in f.get('key_facts', []) if isinstance(k, dict)]
            per = {}
            for s in src:
                for p in s.get('perspectives', []):
                    if not p.get('speaker_id'):
                        continue
                    q = per.setdefault(p['speaker_id'], {'speaker_id': p['speaker_id'], 'stance': p.get('stance', ''), 'points': []})
                    q['points'] += [x for x in p.get('points', []) if x.get('text') and x['text'] not in {y['text'] for y in q['points']}]
            per = sorted(per.values(), key=lambda p: -sum(len(x.get('msg_ids', [])) for x in p['points']))
            t['perspectives'] = per[:8]
            allq = list({q['msg_id']: q for s in src for q in s.get('quotes', []) if q.get('msg_id')}.values())
            qs, gs = [], set()
            for q in allq:   # 先每个群挑一句，再按原顺序补满 5 句
                if q['msg_id'].split('-')[0] not in gs and len(qs) < 5:
                    qs.append(q)
                    gs.add(q['msg_id'].split('-')[0])
            qs += [q for q in allq if q not in qs][:5 - len(qs)]
            t['quotes'] = qs
            t['links'] = list({clean_url(x['url']): x for s in src for x in s.get('links', []) if x.get('url')}.values())
            imgs, keys = [], set()
            for x in (x for s in src for x in s.get('selected_images', []) if x.get('file') and x.get('msg_id')):
                k = table.get(x['msg_id'], {}).get('cross_dup') or x['msg_id']
                if x['file'] not in keys and k not in keys and len(imgs) < 2:
                    imgs.append(x)
                    keys |= {x['file'], k, x['msg_id']}
            t['selected_images'] = imgs
            ru = {}
            for x in (x for s in src for x in s.get('role_updates', []) if x.get('speaker_id')):
                r = ru.setdefault(x['speaker_id'], dict(x, evidence_msg_ids=[]))
                r['evidence_msg_ids'] = sorted(set(r['evidence_msg_ids']) | set(x.get('evidence_msg_ids', [])))
            t['role_updates'] = list(ru.values())
            t['gaps'] = list(dict.fromkeys([g for s in src for g in s.get('gaps', [])] + f.get('extra_gaps', [])))
            t['verify_hints'] = list(dict.fromkeys([g for s in src for g in s.get('verify_hints', [])] + f.get('extra_verify_hints', [])))[:3]
            t['merge_note'] = f.get('perspectives_merge_notes', '')
        t.update(topic_id=f't{n:02d}', source_cand_ids=f['source_cand_ids'],
                 **{k: f[k] for k in ('section', 'msg_type', 'custom_type', 'urgent', 'depth') if k in f})
        topics.append(t)
    return {'topics': topics, 'dropped_candidates': plan.get('dropped_candidates', []), 'reduce_problems': problems}


def main():
    P = Issue(sys.argv[1])
    table, segs, cands = load(P)
    text, links = reduce_input(table, segs, cands)
    (P.work / 'merge-input.xml').write_text(text, encoding='utf-8')
    print('候选', len(cands), '硬关联', len(links), '字符', len(text))
    pf = P.work / 'merge-plan.json'
    h = hashlib.md5(text.encode()).hexdigest()
    if not pf.exists() or not plan_ok(read_json(pf)) or read_json(pf).get('_input_hash') != h:
        write_json(pf, {**run_model(P, text), '_input_hash': h})
    res = assemble(table, cands, read_json(pf))
    write_json(P.work / 'topics.json', res)
    for t in res['topics']:
        gs = sorted({i.split('-')[0] for i in t.get('msg_ids', [])})
        print(t['topic_id'], '必看' if t.get('urgent') else '　　', t.get('section'), t.get('msg_type'), t.get('headline'), '|', ','.join(gs), '|', '+'.join(t['source_cand_ids']))
    print('守恒检查', res['reduce_problems'])


if __name__ == '__main__':
    main()
