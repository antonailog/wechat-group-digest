"""列出最近有消息的群，帮你挑要读哪些群：输出就是选群名单的格式，挑出想要的行存进配置目录的 groups.txt。

用法：wgd groups [天数，默认 7] > ~/.config/wgd/groups.txt    之后再删掉不想要的行
每行：wxid@chatroom<Tab>群名<Tab># 最近 N 天 M 条消息（第三列是注释，读名单时只看前两列）
"""
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from wgd.common import preflight, tm


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if problems := [x for x in preflight() if 'TraceMemo' in x]:   # 输出常被重定向进文件，报错走 stderr 才看得见
        sys.exit(problems[0])
    days = int(argv[0]) if argv else 7
    lo, hi = datetime.now() - timedelta(days=days), datetime.now() + timedelta(days=1)
    sess = tm('recent_chat?limit=3000')
    sess = [s for s in sess.get('items', sess) if s.get('type') == 'group']

    def count(s):
        try:
            return len(tm(f"chatlog?talker={urllib.parse.quote(s['wxid'])}&time={lo:%Y-%m-%d}~{hi:%Y-%m-%d}&format=json").get('messages') or [])
        except Exception:
            return 0
    with ThreadPoolExecutor(8) as ex:
        n = list(ex.map(count, sess))
    rows = sorted(((c, s) for c, s in zip(n, sess) if c), key=lambda x: -x[0])
    print(f'# 最近 {days} 天有消息的群，按消息数排。删掉不想读的行，存成配置目录的 groups.txt')
    for c, s in rows:
        print(f"{s['wxid']}\t{s.get('remark') or s.get('m_nsNickName') or s['wxid']}\t# 最近 {days} 天 {c} 条")


if __name__ == '__main__':
    main()
