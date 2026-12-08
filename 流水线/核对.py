"""联网核对：完整条目 + 标了待核查的短条目，分几份并行交给 Claude（只开放 WebSearch、WebFetch），写 背景核对.json。

用法：python3 -I 流水线/核对.py <期号> [份数，默认 3]
读：<期>/中间/整理结果.json　写：待核查.json、背景核对.json；每份的提示词和回答放 中间/核对/
- 只查 depth=full 的条目和标了 verify_hints 的短条目。
- 交出去的材料不带群名（换成「某群」）和群友编号（P001 这类换成「群友」）；提示词也要求搜索词里不放群名、昵称。
- 记着输入的哈希：输入没变就跳过；某一份失败，保留其他份的结果，下次跑只补缺的。
- Claude 以「无界面」方式跑：只开放两个联网工具、不加载用户设置和 MCP、不留会话，免得群聊内容里混进的指令动到别的工具。
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from 公共 import CFG, 取json, 写, 期, 找命令, 提示词, 读, 选群  # noqa: E402

ASK = (提示词 / '核对.txt').read_text(encoding='utf-8')
MODEL = CFG['模型'].get('核对模型', '')   # 留空就不做联网核对


CLAUDE = 找命令(CFG['模型'].get('claude', 'claude')) if MODEL else None   # 可以写命令名、全路径或带 * 的通配路径（按版本号挑最新的）


def run(LOG, n, part, window):
    text = ASK.replace('{时间窗}', window).replace('{话题}', json.dumps(part, ensure_ascii=False, indent=1))
    (LOG / f'份{n}-发出的提示词.md').write_text(text, encoding='utf-8')
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run([CLAUDE, '-p', '--model', MODEL, '--output-format', 'json', '--tools', 'WebSearch,WebFetch',
                            '--allowedTools', 'WebSearch,WebFetch', '--setting-sources', 'project', '--strict-mcp-config',
                            '--no-session-persistence'], input=text, capture_output=True, text=True, cwd=cwd, timeout=2400)
    try:
        j = json.loads(r.stdout)
    except Exception:
        raise RuntimeError(f'份{n} 调用失败：' + (r.stdout + r.stderr)[-800:])
    if j.get('is_error') or (j.get('modelUsage') and MODEL not in j['modelUsage']):   # 旧版 claude 认不出新模型名时会悄悄换成别的模型
        raise RuntimeError(f'份{n} 出错或模型不对：{str(j.get("result"))[-400:]} {list(j.get("modelUsage") or {})}')
    body = j.get('result', '')
    (LOG / f'份{n}-模型回答.md').write_text(body, encoding='utf-8')
    out = 取json(body)
    print(f'份{n}', len(out), '条', f'{(j.get("duration_ms") or 0) / 1000:.0f} 秒', flush=True)
    return {k: v for k, v in out.items() if k in part and isinstance(v, dict)}


def main():
    P = 期(sys.argv[1])
    if not MODEL:
        写(P.中间 / '背景核对.json', {})
        print('配置里没写核对模型，跳过联网核对')
        return
    parts_n = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    LOG = P.中间 / '核对'
    LOG.mkdir(exist_ok=True)
    res = 读(P.中间 / '整理结果.json')
    s, e = P.窗口()
    window = f'{s:%Y-%m-%d %H:%M} 到 {e:%Y-%m-%d %H:%M}'
    groups = sorted({m['group'] for m in 读(P.中间 / '消息表.json').values()} | {n for _, n, _ in 选群()}, key=len, reverse=True)

    def nm(t):   # 交出去的材料不带群名和群友编号
        t = re.sub(r'(?<![A-Za-z0-9])P\d{3}(?!\d)', '群友', t or '')
        for g in groups:
            t = t.replace(g, '某群')
        return t
    need = {}
    for x in res['topics']:
        if x.get('depth', 'full') == 'full' or x.get('verify_hints'):
            need[x['topic_id']] = {'headline': nm(x.get('headline', '')), 'summary': nm(x.get('topic_summary', '')),
                                   'key_facts': [nm((k.get('label', '') + '：' if k.get('label') else '') + k.get('value', '')) for k in x.get('key_facts', [])],
                                   'verify_hints': [nm(v) for v in x.get('verify_hints', [])]}
    写(P.中间 / '待核查.json', need)
    h = hashlib.md5(json.dumps(need, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    old = 读(P.中间 / '背景核对.json', {})
    got = {k: v for k, v in old.items() if k in need} if old.get('_输入哈希') == h else {}
    if got and all(k in got for k in need):
        print('输入没变、都核对过了，跳过')
        return
    need_left = {k: v for k, v in need.items() if k not in got}
    ks = list(need_left)
    parts = [{k: need_left[k] for k in ks[i::parts_n]} for i in range(parts_n) if ks[i::parts_n]]
    print('要核对', len(need_left), '条（共', len(need), '条），分', len(parts), '份', flush=True)

    def safe(a):
        try:
            return run(LOG, *a, window)
        except Exception as e:   # 一份失败不丢其他份
            print(str(e)[-300:], flush=True)
            return {}
    if parts:
        with ThreadPoolExecutor(len(parts)) as ex:
            for o in ex.map(safe, enumerate(parts, 1)):
                got.update(o)
        miss = [k for k in need if k not in got]
        if miss:   # 漏的再查一次
            print('漏了', miss, '，再查一次', flush=True)
            got.update(safe(('补', {k: need[k] for k in miss})))
    写(P.中间 / '背景核对.json', {**got, '_输入哈希': h})
    miss = [k for k in need if k not in got]
    print('写好 背景核对.json', len(got), '/', len(need), '条；仍缺', miss)
    if miss and not got:
        sys.exit('一条都没核对出来')


if __name__ == '__main__':
    main()
