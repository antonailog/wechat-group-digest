"""起子进程跑包里的模块。单独放一个文件：它不读配置，没有配置的时候（wgd migrate）也能用。"""
import os
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def module_cmd(module, *args):
    """返回 (命令, 环境变量)。把包所在的目录放进 PYTHONPATH，装没装进这个 Python 都找得到 wgd；-P 不让当前目录混进来。"""
    env = os.environ | {'PYTHONPATH': os.pathsep.join(filter(None, [str(PACKAGE.parent), os.environ.get('PYTHONPATH', '')]))}
    return [sys.executable, '-P', '-m', module, *args], env
