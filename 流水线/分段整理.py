"""分段整理（Map）：每段 = 分段整理提示词 + 分段/Sxx.xml，并行交给 Gemini，各自整理出候选话题。

用法：python3 -I 流水线/分段整理.py <期号> [并发数，默认 7]
读：<期>/中间/分段/　写：分段/Sxx-结果.json（连同对应输入的哈希）、每段的提示词和回答
- 已经成功、且对应的输入没变的段不重跑；输入变了（比如图片补抽出字以后重新切段）就重跑，免得旧结果套到新段上。
- 回答解析不了、group_audit 没覆盖本段全部群、话题缺必填字段的，只重跑那一段（最多再跑 1 次）。
- 有段两次都失败，退出码非 0，总入口在这一步停下。
"""
import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import gemini, 取json, 写, 期, 提示词, 读  # noqa: E402

PROMPT = (提示词 / '分段整理.txt').read_text(encoding='utf-8')
必填 = ('topic_id', 'headline', 'msg_ids', 'section')


def main():
    P = 期(sys.argv[1])
    SEG = P.中间 / '分段'
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 7

    def run(seg):
        sid = seg['segment_id']
        xml = (SEG / f'{sid}.xml').read_text(encoding='utf-8')
        h = hashlib.md5(xml.encode()).hexdigest()
        out = SEG / f'{sid}-结果.json'
        if out.exists() and 读(out).get('_输入哈希') == h:
            return sid, '已有，跳过', True
        for k in range(2):
            try:
                d = 取json(gemini(sid, PROMPT + '\n\n' + xml, SEG))
                miss = set(seg['groups']) - {a.get('group_id') for a in d.get('group_audit', [])}
                bad = [t.get('topic_id', '?') for t in d.get('topics', []) if any(f not in t for f in 必填)]
                if miss or bad:
                    raise ValueError(f'group_audit 漏了 {sorted(miss)}' if miss else f'话题缺必填字段：{bad[:3]}')
                d['_输入哈希'] = h
                写(out, d)
                return sid, f"{len(d.get('topics', []))} 个候选", True
            except Exception as e:
                print(sid, f'第 {k + 1} 次不行：{str(e)[-200:]}', flush=True)
        return sid, '两次都失败', False

    segs = 读(SEG / '切段.json')['segments']
    with ThreadPoolExecutor(max(n, 1)) as ex:
        res = list(ex.map(run, segs))
    for sid, info, _ in res:
        print(sid, info, flush=True)
    bad = [sid for sid, _, ok in res if not ok]
    if bad:
        sys.exit(f'这几段没整理出来：{bad}')


if __name__ == '__main__':
    main()
