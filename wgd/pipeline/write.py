"""成稿：照选编的计划，把每一条写成页面上的内容（头条和主题写标题、导语、要点、群里的看法；日程写成日期、活动、怎么参加；速记和外部消息一句话）。模型分批写，代码校验，不合格的条目退回重写一次。

用法：python -m wgd.pipeline.write <期号>
读：<期>/work/plan.json、materials.xml、roster.json、messages.json、material-images/　写：<期>/work/draft.json；每批的提示词和回答放 work/write/
- 材料一次塞太多会被截断：按材料字数分批（一批约 5.5 万字），几批同时写；这一批用到的原图一起交给模型看。
- 校验：计划里的每一条都要写出来、必填的字段要有；正文里不能有群友编号（P013）、群编号（G02）；字数不能超太多。
  不合格的条目合成几批退回重写一次，重写的比原来好才换；还缺字段或没写出来的，用整理时的标题和摘要顶上（标 fallback）。
- 模型的回答类型不对（要点不是列表、条目不是对象）时按「没写出来」算，不让整步崩掉。
- 记着输入的哈希，输入没变就跳过；有条目是顶上的就不记哈希，重跑时会再写一遍。顶上的超过三成算这一步失败。
"""
import hashlib
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from wgd.common import Issue, ask, extract_json, find_codes, load_prompt, read_json, scrub_codes, write_json
from wgd.pipeline.curate import BLOCKS, parse_topics

BATCH_CHARS = 55000
PARALLEL = 4
KINDS = ('要处理', '能照做', '值得知道', '在讨论')
REQUIRED = {'leads': ('title', 'lede', 'points'), 'threads': ('title', 'lede', 'points'), 'calendar': ('when', 'what', 'how'), 'notes': ('title', 'text'), 'news': ('title', 'text')}
LIMITS = {'title': 36, 'lede': 84, 'caveat': 84, 'v': 110, 'text': 75, 'what': 30, 'how': 30, 'when': 30}   # 比提示词里的字数宽两成左右，超了才退回


def material(t):
    return re.sub(r'^<topic[^>]*>', '', t['xml']).replace('</topic>', '')


def make_batches(plan, topics):
    batches, cur, size = [], [], 0
    for k in BLOCKS:
        for it in plan[k]:
            n = sum(len(material(topics[s])) for s in it['sources'])
            if cur and size + n > BATCH_CHARS:
                batches.append(cur)
                cur, size = [], 0
            cur.append((k, it))
            size += n
    if cur:
        batches.append(cur)
    return batches


def coerce(k, x):
    """模型写的一条 → 字段类型都对的一条：字符串就是字符串，要点、看法是 [{k, v}]。类型不对的字段当它没写。"""
    s = lambda v: v.strip() if isinstance(v, str) else ''
    if k in ('leads', 'threads'):
        pv = lambda v: [{'k': s(p.get('k')), 'v': s(p.get('v'))} for p in (v if isinstance(v, list) else []) if isinstance(p, dict) and s(p.get('v'))]
        return {'title': s(x.get('title')), 'lede': s(x.get('lede')), 'kind': x.get('kind') if x.get('kind') in KINDS else '值得知道',
                'points': pv(x.get('points')), 'views': pv(x.get('views')), 'caveat': s(x.get('caveat')) or None}
    return {f: s(x.get(f)) for f in REQUIRED[k]}


def texts_of(k, x):
    """这一条里要校验的文字：[(字段, 内容)]。"""
    if k in ('leads', 'threads'):
        return [('title', x['title']), ('lede', x['lede']), ('caveat', x['caveat'] or '')] + [('v', p['v']) for p in x['points'] + x['views']]
    return [(f, x[f]) for f in REQUIRED[k]]


def find_faults(k, x, codes):
    """一条（规整过的）的毛病，没毛病返回空列表。「缺」打头的是硬伤：缺必填字段的不能上页面。"""
    bad = [f'缺 {f}' for f in REQUIRED[k] if not x[f]]
    for f, t in texts_of(k, x):
        if len(t) > LIMITS[f]:
            bad.append(f'{f} 有 {len(t)} 字，超过 {LIMITS[f]}')
        hit = find_codes(t, codes)
        if hit:
            bad.append(f'{f} 里有编号 {"、".join(hit)}')
    return bad


def fallback(k, it, topics, scrub):
    """模型两次都没写出来（或缺必填字段）的条目：用整理时的标题和摘要顶上，免得页面上缺一条。"""
    ts = [topics[s] for s in it['sources']]
    clean = lambda t: scrub(html.unescape(t))   # 材料是从 XML 里取的，带转义
    if k in ('leads', 'threads'):
        return {'title': clean(ts[0]['h']), 'lede': clean(ts[0]['s']), 'kind': '值得知道', 'caveat': None, 'views': [],
                'points': [{'k': '另一段', 'v': clean(t['s'])} for t in ts[1:]], 'fallback': True}
    if k == 'calendar':
        return {'when': '见原消息', 'what': clean(ts[0]['h']), 'how': '见原消息', 'fallback': True}
    return {'title': clean(ts[0]['h']), 'text': clean(ts[0]['s']), 'fallback': True}


def main():
    P = Issue(sys.argv[1])
    plan = read_json(P.work / 'plan.json')
    topics = parse_topics(P)
    LOG = P.work / 'write'
    LOG.mkdir(exist_ok=True)
    out = P.work / 'draft.json'
    s, e = P.window()
    title = f"{e.month}月{e.day}日 周{'一二三四五六日'[e.weekday()]}"
    codes = set(read_json(P.work / 'roster.json', {})) | {m.get('g') for m in read_json(P.work / 'messages.json', {}).values()}
    scrub = lambda t: scrub_codes(t, codes)
    ASK = load_prompt('write')
    h = hashlib.md5((ASK + json.dumps({k: plan[k] for k in BLOCKS}, ensure_ascii=False, sort_keys=True) + ''.join(t['xml'] for t in topics.values())).encode()).hexdigest()
    if read_json(out, {}).get('_input_hash') == h:
        print('输入没变，跳过')
        return
    all_items = [(k, it) for k in BLOCKS for it in plan[k]]
    if not all_items:
        write_json(out, {'issue': title, 'today': '', **{k: [] for k in BLOCKS}, 'dropped': plan.get('dropped', []), 'problems_left': {}, '_input_hash': h})
        print('这一期没有内容')
        return

    def write_batch(label, batches, extra=''):
        """返回 {(块, id): 规整过的条目}，外加 'today'。整批失败返回空的，这一批的条目算没写出来。"""
        sub = {k: [{kk: vv for kk, vv in it.items() if kk in ('id', 'angle', 'sources')} for k2, it in batches if k2 == k] for k in BLOCKS}
        ids = dict.fromkeys(x for _, it in batches for x in it['sources'])
        mats = '\n'.join(f'<material id="{x}">\n{material(topics[x])}\n</material>' for x in ids)
        images = [f for f in dict.fromkeys(P.work / 'material-images' / n for n in re.findall(r'<image [^>]*file="([^"]+)"', mats)) if f.is_file()]
        prompt = ASK + f'\n\n# 本次输入\n\n<issue_meta now="{e:%Y-%m-%d %H:%M}"/>\n<plan>\n{json.dumps(sub, ensure_ascii=False, indent=1)}\n</plan>\n<materials>\n{mats}\n</materials>' + extra
        try:
            r = extract_json(ask(label, prompt, LOG, attachments=images))
        except Exception as err:
            print(f'{label} 失败：{str(err)[-300:]}', flush=True)
            return {}
        if not isinstance(r, dict):
            return {}
        want = {(k, it['id']) for k, it in batches}
        got = {'today': r['today'].strip()} if isinstance(r.get('today'), str) else {}
        for k in BLOCKS:
            for x in r.get(k) if isinstance(r.get(k), list) else []:
                if isinstance(x, dict) and isinstance(x.get('id'), str) and (k, x['id']) in want:
                    got[(k, x['id'])] = coerce(k, x)
        return got

    batches = make_batches(plan, topics)
    print('分', len(batches), '批', [len(b) for b in batches], flush=True)
    with ThreadPoolExecutor(PARALLEL) as ex:
        rs = list(ex.map(lambda i: write_batch(f'批{i + 1}', batches[i]), range(len(batches))))
    today = next((r['today'] for r in rs if r.get('today')), '')
    got = {key: x for r in rs for key, x in r.items() if key != 'today'}
    all_faults = lambda: {(k, it['id']): (find_faults(k, got[(k, it['id'])], codes) if (k, it['id']) in got else ['没写出来']) for k, it in all_items}
    bad = {key: v for key, v in all_faults().items() if v}
    print(f'第 1 轮：{len(bad)} 条不合格', flush=True)
    if bad:   # 不合格的条目合成几批退回重写一次，告诉它上次差在哪
        again = make_batches({k: [it for it in plan[k] if (k, it['id']) in bad] for k in BLOCKS}, topics)
        extra = '\n\n# 上次写的不合格，这次要改掉\n\n' + '\n'.join(f'- {i}：{"；".join(v)}' for (_, i), v in bad.items())
        hard = lambda v: sum(f.startswith(('缺', '没写出来')) for f in v)
        with ThreadPoolExecutor(PARALLEL) as ex:
            for r in ex.map(lambda i: write_batch(f'退回{i + 1}', again[i], extra), range(len(again))):
                for key, x in r.items():
                    if key == 'today' or key not in bad:
                        continue
                    new = find_faults(key[0], x, codes)   # 重写的比原来好才换：硬伤更少，或者硬伤一样多、毛病不更多
                    if (hard(new), len(new)) <= (hard(bad[key]), len(bad[key])):
                        got[key] = x
        bad = {key: v for key, v in all_faults().items() if v}
        print(f'第 2 轮：{len(bad)} 条不合格', flush=True)

    res, fallbacks = {k: [] for k in BLOCKS}, []
    for k, it in all_items:
        key = (k, it['id'])
        if any(f.startswith(('缺', '没写出来')) for f in bad.get(key, [])):
            x = fallback(k, it, topics, scrub)
            fallbacks.append(it['id'])
        else:
            x = got[key]
            for f in ('title', 'lede', 'text', 'what', 'how', 'when', 'caveat'):   # 退回以后还带编号的，代码抹掉
                if isinstance(x.get(f), str):
                    x[f] = scrub(x[f])
            for p in x.get('points', []) + x.get('views', []):
                p['v'] = scrub(p['v'])
        res[k].append({'id': it['id'], 'sources': it['sources'], **x})
    if not today:
        first = next((x for k in ('leads', 'threads') for x in res[k]), None)
        today = first['title'] if first else ''
    write_json(out, {'issue': title, 'today': scrub(today), **res, 'dropped': plan.get('dropped', []), 'problems_left': {i: v for (_, i), v in bad.items()},
            **({} if fallbacks else {'_input_hash': h})})   # 有顶上的就不记哈希：重跑这一步会再写一遍
    print('写好', {k: len(res[k]) for k in BLOCKS}, '；退回后仍不合格', len(bad), sorted(i for _, i in bad), '；用整理结果顶上的', fallbacks)
    if len(fallbacks) * 10 > len(all_items) * 3:
        sys.exit(f'{len(fallbacks)} / {len(all_items)} 条没写出来（多半是模型调用失败），这一步算失败，稍后重跑')


if __name__ == '__main__':
    main()
