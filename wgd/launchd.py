"""装上 macOS 定时任务（launchd）：每 10 分钟、以及 Mac 醒来时检查一次（wgd schedule check），到点了就出当天这一期；
同时把本机阅读网站（wgd serve）装成开机自启、挂了自动拉起（标识是定时任务的标识加 -web）。

用法：wgd schedule install      按配置生成 plist，装好并马上检查一次
      wgd schedule uninstall    停掉并删除
plist 写到 ~/Library/LaunchAgents/<标识>.plist，标识、日志位置在配置的 [schedule] 里；代理在 [network] 里，运行时自己读。
launchd 里的 PATH 很短：这里把当前 PATH 和 agy、claude 所在目录都带进去，命令行才找得到；node 升级换了路径的话重装一次。
"""
import os
import plistlib
import subprocess
from pathlib import Path

from wgd.common import AGY, CFG, CLAUDE, CONFIG_FILE, find_command, module_cmd, resolve_path

T = CFG.get('schedule', {})
LABEL = T.get('label', 'local.wgd')
WEB = f'{LABEL}-web'
PLIST, WEB_PLIST = (Path.home() / 'Library/LaunchAgents' / f'{x}.plist' for x in (LABEL, WEB))
GUI = f'gui/{os.getuid()}'


def uninstall():
    for x in (LABEL, WEB):
        subprocess.run(['launchctl', 'bootout', f'{GUI}/{x}'], capture_output=True)
    PLIST.unlink(missing_ok=True)
    WEB_PLIST.unlink(missing_ok=True)
    print('已停掉并删除', PLIST, WEB_PLIST)


def install():
    for x in (LABEL, WEB):
        subprocess.run(['launchctl', 'bootout', f'{GUI}/{x}'], capture_output=True)
    dirs = [str(Path(p).parent) for p in (find_command(AGY), find_command(CLAUDE)) if p]
    path = ':'.join(dict.fromkeys(dirs + os.environ.get('PATH', '').split(':') + ['/usr/local/bin', '/opt/homebrew/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin']))
    env = {'PATH': path, 'LANG': 'en_US.UTF-8', 'PYTHONUNBUFFERED': '1', 'NO_PROXY': 'localhost,127.0.0.1,::1', 'WGD_CONFIG': str(CONFIG_FILE.resolve()),
           'PYTHONPATH': module_cmd('wgd')[1]['PYTHONPATH']}   # 装没装进这个 Python 都找得到 wgd
    logf = str(resolve_path(T.get('log', '~/Library/Logs/wgd.log')))
    run = lambda mod: module_cmd(mod)[0]
    plist = {'Label': LABEL, 'ProgramArguments': run('wgd.schedule'), 'RunAtLoad': True, 'StartInterval': 600,
             'EnvironmentVariables': env, 'StandardOutPath': logf, 'StandardErrorPath': logf}
    weblog = str(Path(logf).with_name(Path(logf).stem + '-web' + Path(logf).suffix))   # 网站单独一份日志，不和出报的混在一起
    web = {'Label': WEB, 'ProgramArguments': run('wgd.web.server'), 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 30,
           'EnvironmentVariables': env, 'StandardOutPath': weblog, 'StandardErrorPath': weblog}
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    for f, d in ((PLIST, plist), (WEB_PLIST, web)):   # 先装出报的定时任务；网站装不上只提醒，不影响出报（打不开网站就打开文件）
        f.write_bytes(plistlib.dumps(d))
        r = subprocess.run(['launchctl', 'bootstrap', GUI, str(f)], capture_output=True, text=True)
        if r.returncode and f == PLIST:
            raise SystemExit(f'装不上 {f.name}：{r.stderr.strip()}')
        if r.returncode:
            print(f'阅读网站没装上（{r.stderr.strip()}），出报不受影响；手动开：wgd serve')
    port = CFG.get('web', {}).get('port', 4360)
    print(f'已装好：{PLIST}、{WEB_PLIST}\n看简报：http://127.0.0.1:{port}/\n日志：{logf}\n马上检查一次：launchctl kickstart {GUI}/{LABEL}\n卸载：wgd schedule uninstall')
