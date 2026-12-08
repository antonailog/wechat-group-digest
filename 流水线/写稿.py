"""写稿：把整理好的话题写成页面上的条目（标题、一句话、要点、群里说、两种看法、核对结论），分批写、代码校验、超规退回重写，最后单独写编者导读。

用法：python3 -I 流水线/写稿.py <期号> [每批条数，默认 20]
读：<期>/中间/写稿输入.xml、花名册.json、消息表.json、写稿图/；提示词 提示词/写稿.txt
写：<期>/中间/写稿结果.json（三栏页读它）；每次调用的提示词和回答放 中间/写稿/
- 为什么分批：一次写五十多条时，模型写到一半就停了，不报错。
- 为什么校验：条数一多，字数会大面积超标；代码按提示词第三节的硬规则查，不合格的带着问题退回重写，最多两轮。
"""
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import gemini, 取json, 写, 期, 提示词, 读, 选群  # noqa: E402

PROMPT = (提示词 / '写稿.txt').read_text(encoding='utf-8')
P = 期(sys.argv[1])
HERE = P.中间
LOG = HERE / '写稿'
BATCH = int(sys.argv[2]) if len(sys.argv) > 2 else 20

src = (HERE / '写稿输入.xml').read_text(encoding='utf-8')
BLOCKS = re.findall(r'(    <topic id="(t\d+)".*?\n    </topic>\n)', src, re.S)
TOPIC = {i: b for b, i in BLOCKS}
if BLOCKS:   # 时间窗里没消息时一个话题都没有，main 直接写空结果
    HEAD, TAIL = src[:src.index(BLOCKS[0][0])], src[src.index(BLOCKS[-1][0]) + len(BLOCKS[-1][0]):]
roster = 读(HERE / '花名册.json')
# 群名里可能带着人名（比如以群主昵称命名的群），查「正文里有没有昵称」前先把群名去掉
GROUPS = sorted({m['group'] for m in 读(HERE / '消息表.json').values()} | {n for _, n, _ in 选群()}, key=len, reverse=True)
# 正文里不许出现昵称；太短的英文昵称（比如有人就叫 AI）不查，免得每条都误报
NAMES = sorted({d for v in roster.values() if (d := v.get('display')) and len(d) >= 2 and not (d.isascii() and len(d) < 4) and d not in ('-', '一位无昵称群友')}, key=len, reverse=True)
图 = sorted((HERE / '写稿图').glob('*')) if (HERE / '写稿图').exists() else []


def call(name, text):
    """交给 Gemini，原图放进它的工作目录。返回回答全文。"""
    return gemini(name, text, LOG, 附件=图)


last_json = 取json


def batch_input(ids):
    x = HEAD + ''.join(TOPIC[i] for i in ids) + TAIL
    return re.sub(r'<topic_count>\d+</topic_count>', f'<topic_count>{len(ids)}</topic_count>', x, count=1)


compose = lambda inp, extra='': PROMPT + '\n\n' + (extra + '\n\n' if extra else '') + '# 写稿输入\n\n' + inp + '\n'
L = lambda s: len(re.sub(r'\*\*', '', s or ''))
DATE_HEAD = re.compile(r'^\s*(\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}[-/.]\d{1,2}[日号\s，,]|今天|昨天|昨晚|今早|今晚|前天)')


def check(c):
    """按写稿提示词第三节的硬规则查一条，返回问题列表（空 = 合格）。"""
    p, d = [], c.get('depth', 'full')
    if L(c.get('title')) > 26: p.append(f'title {L(c["title"])} 字，上限 26')
    if L(c.get('brief')) > 40: p.append(f'brief {L(c["brief"])} 字，上限 40')
    if DATE_HEAD.match(c.get('brief') or ''): p.append('brief 以日期或时间开头')
    pts = c.get('points') or []
    if d == 'brief':
        if pts or c.get('sides') or c.get('views'): p.append('短条目（depth=brief）必须 points=[]、sides=null、views=[]')
    else:
        if not 2 <= len(pts) <= 4: p.append(f'points {len(pts)} 条，完整条目要 2~4 条')
        for x in pts:
            if L(x.get('text')) > 65: p.append(f'要点「{x.get("label")}」{L(x["text"])} 字，上限 65')
        for x in c.get('views') or []:
            if len(x.get('tag', '')) != 2: p.append(f'views 类别「{x.get("tag")}」不是 2 个字')
            if L(x.get('text')) > 60: p.append(f'views「{x.get("tag")}」{L(x["text"])} 字，上限 60')
        for x in c.get('sides') or []:
            if L(x.get('text')) > 50: p.append(f'sides「{x.get("label")}」{L(x["text"])} 字，上限 50')
    if c.get('check') and L(c['check'].get('note')) > 60: p.append(f'check.note {L(c["check"]["note"])} 字，上限 60')
    text = json.dumps({k: c.get(k) for k in ('title', 'brief', 'points', 'check')}, ensure_ascii=False) + json.dumps(
        [x.get('text') for x in (c.get('sides') or []) + (c.get('views') or [])], ensure_ascii=False)
    if '[[P' in text: p.append('正文里出现了 [[Pxxx]]')
    for g in GROUPS:
        text = text.replace(g, '')
    hit = [n for n in NAMES if (re.search(r'(?<![A-Za-z0-9])' + re.escape(n) + r'(?![A-Za-z0-9])', text) if n.isascii() else n in text)]   # 英文昵称按整词匹配，免得短名字命中更长的英文单词
    if hit: p.append(f'正文里出现群友昵称：{"、".join(hit[:3])}（只能放进 speakers）')
    return p


def norm_item(c):
    """模型给的一条整理成规定的类型：缺的字段补空，类型不对的丢掉；栏目、篇幅、必看没给就用输入里的。"""
    s = lambda v: v if isinstance(v, str) else ''
    lst = lambda v: [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    c, attr = dict(c), dict(re.findall(r'(\w+)="([^"]*)"', TOPIC[c['topic_id']].split('>', 1)[0]))
    c['title'], c['brief'] = s(c.get('title')), s(c.get('brief'))
    c['section'] = s(c.get('section')) or attr.get('section', '')
    c['depth'] = c.get('depth') if c.get('depth') in ('full', 'brief') else attr.get('depth', 'full')
    c['urgent'] = bool(c['urgent']) if 'urgent' in c else attr.get('urgent') == 'true'
    c['points'], c['views'] = lst(c.get('points')), lst(c.get('views'))
    c['sides'] = lst(c.get('sides')) or None
    c['check'] = c['check'] if isinstance(c.get('check'), dict) else None
    for x in c['points'] + c['views'] + (c['sides'] or []):
        x['text'] = s(x.get('text'))
    return c


def ask(name, text, ids):
    """调一次模型拿这几条；调用或解析失败重试一次，还不行就当这几条没写出来（后面会记进「漏条」）。"""
    for k in range(2):
        try:
            out = last_json(call(name if k == 0 else f'{name}-重试', text))
            its = out.get('items') if isinstance(out, dict) else None
            return {c['topic_id']: norm_item(c) for c in its or [] if isinstance(c, dict) and c.get('topic_id') in ids}
        except Exception as e:
            print(f'{name} 第 {k + 1} 次不行：{str(e)[-200:]}', flush=True)
    return {}


def write_batch(n, ids):
    """写一批；漏掉的条目单独再写一次。"""
    got = ask(f'批{n}', compose(batch_input(ids)), ids)
    miss = [i for i in ids if i not in got]
    if miss:
        print(f'批{n} 漏了 {miss}，补写', flush=True)
        got.update(ask(f'批{n}-补写', compose(batch_input(miss)), miss))
    return got


def fix(round_no, items, probs):
    """把超规的条目连同问题一起退回，只重写这几条。"""
    ids = sorted(probs, key=lambda i: int(i[1:]))
    note = '# 上一稿没过代码校验，请只重写下面这几条，其余规则照旧\n\n' + '\n'.join(
        f'- {i}：' + '；'.join(probs[i]) + '\n  上一稿：' + json.dumps(items[i], ensure_ascii=False) for i in ids)
    return ask(f'退回{round_no}', compose(batch_input(ids), note), ids)


def editor_note(items):
    """所有条目写完后，单独写编者导读：用写稿提示词自己的导读规则（第 2 节），给它全期条目清单。"""
    sec = PROMPT[PROMPT.index('## 2. 编者导读'):PROMPT.index('## 3.', PROMPT.index('## 2. 编者导读'))]
    lst = '\n'.join(f'{c["topic_id"]} | {"必看 | " if c.get("urgent") else ""}{c["section"]} | {c["title"]} | {c["brief"]}' for c in items)
    ask = (f'你是群聊简报的主编。下面是本期全部 {len(items)} 条（编号 | 必看 | 栏目 | 标题 | 一句话）。按下面的规则写全期编者导读，'
           f'只输出一个 ```json 代码块：{{"editor_note": {{"text": "…", "refs": ["tXX", …]}}}}\n\n{sec}\n\n# 本期条目\n\n{lst}\n')
    for k in range(2):
        en = last_json(call(f'导读{k + 1}', ask)).get('editor_note') or {}
        n = L(re.sub(r'\[\[t\d+\]\]', '', en.get('text', '')))
        refs = re.findall(r'\[\[(t\d+)\]\]', en.get('text', ''))
        if 120 <= n <= 150 and min(3, len(items)) <= len(refs) <= 5 and all(r in {c['topic_id'] for c in items} for r in refs):   # 条目少于 3 条时不强求 3 个编号
            return en, []
        ask += f'\n\n上一稿 {n} 字、{len(refs)} 个编号，不合规，请重写。'
    return en, [f'编者导读 {n} 字、{len(refs)} 个编号，两次都没过']


def main():
    h = hashlib.md5(src.encode()).hexdigest()
    old = 读(HERE / '写稿结果.json', {})
    if old.get('_输入哈希') == h and not old.get('missing'):
        print('输入没变、上次全写好了，跳过')
        return
    if not BLOCKS:
        out = {'issue': re.search(r'<issue_title>(.*?)</issue_title>', src).group(1), 'editor_note': None, 'items': [], 'missing': [],
               'problems_left': {}, 'editor_note_problems': [], 'check_log': [], '_输入哈希': h}
        写(HERE / '写稿结果.json', out)
        print('这一期没有话题，写了空结果')
        return
    ids = [i for _, i in BLOCKS]
    groups = [ids[k:k + BATCH] for k in range(0, len(ids), BATCH)]
    print('条目', len(ids), '分', len(groups), '批', [len(g) for g in groups], flush=True)
    items = {}
    with ThreadPoolExecutor(len(groups)) as ex:
        for got in ex.map(lambda a: write_batch(*a), enumerate(groups, 1)):
            items.update(got)
    log = []
    for r in (1, 2):
        probs = {i: p for i, c in items.items() if (p := check(c))}
        log.append({'轮': r, '不合格': len(probs), '明细': probs})
        print(f'校验第 {r} 轮：{len(probs)} 条不合格', flush=True)
        if not probs:
            break
        items.update(fix(r, items, probs))
    left = {i: p for i, c in items.items() if (p := check(c))}
    order = sorted(items.values(), key=lambda c: int(c['topic_id'][1:]))
    en, en_prob = editor_note(order)
    issue = re.search(r'<issue_title>(.*?)</issue_title>', src).group(1)
    out = {'issue': issue, 'editor_note': en, 'items': order, 'missing': [i for i in ids if i not in items],
           'problems_left': left, 'editor_note_problems': en_prob, 'check_log': log, '_输入哈希': h}
    写(HERE / '写稿结果.json', out)
    print('写好', len(order), '条；漏', out['missing'], '；退回两轮后仍不合格', len(left), '条', en_prob)


if __name__ == '__main__':
    main()
