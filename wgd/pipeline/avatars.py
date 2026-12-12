"""下载这一期发过言的群友的微信头像，三栏页右栏用（TraceMemo 没给头像链接的，页面上显示首字）。

用法：python -m wgd.pipeline.avatars <期号>
写：<期>/raw/avatars/<sender_id 的 md5 前 12 位>.jpg；已下载的跳过
头像链接来自 TraceMemo chatlog 每条消息的 img 字段，只下载，不存链接。头像是别人的照片，和聊天内容一样只留本机。
头像只是锦上添花：某个群拉不到、某张下不下来都跳过，不拦整期。
"""
import hashlib
import json
import sys
import urllib.parse
from datetime import timedelta

from wgd.common import Issue, download, selected_groups, tm

key = lambda sid: hashlib.md5(sid.encode()).hexdigest()[:12]


def main():
    P = Issue(sys.argv[1])
    P.avatars.mkdir(exist_ok=True)
    start, end = P.window()
    lo, hi = (start - timedelta(days=1)).astimezone(), (end + timedelta(days=1)).astimezone()
    ids = {stem: gid for gid, _, stem in selected_groups()}   # 导出文件名 → 群 wxid
    got = fail = 0
    for f in sorted(P.raw.glob('*.jsonl')):
        need = {json.loads(l)['sender_id'] for l in f.read_text(encoding='utf-8').split('\n') if l.strip()} - {''}
        need = {s for s in need if not (P.avatars / f'{key(s)}.jpg').exists()}
        gid = ids.get(f.stem)
        if not need or not gid:
            continue
        try:
            d = tm(f"chatlog?talker={urllib.parse.quote(gid)}&time={lo:%Y-%m-%d}~{hi:%Y-%m-%d}&format=json")
        except Exception:
            fail += len(need)
            continue
        url = {m.get('senderId'): m.get('img') for m in d.get('messages') or [] if m.get('img')}
        for s in need:
            if url.get(s):
                try:
                    (P.avatars / f'{key(s)}.jpg').write_bytes(download(url[s]))
                    got += 1
                except Exception:
                    fail += 1
    print(f'新下载 {got} 个头像，失败 {fail} 个；现有 {len(list(P.avatars.glob("*.jpg")))} 个')


if __name__ == '__main__':
    main()
