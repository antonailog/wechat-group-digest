"""图片抽字：并行让 Gemini 读每张够清楚的图，抽出图的类别、一句话说明和图中全部文字。

用法：python3 -I 流水线/图片抽字.py <期号> [并发数，默认 6]
读：<期>/原始消息/图/*.jpg　写：<期>/中间/图片抽字.json  {文件名: {w, h, status, img_kind, summary, ocr_text}}；已抽过的不重抽
缩略图门槛：max(w,h) < 320 或 min(w,h) < 200 记为 thumb_unreadable，不调模型。
抽失败的图记 error，不拦整期（下次跑会重抽）；用 macOS 自带的 sips 读图片尺寸。
"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import gemini, 取json, 写, 期, 提示词, 读  # noqa: E402

PROMPT = (提示词 / '图片抽字.txt').read_text(encoding='utf-8')


def size(p):
    out = subprocess.run(['sips', '-g', 'pixelWidth', '-g', 'pixelHeight', str(p)], capture_output=True, text=True).stdout
    wh = [int(x) for x in re.findall(r'pixel(?:Width|Height): (\d+)', out)]
    return tuple(wh) if len(wh) == 2 else (0, 0)   # 读不出尺寸（不是图片）就当缩略图跳过


def main():
    P = 期(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    OUT = P.中间 / '图片抽字.json'
    res = 读(OUT, {})
    todo = []
    for p in sorted(P.图.glob('*.jpg')):
        f = p.name
        if f in res and 'error' not in res[f]:
            continue
        w, h = size(p)
        if max(w, h) < 320 or min(w, h) < 200:
            res[f] = {'w': w, 'h': h, 'status': 'thumb_unreadable'}
        else:
            res[f] = {'w': w, 'h': h, 'status': 'readable'}
            todo.append(f)
    print(f'要抽字 {len(todo)} 张，并发 {n}', flush=True)

    def ocr(f):
        try:
            return 取json(gemini(f'图-{f}', PROMPT.replace('{文件名}', f), P.中间 / '图片抽字', 附件=[P.图 / f], timeout=300))
        except Exception as e:
            return {'error': str(e)[-300:]}

    with ThreadPoolExecutor(max(n, 1)) as ex:
        for f, o in zip(todo, ex.map(ocr, todo)):
            res[f].update(o)
            写(OUT, res)
    写(OUT, res)
    bad = [f for f, o in res.items() if 'error' in o]
    print('完成；失败', len(bad), bad[:5])


if __name__ == '__main__':
    main()
