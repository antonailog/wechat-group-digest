"""把示例数据（wgd/demo/）导出成不需要后台的静态网站，放到博客之类的地方给人点着看。

用法：python3 tools/export_static.py <输出目录>          （先跑过 tools/make_demo.py）
写出：
    <输出目录>/index.html                      往期列表：wgd/web/index.html，各期信息直接写进页面（window.STATIC_ISSUES）
    <输出目录>/issues/<期号>/reader.html        三栏页
    <输出目录>/issues/<期号>/talk.js            今日交流
    <输出目录>/issues/<期号>/raw/images/*、raw/avatars/*
只拷页面要用的这些；work/、private/ 里的中间结果不拷。输出目录里原有的 index.html 和 issues/ 会被换掉，别的文件不动。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEMO = REPO / 'wgd/demo'


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1]).expanduser().resolve()
    if not (DEMO / 'issues').is_dir():
        sys.exit('还没有示例数据：先跑 tools/make_demo.py')
    with tempfile.TemporaryDirectory() as d:   # 各期信息和本机网站 /api/issues 给的一样：借 server 的函数算，配置临时指到示例数据
        cfg = Path(d) / 'config.toml'
        cfg.write_text(f'[paths]\ndata_dir = "{DEMO}"\n', encoding='utf-8')
        os.environ['WGD_CONFIG'] = str(cfg)
        sys.path.insert(0, str(REPO))
        from wgd.web import server
        issues = server.all_issues()
    bad = [p['n'] for p in issues if p['state'] != 'done' or '"static": true' not in (DEMO / 'issues' / p['n'] / 'reader.html').read_text(encoding='utf-8')]
    if not issues or bad:
        sys.exit(f'这几期的页面不是静态模式生成的，或者没出完：{bad}。重跑 tools/make_demo.py')
    out.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out / 'issues', ignore_errors=True)
    data = json.dumps(issues, ensure_ascii=False).replace('<', '\\u003c')   # 和 wgd/web/build.py 一样：数据里的 < 全转义，<!--、<script 打不乱页面
    page = (REPO / 'wgd/web/index.html').read_text(encoding='utf-8')
    if '/*CFG*/' not in page:
        sys.exit('wgd/web/index.html 里找不到 /*CFG*/，没法把各期信息写进去')
    (out / 'index.html').write_text(page.replace('/*CFG*/', f'const CFG = {{"run_at":"07:00","start":"","tz":8}}; window.STATIC_ISSUES = {data};'), encoding='utf-8')
    n = 1
    for p in issues:
        src, dst = DEMO / 'issues' / p['n'], out / 'issues' / p['n']
        files = [src / 'reader.html', src / 'talk.js', *sorted(src.glob('raw/images/*')), *sorted(src.glob('raw/avatars/*'))]
        for f in files:
            if f.is_file() and not f.name.startswith('.'):
                (dst / f.relative_to(src)).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dst / f.relative_to(src))
                n += 1
    size = sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
    print(f'{len(issues)} 期、{n} 个文件、{size / 1024:.0f} KB → {out}')


if __name__ == '__main__':
    main()
