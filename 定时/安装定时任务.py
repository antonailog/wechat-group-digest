"""装上 macOS 定时任务（launchd）：每 10 分钟、以及 Mac 醒来时运行一次 流水线/定时.py，到点了就出早报、晚报；
同时把本机阅读网站 页面/服务.py 装成开机自启、挂了自动拉起（标识是定时任务的标识加 -web）。

用法：python3 -I 定时/安装定时任务.py            按 配置/配置.toml 生成 plist，装好并马上跑一次检查
      python3 -I 定时/安装定时任务.py --卸载     停掉并删除
plist 写到 ~/Library/LaunchAgents/<标识>.plist，名字、日志位置在配置的 [定时] 里；代理在 [网络] 里，脚本运行时自己读。
launchd 里的 PATH 很短：这里把当前 PATH 和 agy、claude 所在目录都带进去，Gemini、Claude 命令行才找得到；node 升级换了路径的话重装一次。
"""
import os
import plistlib
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '流水线'))
from 公共 import CFG, 找命令, 根, 路径  # noqa: E402

T = CFG['定时']
LABEL = T.get('标识', 'local.qunliao-digest')
WEB = f'{LABEL}-web'
PLIST, WEB_PLIST = (Path.home() / 'Library/LaunchAgents' / f'{x}.plist' for x in (LABEL, WEB))
GUI = f'gui/{os.getuid()}'


def main():
    for x in (LABEL, WEB):
        subprocess.run(['launchctl', 'bootout', f'{GUI}/{x}'], capture_output=True)
    if sys.argv[1:] == ['--卸载']:
        PLIST.unlink(missing_ok=True)
        WEB_PLIST.unlink(missing_ok=True)
        print('已停掉并删除', PLIST, WEB_PLIST)
        return
    dirs = []
    for k in ('agy', 'claude'):
        c = str(CFG['模型'].get(k, k))
        p = 找命令(c)
        if p:
            dirs.append(str(Path(p).parent))
    path = ':'.join(dict.fromkeys(dirs + os.environ.get('PATH', '').split(':') + ['/usr/local/bin', '/opt/homebrew/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin']))
    env = {'PATH': path, 'LANG': 'en_US.UTF-8', 'PYTHONUNBUFFERED': '1', 'NO_PROXY': 'localhost,127.0.0.1,::1'}
    if os.environ.get('QUNLIAO_CONFIG'):
        env['QUNLIAO_CONFIG'] = os.environ['QUNLIAO_CONFIG']
    logf = str(路径(T.get('日志', '~/Library/Logs/qunliao-digest.log')))
    plist = {'Label': LABEL, 'ProgramArguments': [sys.executable, '-I', str(根 / '流水线/定时.py')], 'WorkingDirectory': str(根),
             'RunAtLoad': True, 'StartInterval': 600, 'EnvironmentVariables': env, 'StandardOutPath': logf, 'StandardErrorPath': logf}
    weblog = str(Path(logf).with_name(Path(logf).stem + '-web' + Path(logf).suffix))   # 网站单独一份日志，不和出报的混在一起
    web = {'Label': WEB, 'ProgramArguments': [sys.executable, '-I', str(根 / '页面/服务.py')], 'WorkingDirectory': str(根),
           'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 30, 'EnvironmentVariables': env, 'StandardOutPath': weblog, 'StandardErrorPath': weblog}
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    for f, d in ((PLIST, plist), (WEB_PLIST, web)):   # 先装出报的定时任务；网站装不上只提醒，不影响出报（打不开网站就打开文件）
        f.write_bytes(plistlib.dumps(d))
        r = subprocess.run(['launchctl', 'bootstrap', GUI, str(f)], capture_output=True, text=True)
        if r.returncode and f == PLIST:
            sys.exit(f'装不上 {f.name}：{r.stderr.strip()}')
        if r.returncode:
            print(f'阅读网站没装上（{r.stderr.strip()}），出报不受影响；手动开：python3 -I 页面/服务.py')
    port = CFG.get('网页', {}).get('端口', 4360)
    print(f'已装好：{PLIST}、{WEB_PLIST}\n看简报：http://127.0.0.1:{port}/\n日志：{logf}\n马上看一次：launchctl kickstart {GUI}/{LABEL}\n卸载：python3 -I 定时/安装定时任务.py --卸载')


if __name__ == '__main__':
    main()
