"""导出：从 TraceMemo 拉选群名单里每个群在时间窗内的消息，原样存下（不加工），图片下载到本地。

用法：python -m wgd.pipeline.export <期号> '<开始>' '<结束>'     时间按配置里的时区，格式 2026-12-08 08:00
写：<期>/raw/<群名>.jsonl（每行一条消息）、images/、window.json
- window.json 也是「导出做完了」的标志（wgd run 看它跳过这一步），所以全部群导完才写；中途断了下次整个重导。
- 某个群拉不到、某张图下不下来，记进 window.json 的「失败」跳过，不拦整期；一半以上的群都拉不到才算失败。
- TraceMemo 的 time 参数按本机日期算，所以前后各多取一天，再按 createTime 精确过滤。
"""
import json
import re
import sys
import urllib.parse
from datetime import datetime, timedelta

from wgd.common import BJ, Issue, selected_groups, tm, write_json

INVIS = re.compile(r'[\x00-\x1f\x7f​-‏⁠﻿]')


def nick(s):
    """不可见字符的昵称写成说明，免得看起来像没有发言人。"""
    clean = INVIS.sub('', s or '').strip()
    return clean or ('（昵称是不可见字符）' if s else '')


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    P = Issue(sys.argv[1])
    start, end = (datetime.strptime(x, '%Y-%m-%d %H:%M').replace(tzinfo=BJ) for x in sys.argv[2:4])
    groups = selected_groups()   # [(wxid, 群名, 文件名)]
    if not groups:
        sys.exit('选群名单是空的：跑 wgd groups 列出最近的群，把想读的行存进配置目录的 groups.txt')
    P.images.mkdir(exist_ok=True)
    (P.raw / 'window.json').unlink(missing_ok=True)
    lo, hi = (start - timedelta(days=1)).astimezone(), (end + timedelta(days=1)).astimezone()   # 换成本机时区的日期
    summary, failed = [], []
    for gid, name, stem in sorted(groups, key=lambda g: g[1]):
        try:
            d = tm(f"chatlog?talker={urllib.parse.quote(gid)}&time={lo:%Y-%m-%d}~{hi:%Y-%m-%d}&format=json")
        except Exception as e:
            failed.append(f'{name}：{str(e)[:80]}')
            continue
        rows = []
        for m in d.get('messages') or []:
            t = datetime.fromtimestamp(m['createTime'], BJ)
            if not (start <= t < end):
                continue
            cd = m.get('contentData') or {}
            r = {'id': m['localId'], 'ts': m['createTime'], 't': t.strftime('%m-%d %H:%M:%S'), 'sender': nick(m.get('name')),
                 'sender_id': m.get('senderId', ''), 'type': m['type'], 'text': m.get('content') or ''}
            if cd.get('type') == 'quote':
                r['text'] = cd.get('content') or r['text']
                r['quote'] = {'sender': nick(cd.get('quotedSender')), 'text': cd.get('quotedContent', '')}
            elif cd.get('url') or cd.get('title'):
                r['link'] = {k: cd[k] for k in ('title', 'desc', 'url') if cd.get(k)}
            med = m.get('media') or {}
            if med.get('type') == 'image' and med.get('available'):
                f = f"{gid.split('@')[0]}-{m['localId']}.jpg"
                p = P.images / f
                try:
                    if not p.exists():
                        p.write_bytes(tm(med['url'].removeprefix('/api/v1/'), raw=True))
                    r['image'] = f
                except Exception:
                    failed.append(f'{name} 的图 {f}')
            rows.append(r)
        (P.raw / f'{stem}.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
        summary.append((name, len(rows), sum('image' in r for r in rows)))
    bad_groups = [f for f in failed if '的图' not in f]
    if len(bad_groups) * 2 > len(groups):
        sys.exit(f'一半以上的群拉不到（{len(bad_groups)}/{len(groups)}），TraceMemo 可能没开：' + '；'.join(bad_groups[:3]))
    write_json(P.raw / 'window.json', {'start': f'{start:%Y-%m-%d %H:%M}', 'end': f'{end:%Y-%m-%d %H:%M}', '失败': failed})
    n = sum(s[1] for s in summary)
    print(f'{len(summary)} 个群，{n} 条消息，{sum(s[2] for s in summary)} 张图；没拉到 {len(failed)} 处' + (f'：{failed[:3]}' if failed else ''))


if __name__ == '__main__':
    main()
