"""重建 `wgd demo` 用的示例数据（wgd/demo/）：三期全虚构的群聊日报，群、人、产品、事件、数字都是编的。

用法：python3 tools/make_demo.py          （要 Python 3.11 以上；有 PIL 时顺带重画配图和头像）
内容在 tools/demo_content/（day1~3.py 是三天的群聊和成稿，art.py 画图）。这里负责：
1. 把内容编成 wgd 的数据目录：每期的 raw/window.json、work/ 四份、private/ 三份、run.json、配图、头像；
2. 校验：字段齐全、字数不超、每条话题恰好用一次、消息都在时间窗里、正文里没有群友昵称和真实产品名；
3. 对每期跑 `python -m wgd.web.build`（静态模式）生成 reader.html 和 talk.js。跑两遍：第二遍时三期都在了，期数导航才列得全。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import demo_content as W
from demo_content import art, day1, day2, day3

DEMO = REPO / 'wgd/demo'
DAYS = (day1, day2, day3)
BJ = timezone(timedelta(hours=8))
BLOCKS = ('leads', 'calendar', 'threads', 'notes', 'news')
PREFIX = {'leads': 'L', 'calendar': 'C', 'threads': 'T', 'notes': 'N', 'news': 'W'}
# 和 wgd/pipeline/write.py 的 LIMITS 一致（成稿超了会被退回）；SOFT 是提示词里要求的字数，超了只提醒
LIMITS = {'title': 36, 'lede': 84, 'caveat': 84, 'v': 110, 'text': 75, 'what': 30, 'how': 30, 'when': 30, 'today': 96}   # today 在 write.py 里不查，这里按提示词的 80 字放宽两成
SOFT = {'title': 30, 'lede': 70, 'caveat': 70, 'v': 90, 'text': 60, 'what': 24, 'how': 24, 'today': 80}
MSG_TYPES = set(re.findall(r"^  '([^']+)': '<", (REPO / 'wgd/web/reader.html').read_text(encoding='utf-8'), re.M)) | {'其他'}
# 示例里不该出现的真实名字（公司、产品、平台）
REAL = re.compile(r'OpenAI|ChatGPT|\bGPT|Claude|Anthropic|Gemini|Google|谷歌|Cursor|Codex|Copilot|DeepSeek|Midjourney|微信|腾讯|阿里|字节|百度|飞书|钉钉|GitHub|Homebrew|Raycast|TraceMemo'
                  r'|Stripe|PayPal|Apple|苹果|iPhone|\bMac\b|macOS|Windows|小红书|抖音|知乎|B 站|Twitter|推特|Reddit|特斯拉|英伟达|Nvidia|美联储|比特币|纳斯达克|Notion|Slack|Discord|Telegram|YouTube|TikTok', re.I)
STEPS = [('导出原始消息', 44), ('下载头像', 13), ('图片抽字', 37), ('预处理', 2), ('切段', 1), ('分段整理', 402), ('合并', 255), ('联网核对', 318),
         ('组装材料', 2), ('选编', 171), ('成稿', 334), ('今日交流', 92), ('三栏页', 1)]

sender_id = lambda name: f'wxid_demo{W.PEOPLE.index(name) + 1:03d}'
avatar_file = lambda name: hashlib.md5(sender_id(name).encode()).hexdigest()[:12] + '.jpg'
rnd = lambda *key: int(hashlib.md5('|'.join(map(str, key)).encode()).hexdigest()[:8], 16)   # 定死的「随机数」：每次重建结果一样
dump = lambda p, obj, indent=1: p.write_text(json.dumps(obj, ensure_ascii=False, indent=indent) + '\n', encoding='utf-8')


def compile_day(day, have_image):
    """内容 → 消息表、话题表、花名册。时间：每段从给的时刻起，后面每条往后排几秒到两分钟；7 点前的算时间窗的第二天。"""
    start, end = (datetime.strptime(x, '%Y-%m-%d %H:%M').replace(tzinfo=BJ) for x in day.WINDOW)

    def at(hm):
        h, mi = map(int, hm.split(':'))
        return (start if h >= 7 else end).replace(hour=h, minute=mi)
    rows, errs = [], []
    for t in day.TOPICS:
        flat = []
        for g, hm, msgs in t['segs']:
            cur, prev = at(hm) + timedelta(seconds=rnd(t['topic_id'], g, hm) % 50), None
            for x in msgs:
                if x['img'] and not have_image(x['img']):
                    continue   # 没法画图、仓库里也没有这张图：这条图片消息不要了
                k = len(flat)
                if x['at']:
                    cur = at(x['at']) + timedelta(seconds=rnd(t['topic_id'], k) % 50)
                elif prev:
                    cur += timedelta(seconds=6 + rnd(t['topic_id'], k) % 30 if prev == x['who'] else 22 + rnd(t['topic_id'], k) % 120)
                prev = x['who']
                if not start <= cur < end:
                    errs.append(f"{t['topic_id']} 第 {k + 1} 条的时间 {cur:%m-%d %H:%M} 不在时间窗里")
                if x['re'] > k:
                    errs.append(f"{t['topic_id']} 第 {k + 1} 条的 re 指到了这条话题外面")
                row = {'tid': t['topic_id'], 'g': g, 'dt': cur, 'who': x['who'], 'text': x['text'], 'image': x['img'], 'link': x['link'], 're': flat[k - x['re']] if 0 < x['re'] <= k else None}
                flat.append(row)
                rows.append(row)
    for g in W.GROUPS:   # 消息编号：每个群按时间排着编
        for i, row in enumerate(sorted((x for x in rows if x['g'] == g), key=lambda x: x['dt'])):
            row['mid'] = f'{g}-{2001 + i}'
    pid = {}
    for row in sorted(rows, key=lambda x: x['dt']):
        pid.setdefault(row['who'], f'P{len(pid) + 1:03d}')
    kind = lambda x: '引用消息' if x['re'] else '图片' if x['image'] else '普通文本' if x['text'] else '链接'
    table = {x['mid']: {'g': x['g'], 'group': W.GROUPS[x['g']], 't': x['dt'].strftime('%m-%d %H:%M:%S'), 'pid': pid[x['who']], 'sender': x['who'], 'sender_id': sender_id(x['who']),
                        'type': kind(x), 'text': x['text'], 'image': x['image'], 'link': x['link'], 'reply_to': x['re']['mid'] if x['re'] else None, 'ts': int(x['dt'].timestamp())}
             for x in sorted(rows, key=lambda x: (x['g'], x['dt']))}
    topics = [{'topic_id': t['topic_id'], 'headline': t['headline'], 'topic_summary': t['topic_summary'], 'section': t['section'], 'msg_type': t['msg_type'],
               'msg_ids': [x['mid'] for x in rows if x['tid'] == t['topic_id']],
               'selected_images': [{'file': x['image'], 'msg_id': x['mid']} for x in rows if x['tid'] == t['topic_id'] and x['image']]} for t in day.TOPICS]
    roster = {p: {'id': p, 'display': name, 'raw': name, 'aliases': [], 'status': 'ok', 'sender_id': sender_id(name)} for name, p in pid.items()}
    return table, topics, roster, errs


def make_draft(day, topics):
    """成稿，外加话题摘要：内容里没写摘要的话题，用成稿里只引它一条的那条的导语顶上，几条合成的用话题自己的标题。"""
    d = day.DRAFT
    draft = {'issue': day.HEADER, 'today': day.TODAY, **{k: d[k] for k in BLOCKS}, 'dropped': [{'id': i, 'reason': why} for i, why in d['dropped']], 'problems_left': {}}
    by = {t['topic_id']: t for t in topics}
    for k in BLOCKS:
        for it in d[k]:
            for s in it['sources']:
                if s in by and not by[s]['topic_summary']:
                    one = it.get('lede') or it.get('text') or f"{it.get('when', '')}，{it.get('what', '')}，{it.get('how', '')}。"
                    by[s]['topic_summary'] = one if len(it['sources']) == 1 else by[s]['headline'] + '。'
    return draft


def check(day, table, topics, draft, talk):
    """返回 (问题, 提醒)。问题一条都不能有。"""
    bad, warn = [], []
    tids = [t['topic_id'] for t in topics]
    bad += [f'话题编号重复：{i}' for i, n in Counter(tids).items() if n > 1]
    for t in topics:
        if not t['msg_ids'] or not t['headline'] or not t['topic_summary']:
            bad.append(f"{t['topic_id']} 缺消息、标题或摘要")
        if t['msg_type'] not in MSG_TYPES:
            bad.append(f"{t['topic_id']} 的类型 {t['msg_type']} 不在页面认得的类型里")
        bad += [f"{t['topic_id']} 引的消息 {i} 不存在" for i in t['msg_ids'] if i not in table]
    used = Counter(s for k in BLOCKS for it in draft[k] for s in it['sources']) + Counter(x['id'] for x in draft['dropped'])
    bad += [f'成稿引了不存在的话题 {s}' for s in used if s not in tids]
    bad += [f'话题 {s} 被用了 {used[s]} 次（每条话题要恰好用一次）' for s in tids if used[s] != 1]
    bad += [f"没收理由不对：{x['reason']}" for x in draft['dropped'] if x['reason'] not in W.REASONS]
    names = re.compile('|'.join(sorted((re.escape(p) if not p.isascii() else rf'(?<![A-Za-z]){re.escape(p)}(?![A-Za-z])' for p in W.PEOPLE), key=len, reverse=True)))

    def text_ok(where, f, s):
        if len(s) > LIMITS.get(f, 10 ** 6):
            bad.append(f'{where} 的 {f} 有 {len(s)} 字，超过 {LIMITS[f]}：{s}')
        elif len(s) > SOFT.get(f, 10 ** 6):
            warn.append(f'{where} 的 {f} 有 {len(s)} 字（提示词要求 {SOFT[f]} 以内）')
        if names.search(s):
            bad.append(f'{where} 的 {f} 里有群友昵称 {names.search(s)[0]}：{s}')
        if re.search(r'(?<![A-Za-z0-9])[PG]\d{2,3}(?!\d)', s):
            bad.append(f'{where} 的 {f} 里有编号：{s}')
    for k in BLOCKS:
        for n, it in enumerate(draft[k], 1):
            w = it['id']
            if w != f'{PREFIX[k]}{n}':
                bad.append(f'{k} 第 {n} 条的编号是 {w}')
            if not it['sources']:
                bad.append(f'{w} 没有来源')
            if k in ('leads', 'threads'):
                if set(it) != {'id', 'sources', 'title', 'lede', 'kind', 'points', 'views', 'caveat'} or not it['title'] or not it['lede'] or not it['points']:
                    bad.append(f'{w} 字段不齐')
                if not 1 <= len(it['points']) <= 4 or len(it['views']) > 2:
                    bad.append(f'{w} 的要点或看法条数不对')
                for f in ('title', 'lede'):
                    text_ok(w, f, it[f])
                text_ok(w, 'caveat', it['caveat'] or '')
                for p in it['points'] + it['views']:
                    if not p['k'] or not p['v'] or len(p['k']) > 4 or p['v'].count('**') not in (0, 2, 4):
                        bad.append(f"{w} 的要点「{p['k']}」标签太长、内容为空或加粗没配对")
                    text_ok(w, 'v', p['v'])
            else:
                fs = ('when', 'what', 'how') if k == 'calendar' else ('title', 'text')
                if set(it) != {'id', 'sources', *fs} or not all(it[f] for f in fs):
                    bad.append(f'{w} 字段不齐')
                for f in fs:
                    text_ok(w, f, it[f])
    text_ok('今日两句话', 'today', draft['today'])
    # 今日交流：每条都要能对上消息
    ids = [x['id'] for p in talk['private'] for x in p['messages']] + [x['id'] for g in talk['groups'] for x in g['messages']]
    if ids != [f'm{i}' for i in range(1, len(ids) + 1)]:
        bad.append(f'今日交流的消息编号不是 m1…m{len(ids)} 连着的')
    for k in ('waiting', 'todos', 'people'):
        bad += [f"今日交流 {k} 里「{x['text']}」的 src 对不上" for x in talk[k] if not x.get('src') or set(x['src']) - set(ids)]
    # 整期里有没有真实的名字
    everything = json.dumps([table, topics, draft, talk], ensure_ascii=False)
    bad += [f'出现了真实的名字：{w}' for w in sorted({m[0] for m in REAL.finditer(everything)})]
    # 量：说明里要的范围，不在范围里只提醒
    multi = lambda k: sum(len(it['sources']) > 1 for it in draft[k])
    n = {k: len(draft[k]) for k in BLOCKS} | {'dropped': len(draft['dropped']), 'messages': len(table), 'groups': len({m['g'] for m in table.values()}), 'people': len({m['sender'] for m in table.values()}),
         'caveat': sum(bool(it['caveat']) for k in ('leads', 'threads') for it in draft[k]), 'views': sum(bool(it['views']) for it in draft['threads'])}
    want = {'leads': (2, 3), 'calendar': (3, 4), 'threads': (7, 9), 'notes': (8, 10), 'news': (6, 8), 'dropped': (4, 6), 'messages': (150, 250), 'groups': (8, 10), 'caveat': (1, 2)}
    warn += [f'{k} 有 {n[k]} 个，说明里要 {lo}~{hi}' for k, (lo, hi) in want.items() if not lo <= n[k] <= hi]
    if multi('threads') * 2 < n['threads'] or not multi('leads'):
        warn.append('几条话题合成的主题不到一半，或者没有合成的头条')
    return bad, warn, n | {'multi_threads': multi('threads'), 'multi_leads': multi('leads')}


def write_issue(day, table, topics, roster, draft, talk, can_draw):
    root = DEMO / 'issues' / day.ISSUE
    for sub in ('raw/images', 'raw/avatars', 'work', 'private'):
        (root / sub).mkdir(parents=True, exist_ok=True)
    dump(root / 'raw/window.json', dict(zip(('start', 'end'), day.WINDOW)))
    dump(root / 'work/messages.json', table, indent=0)
    dump(root / 'work/topics.json', {'topics': topics})
    dump(root / 'work/roster.json', roster)
    dump(root / 'work/draft.json', draft)
    dump(root / 'private/talk-raw.json', {'window': '~'.join(x[5:] for x in day.WINDOW), 'excluded': '不读名单里的人；公众号和系统会话', 'private': talk['private'], 'groups': talk['groups']})
    dump(root / 'private/talk.json', {k: talk[k] for k in ('waiting', 'todos', 'people')})
    speakers = {m['sender'] for m in table.values()} & W.WITH_AVATAR
    chatted = {p['name'] for p in talk['private']} & W.WITH_AVATAR   # 私聊对象的头像和群里是同一张
    if can_draw:
        for f in {m['image'] for m in table.values() if m['image']}:
            art.IMAGES[f](root / 'raw/images' / f)
        for name in speakers | chatted:
            art.avatar(name, root / 'raw/avatars' / avatar_file(name))
    dump(root / 'private/talk-avatars.json', {name: avatar_file(name) for name in sorted(chatted) if (root / 'raw/avatars' / avatar_file(name)).exists()})
    # 运行记录：照 wgd run 写出来的样子，每步用时是编的
    t0 = datetime.strptime(day.STARTED, '%Y-%m-%d %H:%M:%S')
    steps = [{'name': name, 'status': 'ok', 'seconds': round(sec * (0.85 + rnd(day.ISSUE, name) % 30 / 100)) or 1, 'tail': []} for name, sec in STEPS]
    count = {k: len(draft[k]) for k in BLOCKS}
    steps[10]['tail'] = [f'写好 {count} ；退回后仍不合格 0 [] ；用整理结果顶上的 []']
    dump(root / 'run.json', {'issue': day.ISSUE, 'window': list(day.WINDOW), 'started': day.STARTED, 'steps': steps,
                             'finished': (t0 + timedelta(seconds=sum(s['seconds'] for s in steps) + 9)).strftime('%Y-%m-%d %H:%M:%S'),
                             'result': {'items': sum(count.values()), **count, 'dropped': len(draft['dropped']), 'fallback': [], 'problems_left': 0}})


def build_pages():
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / 'config.toml'
        cfg.write_text(f'[paths]\ndata_dir = "{DEMO}"\n', encoding='utf-8')
        env = os.environ | {'WGD_CONFIG': str(cfg), 'WGD_STATIC': '1', 'PYTHONPATH': str(REPO)}
        for _ in range(2):
            for day in DAYS:
                r = subprocess.run([sys.executable, '-P', '-m', 'wgd.web.build', day.ISSUE], cwd=REPO, env=env, capture_output=True, text=True)
                if r.returncode:
                    sys.exit(f'{day.ISSUE} 生成页面失败：\n{r.stdout}{r.stderr}')


def main():
    can_draw = art.available()
    old = {} if can_draw else {p.relative_to(DEMO): p.read_bytes() for p in DEMO.glob('issues/*/raw/*/*.jpg')}   # 画不了图：留着仓库里已有的
    have_image = lambda day: (lambda f: can_draw and f in art.IMAGES or Path('issues', day.ISSUE, 'raw/images', f) in old)
    built, failed = [], False
    for day in DAYS:
        table, topics, roster, errs = compile_day(day, have_image(day))
        draft = make_draft(day, topics)
        bad, warn, n = check(day, table, topics, draft, day.TALK)
        for x in errs + bad:
            print(f'✗ {day.ISSUE} {x}')
        for x in warn:
            print(f'· {day.ISSUE} {x}')
        failed = failed or bool(errs + bad)
        built.append((day, table, topics, roster, draft, n))
    if failed:
        sys.exit('校验没过，没有动 wgd/demo/')
    shutil.rmtree(DEMO, ignore_errors=True)
    for p, data in old.items():
        (DEMO / p).parent.mkdir(parents=True, exist_ok=True)
        (DEMO / p).write_bytes(data)
    for day, table, topics, roster, draft, n in built:
        write_issue(day, table, topics, roster, draft, day.TALK, can_draw)
    build_pages()
    leak = [str(p.relative_to(DEMO)) for p in DEMO.rglob('*') if p.suffix in ('.json', '.html', '.js') and (str(REPO.parent) in p.read_text(encoding='utf-8') or '/Users/' in p.read_text(encoding='utf-8'))]
    if leak:
        sys.exit(f'这些文件里带了本机路径：{leak}')
    for day, *_, n in built:
        print(f"✓ {day.ISSUE} 头条 {n['leads']}（合成 {n['multi_leads']}）日程 {n['calendar']} 主题 {n['threads']}（合成 {n['multi_threads']}，带看法 {n['views']}）速记 {n['notes']} 外部消息 {n['news']} 没收 {n['dropped']}"
              f"｜有出入 {n['caveat']}｜{n['messages']} 条消息 {n['groups']} 个群 {n['people']} 个人")
    size = sum(p.stat().st_size for p in DEMO.rglob('*') if p.is_file())
    print(f"{'配图和头像已重画' if can_draw else '没有 PIL 或字体：配图和头像沿用原来的'}；wgd/demo 共 {size / 1024:.0f} KB")


if __name__ == '__main__':
    main()
