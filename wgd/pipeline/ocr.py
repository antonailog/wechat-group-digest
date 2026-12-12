"""图片抽字：并行让模型读每张够清楚的图，抽出图的类别、一句话说明和图中全部文字。

用法：python -m wgd.pipeline.ocr <期号> [并发数，默认 6]
读：<期>/raw/images/*.jpg　写：<期>/work/ocr.json  {文件名: {w, h, status, img_kind, summary, ocr_text}}；已抽过的不重抽
缩略图门槛：max(w,h) < 320 或 min(w,h) < 200 记为 thumb_unreadable，不调模型。
抽失败的图记 error，不拦整期（下次跑会重抽）；用 macOS 自带的 sips 读图片尺寸。
"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from wgd.common import Issue, ask, extract_json, load_prompt, read_json, write_json

PROMPT = load_prompt('ocr')


def size(p):
    out = subprocess.run(['sips', '-g', 'pixelWidth', '-g', 'pixelHeight', str(p)], capture_output=True, text=True).stdout
    wh = [int(x) for x in re.findall(r'pixel(?:Width|Height): (\d+)', out)]
    return tuple(wh) if len(wh) == 2 else (0, 0)   # 读不出尺寸（不是图片）就当缩略图跳过


def main():
    P = Issue(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    OUT = P.work / 'ocr.json'
    res = read_json(OUT, {})
    todo = {}   # 要抽的图 → 尺寸。抽完一张才写进结果：这一步中途被停掉，没抽的不会被当成抽过了
    for p in sorted(P.images.glob('*.jpg')):
        f = p.name
        if f in res and 'error' not in res[f]:
            continue
        w, h = size(p)
        if max(w, h) < 320 or min(w, h) < 200:
            res[f] = {'w': w, 'h': h, 'status': 'thumb_unreadable'}
        else:
            res.pop(f, None)
            todo[f] = {'w': w, 'h': h, 'status': 'readable'}
    print(f'要抽字 {len(todo)} 张，并发 {n}', flush=True)

    def ocr(f):
        try:
            o = extract_json(ask(f'img-{f}', PROMPT.replace('{文件名}', f), P.work / 'ocr', attachments=[P.images / f], timeout=300, vision=True))
            if not isinstance(o, dict):
                return {'error': '回答不是一个 JSON 对象'}
            for k in ('img_kind', 'summary', 'ocr_text'):   # 后面的步骤按字符串用这几个字段：模型回了数组、数字的，拼成字符串
                v = o.get(k, '')
                o[k] = '\n'.join(map(str, v)) if isinstance(v, list) else '' if v is None else str(v)
            return o
        except Exception as e:
            return {'error': str(e)[-300:]}

    with ThreadPoolExecutor(max(n, 1)) as ex:
        for f, o in zip(todo, ex.map(ocr, todo)):
            res[f] = todo[f] | o
            write_json(OUT, res)
    write_json(OUT, res)
    bad = [f for f, o in res.items() if 'error' in o]
    print('完成；失败', len(bad), bad[:5])


if __name__ == '__main__':
    main()
