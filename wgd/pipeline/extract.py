"""分段整理（Map）：每段 = 分段整理提示词 + segments/Sxx.xml，并行交给模型，各自整理出候选话题。

用法：python -m wgd.pipeline.extract <期号> [并发数，默认 7]
读：<期>/work/segments/　写：segments/Sxx-result.json（连同对应输入的哈希）、每段的提示词和回答
- 已经成功、且对应的输入没变的段不重跑；输入变了（比如图片补抽出字以后重新切段）就重跑，免得旧结果套到新段上。
- 回答解析不了、group_audit 没覆盖本段全部群、话题缺必填字段的，只重跑那一段（最多再跑 1 次）。
- 有段两次都失败，退出码非 0，总入口在这一步停下。
"""
import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor

from wgd.common import Issue, ask, extract_json, load_prompt, read_json, write_json

PROMPT = load_prompt('extract')
REQUIRED = ('topic_id', 'headline', 'msg_ids', 'section')


def main():
    P = Issue(sys.argv[1])
    SEG = P.work / 'segments'
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 7

    def run(seg):
        sid = seg['segment_id']
        xml = (SEG / f'{sid}.xml').read_text(encoding='utf-8')
        h = hashlib.md5(xml.encode()).hexdigest()
        out = SEG / f'{sid}-result.json'
        if out.exists() and read_json(out).get('_input_hash') == h:
            return sid, '已有，跳过', True
        for k in range(2):
            try:
                d = extract_json(ask(sid, PROMPT + '\n\n' + xml, SEG))
                miss = set(seg['groups']) - {a.get('group_id') for a in d.get('group_audit', [])}
                bad = [t.get('topic_id', '?') for t in d.get('topics', []) if any(f not in t for f in REQUIRED)]
                if miss or bad:
                    raise ValueError(f'group_audit 漏了 {sorted(miss)}' if miss else f'话题缺必填字段：{bad[:3]}')
                d['_input_hash'] = h
                write_json(out, d)
                return sid, f"{len(d.get('topics', []))} 个候选", True
            except Exception as e:
                print(sid, f'第 {k + 1} 次不行：{str(e)[-200:]}', flush=True)
        return sid, '两次都失败', False

    segs = read_json(SEG / 'segments.json')['segments']
    with ThreadPoolExecutor(max(n, 1)) as ex:
        res = list(ex.map(run, segs))
    for sid, info, _ in res:
        print(sid, info, flush=True)
    bad = [sid for sid, _, ok in res if not ok]
    if bad:
        sys.exit(f'这几段没整理出来：{bad}')


if __name__ == '__main__':
    main()
