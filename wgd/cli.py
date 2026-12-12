"""wgd：群聊简报的命令行入口。

    wgd init                    生成配置（~/.config/wgd/），第一次用先跑它
    wgd doctor                  查环境：TraceMemo、模型通道、选群名单、数据目录
    wgd groups [天数]           列出最近有消息的群，帮你挑要读哪些
    wgd run                     出一期：过去 24 小时，期号是今天
    wgd run <期号> <开始> <结束>  出指定时间窗的一期，时间写成 '2026-12-11 07:00'
    wgd serve                   开本机阅读网站
    wgd schedule install        装定时任务：每天到点自动出，网站开机自启
    wgd schedule uninstall      卸掉定时任务
    wgd schedule check          现在检查一次该不该出（定时任务每 10 分钟做的就是这个）
    wgd demo                    不接微信，先看一眼成品：用自带的虚构数据开阅读网站
    wgd migrate <旧配置.toml>   从 1.x 版（中文目录、早晚两期）搬过来
    wgd --version

配置文件位置可以用环境变量 WGD_CONFIG 指到别处。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
if not __package__:   # 直接 python wgd/cli.py 跑的：把包所在的目录放进搜索路径
    sys.path.insert(0, str(PACKAGE.parent))


def config_file():
    return Path(os.environ.get('WGD_CONFIG') or '~/.config/wgd/config.toml').expanduser()


def init(argv):
    f = config_file()
    if f.exists() and '--force' not in argv:
        sys.exit(f'已经有配置了：{f}\n要重新生成，先把它挪走，或者加 --force 覆盖。')
    f.parent.mkdir(parents=True, exist_ok=True)
    text = (PACKAGE / 'templates/config.toml').read_text(encoding='utf-8')
    f.write_text(text.replace('start = "2026-01-01 07:00"', f'start = "{datetime.now(timezone(timedelta(hours=8))):%Y-%m-%d %H:%M}"'), encoding='utf-8')   # 模板里的时区是 8
    for name in ('groups.txt', 'blocklist.txt'):
        if not (f.parent / name).exists():
            shutil.copy(PACKAGE / 'templates' / name, f.parent / name)
    print(f'''已生成：{f}
接下来：
  1. 打开 TraceMemo 的本机 HTTP API，把它给的 token 存进 ~/.config/tracememo/api-token
  2. 打开 {f}，按注释改：你的微信昵称、用哪条模型通道（[model] backend）
  3. wgd groups > {f.parent / 'groups.txt'}，再删掉不想读的群
  4. wgd doctor 看环境齐不齐；齐了就 wgd run 出第一期，wgd serve 看
还没接微信，想先看成品长什么样：wgd demo''')


def doctor(argv):
    from wgd import common
    ok = True

    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(('✓ ' if good else '✗ ') + text)
    line(True, f'配置：{common.CONFIG_FILE}')
    problems = common.preflight()
    for p in problems:
        line(False, p)
    if not problems:
        line(True, f'TraceMemo 连得上；模型通道 {common.BACKEND}（{common.MODEL}）')
    print(f'✓ 联网核对：{common.VERIFY_MODEL}' if common.VERIFY_MODEL else '· 联网核对没开（[model] verify_model 留空）：不影响出报，只是不查群里说法的公开出处')
    groups = common.selected_groups()
    line(bool(groups), f'选群名单：{len(groups)} 个群' if groups else '选群名单是空的：wgd groups 列出最近的群，挑出来存进配置目录的 groups.txt')
    try:
        common.DATA.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=common.DATA):
            pass
        line(True, f'数据目录：{common.DATA}')
    except OSError as e:
        line(False, f'数据目录写不进去（{common.DATA}）：{e}')
    sys.exit(0 if not problems and groups else 1)


def run(argv):
    from wgd.pipeline import run as pipeline
    if not argv:   # 不带参数：过去 24 小时，期号是今天。今天这期已经导出过（跑到一半，或者定时任务出过）就沿用它的时间窗，接着跑
        from wgd.common import BJ, ISSUES, read_json
        now = datetime.now(BJ).replace(second=0, microsecond=0)
        w = read_json(ISSUES / f'{now:%Y%m%d}' / 'raw/window.json', {})
        argv = [f'{now:%Y%m%d}', w.get('start') or f'{now - timedelta(days=1):%Y-%m-%d %H:%M}', w.get('end') or f'{now:%Y-%m-%d %H:%M}']
    pipeline.main(argv)


def schedule(argv):
    if argv == ['install']:
        from wgd import launchd
        launchd.install()
    elif argv == ['uninstall']:
        from wgd import launchd
        launchd.uninstall()
    elif argv == ['check']:
        from wgd import schedule as s
        s.main()
    else:
        sys.exit('用法：wgd schedule install | uninstall | check')


def demo(argv):
    """自带的虚构数据（群、人、产品、事件都是编的）：临时写一份只指向它的配置，开阅读网站。"""
    data = PACKAGE / 'demo'
    if not (data / 'issues').exists():
        sys.exit('这份安装里没带示例数据')
    port = int(argv[0]) if argv else 4365
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / 'config.toml'
        cfg.write_text(f'[paths]\ndata_dir = {json.dumps(str(data))}\n[web]\nport = {port}\n', encoding='utf-8')
        os.environ['WGD_CONFIG'] = str(cfg)
        os.environ['WGD_DEMO'] = '1'   # 示例：不记多报少报，首页不显示「今天这期」
        from wgd.web import server
        threading.Timer(1, lambda: subprocess.Popen(['open', f'http://127.0.0.1:{port}/'])).start()
        print(f'示例数据都是虚构的：http://127.0.0.1:{port}/ 。按 Ctrl+C 结束。')
        try:
            server.main()
        except KeyboardInterrupt:
            pass


def main():
    argv = sys.argv[1:]
    cmd, rest = (argv[0], argv[1:]) if argv else ('', [])
    if cmd in ('', '-h', '--help', 'help'):
        print(__doc__)
    elif cmd in ('-V', '--version'):
        from wgd import __version__
        print(__version__)
    elif cmd == 'init':
        init(rest)
    elif cmd == 'doctor':
        doctor(rest)
    elif cmd == 'groups':
        from wgd import groups
        groups.main(rest)
    elif cmd == 'run':
        run(rest)
    elif cmd == 'serve':
        from wgd.web import server
        server.main()
    elif cmd == 'schedule':
        schedule(rest)
    elif cmd == 'demo':
        demo(rest)
    elif cmd == 'migrate':
        from wgd import migrate
        migrate.main(rest)
    else:
        sys.exit(f'不认识的命令：{cmd}\n\n{__doc__}')


if __name__ == '__main__':
    main()
