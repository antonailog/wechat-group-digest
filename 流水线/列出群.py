"""列出最近有消息的群，帮你挑要读哪些群：输出就是选群名单的格式，挑出想要的行存进 配置/选群.txt。

用法：python3 -I 流水线/列出群.py [天数，默认 7]        > 配置/选群.txt 之后再删掉不想要的行
每行：wxid@chatroom<Tab>群名<Tab># 最近 N 天 M 条消息（第三列是注释，读名单时只看前两列）
"""
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import 自检, tm  # noqa: E402


def main():
    if 问题 := [x for x in 自检() if 'TraceMemo' in x]:   # 输出常被重定向进文件，报错走 stderr 才看得见
        sys.exit(问题[0])
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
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
    print(f'# 最近 {days} 天有消息的群，按消息数排。删掉不想读的行，存成 配置/选群.txt')
    for c, s in rows:
        print(f"{s['wxid']}\t{s.get('remark') or s.get('m_nsNickName') or s['wxid']}\t# 最近 {days} 天 {c} 条")


if __name__ == '__main__':
    main()
