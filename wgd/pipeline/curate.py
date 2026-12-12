"""选编：把整理、合并、核对过的全部话题排进五块（头条、日程、主题、速记、外部消息），讲同一个问题的并成一条，只拿掉没有信息的。模型出计划，代码保证每条话题都有去处。

用法：python -m wgd.pipeline.curate <期号>
读：<期>/work/materials.xml、<数据目录>/feedback.jsonl（页面上标的多报、少报）　写：<期>/work/plan.json；提示词和回答放 work/curate/
- 不设条数上限。模型只能用五种理由拿掉话题（没有具体信息、与读者无关、闲聊、推广、已过期），写了别的理由的由代码捞回速记。
- 守恒：每条话题恰好出现一次。模型漏掉的先让它重做一次，还漏就由代码放进速记，不会悄悄丢。
- 记着输入的哈希，输入没变就跳过。
"""
import hashlib
import html
import json
import re
import sys

from wgd.common import DATA, Issue, ask, extract_json, load_prompt, read_json, write_json

BLOCKS = ('leads', 'calendar', 'threads', 'notes', 'news')
PREFIX = {'leads': 'L', 'calendar': 'C', 'threads': 'T', 'notes': 'N', 'news': 'W'}
REASONS = ('没有具体信息', '与读者无关', '闲聊', '推广', '已过期')
MAX_SOURCES = 6   # 一条合并后的内容最多几条来源，和提示词一致


def parse_topics(P):
    """materials.xml → {话题编号: {xml 原文, 属性, 统计, 标题, 摘要, 事实, 缺口, 核对}}，顺序同文件。"""
    x = (P.work / 'materials.xml').read_text(encoding='utf-8')
    out = {}
    for blk in re.findall(r'<topic id=.*?</topic>', x, re.S):
        attr = dict(re.findall(r'(\w+)="([^"]*)"', blk[:blk.find('>')]))
        st = re.search(r'<stats[^>]*>(.*?)</stats>', blk, re.S)
        g = lambda tag: [re.sub(r'\s+', ' ', v).strip() for v in re.findall(rf'<{tag}(?:\s[^>]*)?>(.*?)</{tag}>', blk, re.S)]   # <gap> 不能匹配到外层的 <gaps>
        out[attr['id']] = {'xml': blk, 'attr': attr, 'stats': dict(re.findall(r'(\w+)="([^"]*)"', st.group(0)[:st.group(0).find('>')])) if st else {},
                           'h': (g('headline') or [''])[0], 's': (g('topic_summary') or [''])[0],
                           'f': [re.sub(r'\s+', ' ', v).strip() for v in re.findall(r'<fact label="[^"]*"[^>]*>(.*?)</fact>', blk, re.S)], 'g': g('gap'), 'k': g('check')}
    return out


def load_feedback(n=40):
    """页面上标过的多报、少报：同一条只认最后一次，取消的不算；最近 n 条。"""
    f = DATA / 'feedback.jsonl'
    if not f.exists():
        return []
    last = {}
    for l in f.read_text(encoding='utf-8').split('\n'):
        try:
            r = json.loads(l)
            last[(r['issue'], r['id'])] = r
        except (ValueError, KeyError, TypeError):
            continue
    return [r for r in last.values() if r.get('rating') in ('more', 'less') and r.get('title')][-n:]


def build_input(P, topics):
    s, e = P.window()
    L = [f'<issue_meta now="{e:%Y-%m-%d %H:%M} 周{"一二三四五六日"[e.weekday()]}" window="{s:%Y-%m-%d %H:%M} ~ {e:%Y-%m-%d %H:%M}" count="{len(topics)}"/>']
    fb = load_feedback()
    if fb:
        L.append('<reader_feedback>')
        L += [f'<{r["rating"]}>{r["title"]}</{r["rating"]}>' for r in fb]
        L.append('</reader_feedback>')
    L.append('<candidates>')
    for tid, t in topics.items():
        a, st = t['attr'], t['stats']
        L.append(f'<c id="{tid}" sec="{a.get("section", "")}" type="{a.get("msg_type", "")}" urgent="{a.get("urgent", "")}" depth="{a.get("depth", "")}" groups="{st.get("groups")}" speakers="{st.get("speakers")}" msgs="{st.get("msgs")}">')
        L.append(f'<h>{t["h"]}</h><s>{t["s"]}</s>')
        L += [f'<f>{x}</f>' for x in t['f'][:5]] + [f'<g>{x}</g>' for x in t['g'][:2]] + [f'<k>{x}</k>' for x in t['k'][:2]]
        L.append('</c>')
    L.append('</candidates>')
    return '\n'.join(L)


def normalize(plan, topics):
    """模型的计划 → 守恒的计划。返回 (计划, 问题)。问题里的「漏」不为空时值得让模型重做一次。"""
    out, seen, problems = {k: [] for k in BLOCKS}, set(), {'unknown': [], 'duplicate': [], 'missing': [], 'bad_reason': []}
    plan = plan if isinstance(plan, dict) else {}
    as_list = lambda v: v if isinstance(v, list) else []   # 模型把某一块写成了别的类型：当它没写，里面的话题会算进「漏」，不会丢
    for k in BLOCKS:
        for it in as_list(plan.get(k)):
            if not isinstance(it, dict):
                continue
            src = []
            for s in as_list(it.get('sources')):
                if not isinstance(s, str):
                    continue
                if s not in topics:
                    problems['unknown'].append(s)
                elif s in seen:
                    problems['duplicate'].append(s)
                else:
                    seen.add(s)
                    src.append(s)
            if src:
                out[k].append({'angle': str(it.get('angle') or '').strip(), 'sources': src[:MAX_SOURCES], 'why': str(it.get('why') or '')})
                for extra in src[MAX_SOURCES:]:   # 一条塞了太多来源：多出来的各自进速记，不丢
                    out['notes'].append({'angle': '', 'sources': [extra], 'why': ''})
    dropped = []
    for d in as_list(plan.get('dropped')):
        s = d.get('id') if isinstance(d, dict) else None
        if not isinstance(s, str):
            continue
        if s not in topics:
            problems['unknown'].append(s)
        elif s in seen:
            problems['duplicate'].append(s)
        elif d.get('reason') not in REASONS:   # 「不够重要」「条数太多」不是拿掉的理由：捞回速记
            problems['bad_reason'].append(s)
            seen.add(s)
            out['notes'].append({'angle': '', 'sources': [s], 'why': ''})
        else:
            seen.add(s)
            dropped.append({'id': s, 'reason': d['reason']})
    problems['missing'] = [s for s in topics if s not in seen]
    return out | {'dropped': dropped}, problems


def main():
    P = Issue(sys.argv[1])
    topics = parse_topics(P)
    LOG = P.work / 'curate'
    LOG.mkdir(exist_ok=True)
    out = P.work / 'plan.json'
    if not topics:
        write_json(out, {k: [] for k in BLOCKS} | {'dropped': [], '_input_hash': ''})
        print('这一期没有话题')
        return
    prompt = load_prompt('curate') + '\n\n# 本次输入\n\n' + build_input(P, topics)
    h = hashlib.md5(prompt.encode()).hexdigest()
    if read_json(out, {}).get('_input_hash') == h:
        print('输入没变，跳过')
        return
    plan, problems = None, None
    for attempt in (1, 2):
        try:
            p2, q2 = normalize(extract_json(ask(f'curate{attempt}', prompt, LOG)), topics)
        except Exception as e:   # 调用失败、超时、回答读不出来：这一次不算，已经拿到的计划留着
            print(f'第 {attempt} 次没拿到计划：{str(e)[-300:]}', flush=True)
            continue
        if plan is None or len(q2['missing']) < len(problems['missing']):   # 两次都有漏的，用漏得少的那次
            plan, problems = p2, q2
        if not problems['missing']:
            break
        print(f'第 {attempt} 次漏了 {len(q2["missing"])} 条：{q2["missing"]}', flush=True)
    if plan is None:
        sys.exit('选编两次都没拿到能用的计划')
    for s in problems['missing']:   # 重做以后还漏的：放进速记，不丢
        plan['notes'].append({'angle': '', 'sources': [s], 'why': ''})
    for k in BLOCKS:
        for i, it in enumerate(plan[k], 1):
            it['id'] = f'{PREFIX[k]}{i}'
            if k in ('leads', 'threads') and not it['angle']:
                it['angle'] = html.unescape(topics[it['sources'][0]]['h'])   # 材料是从 XML 里取的，带转义
    write_json(out, plan | {'problems': problems, '_input_hash': h})
    print({k: len(plan[k]) for k in BLOCKS}, '没收', len(plan['dropped']), '；问题', {k: v for k, v in problems.items() if v})


if __name__ == '__main__':
    main()
