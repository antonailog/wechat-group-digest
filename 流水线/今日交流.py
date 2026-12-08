"""今日交流：导出这一期你的私聊和群里跟你有关的消息，交给 Gemini 写成 等你回 / 待办 / 和谁聊了，放在三栏页的今日总览里。

用法：python3 -I 流水线/今日交流.py <期号>
读：TraceMemo 全部会话；配置里的 [我] 昵称、不读名单；提示词 提示词/今日交流.txt
写（都在 <期>/私密/ 下，只在本机）：今日交流-原始.json（交给模型的输入）、今日交流.json（结果）、
   今日交流-头像.json（私聊对象名 → 头像文件；头像存在 原始消息/头像/）、记录/（发出的提示词和回答）

范围：
- 私聊：时间窗里有消息的私聊全算；公众号、文件传输助手这类系统会话不算，时间窗里只有推送链接、你没说话的会话也不算；不读名单里的人不读。
- 群聊：所有群（不只选群名单），你发的、@你的、引用你的都算；每条带前面 3 条当上下文。不读名单里的人的话不进上下文，被引用时也不带原话。
- 会话列表不按最近活跃排，所以全部会话都扫，8 个线程并发拉。
今日交流是附带的一块：出什么错都不拦整期，写一份带 error 的结果，页面上显示「这次没生成」；下次跑会重新生成。
配置里 [今日交流] 开启 = false 时什么都不做。
"""
import hashlib
import json
import re
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import BJ, CFG, gemini, tm, 下载, 写, 取json, 我的昵称, 期, 提示词, 读, 读名单  # noqa: E402

SKIP = re.compile(r'^(filehelper|weixin|fmessage|floatbottle|medianote|newsapp|notifymessage|brandsessionholder.*|gh_.*)$')
KEYS = ('waiting', 'todos', 'people')
me_ = lambda m: str(m.get('isSender')) == 'True'


def row(m, mid=None):
    cd = m.get('contentData') or {}
    text = cd.get('content') if cd.get('type') == 'quote' else (m.get('content') or '')
    if not text and (cd.get('title') or cd.get('url')):
        text = f"[链接] {cd.get('title', '')} {cd.get('url', '')}".strip()
    r = {'time': datetime.fromtimestamp(m['createTime'], BJ).strftime('%m-%d %H:%M'), 'me': me_(m),
         'sender': m.get('name') or '', 'type': m.get('type', ''), 'text': (text or '')[:800]}
    if cd.get('type') == 'quote':
        r['quote'] = f"{cd.get('quotedSender', '')}：{(cd.get('quotedContent') or '')[:120]}"
    if mid:
        r['id'] = mid
    return r


def export(P):
    start, end = P.窗口()
    block = set(读名单(CFG['我']['不读名单']))
    sess = tm('recent_chat?limit=3000')
    sess = sess.get('items', sess)
    private, groups, mine, avatars = [], [], set(我的昵称), {}
    lo, hi = (start - timedelta(days=3)).astimezone(), (end + timedelta(days=1)).astimezone()
    sess = [s for s in sess if not (s.get('isOfficialAccount') or SKIP.match(s['wxid']) or s['wxid'] in block)]

    def pull(s):   # 单个会话拉不到就跳过并计数
        try:
            return tm(f"chatlog?talker={urllib.parse.quote(s['wxid'])}&time={lo:%Y-%m-%d}~{hi:%Y-%m-%d}&format=json").get('messages') or []
        except Exception:
            return None
    with ThreadPoolExecutor(8) as ex:
        logs = list(ex.map(pull, sess))
    failed = sum(x is None for x in logs)
    for s, ms in zip(sess, logs):
        if ms is None:
            continue
        ms = sorted(ms, key=lambda m: m['createTime'])
        inwin = [m for m in ms if start <= datetime.fromtimestamp(m['createTime'], BJ) < end and m.get('type') != '系统消息']
        if not inwin or all(m.get('type') in ('公众号链接', '视频号') and not me_(m) for m in inwin):   # 只有推送的会话不算
            continue
        mine |= {m.get('name') for m in inwin if me_(m) and m.get('name')}
        name = s.get('remark') or s.get('m_nsNickName') or s['wxid']
        if s['type'] == 'group':
            groups.append((name, ms, inwin))
            continue
        before = [m for m in ms if datetime.fromtimestamp(m['createTime'], BJ) < start][-5:]
        private.append({'name': name, 'context_before': [row(m) for m in before], 'messages': inwin})
        url = next((m.get('img') for m in reversed(ms) if not me_(m) and m.get('img')), None)
        if url:   # 私聊对象的头像；wxid 只用来起文件名，不进交给模型的输入
            f = P.头像 / (hashlib.md5(s['wxid'].encode()).hexdigest()[:12] + '.jpg')
            try:
                P.头像.mkdir(exist_ok=True)
                if not f.exists():
                    f.write_bytes(下载(url))
                avatars[name] = f.name
            except Exception:
                pass
    k = 0   # 消息编号 m1…：私聊在前，群在后

    def nid():
        nonlocal k
        k += 1
        return f'm{k}'
    for p in private:
        p['messages'] = [row(m, nid()) for m in p['messages']]
    out_groups = []
    for name, ms, inwin in groups:
        keep = []
        hidden = {x.get('name') for x in ms if x.get('senderId') in block}   # 不读名单里的人在这个群的昵称

        def safe(x, mid=None):
            r = row(x, mid)
            if (x.get('contentData') or {}).get('quotedSender') in hidden:
                r['quote'] = '（不读名单里的人的消息）'
            return r
        inw = {id(m) for m in inwin}
        for i, m in enumerate(ms):
            if id(m) not in inw:
                continue
            cd = m.get('contentData') or {}
            at = any(f'@{x}' in (m.get('content') or '') for x in mine)
            quoted = cd.get('type') == 'quote' and cd.get('quotedSender') in mine
            if (me_(m) or at or quoted) and m.get('senderId') not in block:
                r = safe(m, nid())
                r['context_before'] = [safe(x) for x in ms[max(0, i - 3):i] if x.get('senderId') not in block]
                keep.append(r)
        if keep:
            out_groups.append({'name': name, 'messages': keep})
    data = {'window': f'{start:%m-%d %H:%M}~{end:%m-%d %H:%M}', 'excluded': '不读名单里的人；公众号和系统会话',
            'private': private, 'groups': out_groups}
    print(f'私聊 {len(private)} 个，群 {len(out_groups)} 个，共 {k} 条；{failed} 个会话没拉到', flush=True)
    return data, k, avatars


def tidy(res):
    """模型回答的结构不对就当没有：每部分只留字典条目。"""
    res = res if isinstance(res, dict) else {}
    return {k: [x for x in (res.get(k) or []) if isinstance(x, dict)] if isinstance(res.get(k), list) else [] for k in KEYS}


def main():
    P = 期(sys.argv[1])
    if not CFG.get('今日交流', {}).get('开启', True):
        print('配置里关掉了今日交流，跳过')
        return
    OUT = P.私密 / '今日交流.json'
    if OUT.exists() and not 读(OUT).get('error'):
        print('已有，跳过')
        return
    res, data, n, avatars = {k: [] for k in KEYS}, {'private': [], 'groups': []}, 0, {}
    try:
        data, n, avatars = export(P)
    except Exception as e:
        res['error'] = f'导出失败：{str(e)[-200:]}'
    写(P.私密 / '今日交流-原始.json', data)     # 导出失败也写，页面靠这三个文件画今日交流
    写(P.私密 / '今日交流-头像.json', avatars)
    if n:
        ask = (提示词 / '今日交流.txt').read_text(encoding='utf-8') + '\n\n## 输入\n\n' + json.dumps(data, ensure_ascii=False, indent=1) + '\n'
        for t in (1, 2):
            try:
                res = tidy(取json(gemini(f'今日交流{t}', ask, P.私密 / '记录', timeout=1200)))
                break
            except Exception as e:
                print(f'第 {t} 次没写成：', str(e)[-300:], flush=True)
                res['error'] = f'模型调用或解析失败：{str(e)[-200:]}'
        ids = {f'm{i}' for i in range(1, n + 1)}
        bad = [x for k in KEYS for x in res[k] if not set(x.get('src') or []) & ids]
        print(f"等你回 {len(res['waiting'])}，待办 {len(res['todos'])}，和谁聊了 {len(res['people'])}；src 对不上 {len(bad)}", flush=True)
    if res.get('error'):
        print('⚠ 今日交流没生成：', res['error'], flush=True)
    写(OUT, res)


if __name__ == '__main__':
    main()
