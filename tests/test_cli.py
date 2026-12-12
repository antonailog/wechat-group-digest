"""命令行入口（wgd.cli）：用子进程按用户的用法跑 python -P -m wgd.cli …，配置位置用 WGD_CONFIG 指到临时目录。"""
import json
import tomllib
from datetime import datetime, timedelta, timezone

import pytest

import wgd
from wgd import common


def cli(sandbox, *args, **env):
    return sandbox.run('-m', 'wgd.cli', *args, env=sandbox.env(**env))


@pytest.mark.parametrize('flag', ['--version', '-V'])
def test_version(sandbox, flag):
    """wgd --version 打印包的版本号，不需要先有配置。"""
    r = cli(sandbox, flag)
    assert r.returncode == 0 and r.stdout.strip() == wgd.__version__


def test_python_dash_m_wgd_is_the_same_entry(sandbox):
    """python -m wgd 和 wgd 是同一个入口。"""
    r = sandbox.run('-m', 'wgd', '--version')
    assert r.returncode == 0 and r.stdout.strip() == wgd.__version__


@pytest.mark.parametrize('args', [[], ['--help'], ['-h'], ['help']])
def test_no_arguments_prints_help(sandbox, args):
    """不带参数（或 --help）打印用法，列出主要的子命令；不需要先有配置，正常退出。"""
    r = cli(sandbox, *args)
    assert r.returncode == 0
    for cmd in ('wgd init', 'wgd doctor', 'wgd run', 'wgd serve', 'wgd schedule install', 'wgd migrate'):
        assert cmd in r.stdout


@pytest.mark.parametrize('args', [['frobnicate'], ['--nope'], ['Init']])
def test_unknown_command_fails_with_usage(sandbox, args):
    """不认识的命令：退出码非 0，在错误输出里说是哪个命令不认识，并附上用法。"""
    r = cli(sandbox, *args)
    assert r.returncode != 0
    assert args[0] in r.stderr and 'wgd init' in r.stderr
    assert 'Traceback' not in r.stderr


def test_init_writes_config_and_list_templates(sandbox):
    """wgd init 在 WGD_CONFIG 指的位置生成配置（上级目录不存在会建），旁边放好选群名单、不读名单的模板。"""
    target = sandbox.root / 'fresh' / 'wgd' / 'config.toml'
    r = cli(sandbox, 'init', WGD_CONFIG=str(target))
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in target.parent.iterdir()) == ['blocklist.txt', 'config.toml', 'groups.txt']
    assert str(target) in r.stdout
    assert not list(sandbox.home.iterdir()), '不该往家目录写东西'


def test_init_config_is_valid_and_starts_now(sandbox):
    """生成的配置能解析、各步要读的段都在；[schedule] start 填成了生成时的时刻（之前的不补出）。"""
    target = sandbox.root / 'fresh' / 'config.toml'
    cli(sandbox, 'init', WGD_CONFIG=str(target))
    cfg = tomllib.loads(target.read_text(encoding='utf-8'))
    assert {'paths', 'tracememo', 'groups', 'me', 'reader', 'talk', 'schedule', 'model', 'web', 'network'} <= set(cfg)
    assert cfg['model']['backend'] in ('agy', 'api') and {'agy', 'api'} <= set(cfg['model'])
    start = datetime.strptime(cfg['schedule']['start'], '%Y-%m-%d %H:%M')
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)   # 模板里的时区是 8，start 按它写
    assert abs(now - start) < timedelta(minutes=5)
    assert (target.parent / cfg['groups']['file']).exists() and (target.parent / cfg['me']['blocklist']).exists()


def test_init_list_templates_have_no_active_entries(sandbox):
    """生成的选群名单、不读名单里只有说明和注释掉的示例：刚 init 完不会去读一个并不存在的示例群。"""
    target = sandbox.root / 'fresh' / 'config.toml'
    cli(sandbox, 'init', WGD_CONFIG=str(target))
    assert common.read_list(target.parent / 'groups.txt') == {}
    assert common.read_list(target.parent / 'blocklist.txt') == {}
    assert (target.parent / 'groups.txt').read_text(encoding='utf-8').strip(), '说明文字还在'


def test_init_refuses_to_overwrite(sandbox):
    """已经有配置时再跑 wgd init：拒绝（退出码非 0，提示 --force），改过的配置原样留着。"""
    target = sandbox.root / 'fresh' / 'config.toml'
    cli(sandbox, 'init', WGD_CONFIG=str(target))
    target.write_text(target.read_text(encoding='utf-8') + '\n# 我改过的\n', encoding='utf-8')
    r = cli(sandbox, 'init', WGD_CONFIG=str(target))
    assert r.returncode != 0
    assert '--force' in r.stderr and str(target) in r.stderr
    assert '# 我改过的' in target.read_text(encoding='utf-8')


def test_init_force_regenerates_config_but_keeps_lists(sandbox):
    """wgd init --force 重新生成配置；已经填好的选群名单不动。"""
    target = sandbox.root / 'fresh' / 'config.toml'
    cli(sandbox, 'init', WGD_CONFIG=str(target))
    target.write_text('# 写坏了的配置\n', encoding='utf-8')
    (target.parent / 'groups.txt').write_text('111@chatroom\t我挑好的群\n', encoding='utf-8')
    r = cli(sandbox, 'init', '--force', WGD_CONFIG=str(target))
    assert r.returncode == 0, r.stderr
    assert 'paths' in tomllib.loads(target.read_text(encoding='utf-8'))
    assert (target.parent / 'groups.txt').read_text(encoding='utf-8') == '111@chatroom\t我挑好的群\n'


@pytest.mark.parametrize('args', [['doctor'], ['run'], ['serve'], ['groups'], ['schedule', 'check']])
def test_commands_needing_config_point_to_init(sandbox, args):
    """还没有配置就跑要读配置的命令：退出码非 0，提示先跑 wgd init，不甩 traceback。"""
    r = cli(sandbox, *args, WGD_CONFIG=str(sandbox.root / 'none' / 'config.toml'))
    assert r.returncode != 0
    assert 'wgd init' in r.stderr and 'Traceback' not in r.stderr


@pytest.mark.parametrize('args', [['schedule'], ['schedule', 'start'], ['schedule', 'install', 'now']])
def test_schedule_with_unknown_action_shows_usage(sandbox, args):
    """wgd schedule 后面不是 install / uninstall / check：只打印用法，不去动定时任务。"""
    r = cli(sandbox, *args)
    assert r.returncode != 0 and 'install | uninstall | check' in r.stderr


# ---------- doctor：TraceMemo 和模型接口都用本机假服务 ----------
def test_doctor_passes_when_everything_is_in_place(sandbox, fake_api):
    """TraceMemo 连得上、模型通道配好、选群名单有群、数据目录能写：wgd doctor 退出码 0。"""
    sandbox.write_config()
    (sandbox.config_dir / 'groups.txt').write_text('111@chatroom\t甲群\n', encoding='utf-8')
    fake_api.tracememo_up = True
    r = cli(sandbox, 'doctor')
    assert r.returncode == 0, r.stdout + r.stderr
    assert '1 个群' in r.stdout and str(sandbox.data) in r.stdout
    assert fake_api.tm_requests and fake_api.tm_requests[0]['auth'] == 'Bearer sandbox-token'


@pytest.mark.parametrize('tracememo_up, groups, expect', [(False, '111@chatroom\t甲群\n', 'TraceMemo'), (True, '# 还没挑群\n', '选群名单是空的')], ids=['TraceMemo 没开', '没选群'])
def test_doctor_fails_and_says_what_is_missing(sandbox, fake_api, tracememo_up, groups, expect):
    """缺一样就退出码非 0，并说出缺的是什么。"""
    sandbox.write_config()
    (sandbox.config_dir / 'groups.txt').write_text(groups, encoding='utf-8')
    fake_api.tracememo_up = tracememo_up
    r = cli(sandbox, 'doctor')
    assert r.returncode != 0
    assert expect in r.stdout


# ---------- run：开跑前的参数检查（到不了导出那一步，不碰微信和模型） ----------
@pytest.mark.parametrize('args, expect', [
    (['20261212'], '用法'),
    (['20261212', '2026-12-11 07:00'], '用法'),
    (['20261212', '2026-12-11', '2026-12-12'], '时间格式'),
    (['20261212', '12-11 07:00', '12-12 07:00'], '时间格式'),
])
def test_run_rejects_malformed_arguments(sandbox, args, expect):
    """wgd run 的参数个数或时间写法不对：说明正确写法后退出，不建这一期的文件夹。"""
    sandbox.write_config()
    r = cli(sandbox, 'run', *args)
    assert r.returncode != 0 and expect in r.stderr
    assert list(sandbox.issues.iterdir()) == []


def test_run_refuses_same_issue_with_different_window(sandbox, put):
    """同一个期号已经按别的时间窗导出过：拒绝跑（免得拿旧导出出新一期），已有的导出不动。"""
    sandbox.write_config()
    wf = put(sandbox.issues / '20261212/raw/window.json', {'start': '2026-12-11 07:00', 'end': '2026-12-12 07:00'})
    r = cli(sandbox, 'run', '20261212', '2026-12-11 21:00', '2026-12-12 07:00')
    assert r.returncode != 0
    assert '2026-12-11 07:00' in r.stderr and '时间窗' in r.stderr
    assert '"2026-12-11 07:00"' in wf.read_text(encoding='utf-8')
    assert not (sandbox.issues / '20261212/run.json').exists()


def test_run_without_arguments_resumes_todays_existing_window(sandbox, put):
    """wgd run 不带参数、今天这期已经导出过（跑到一半，或者定时任务出过）：沿用它的时间窗接着跑，而不是按「过去 24 小时」另算一个窗、被当成时间窗冲突拒绝。
    （这里让自检因为缺 key 文件停下，到不了调模型那一步。）"""
    sandbox.write_config(model='[model]\nbackend = "api"\n[model.api]\nbase_url = "http://127.0.0.1:9/v1"\nkey_file = "no-such-key"\nmodel = "m"\n')
    now = datetime.now(timezone(timedelta(hours=8)))
    window = {'start': f'{now - timedelta(days=1):%Y-%m-%d} 03:21', 'end': f'{now:%Y-%m-%d} 00:01'}
    wf = put(sandbox.issues / f'{now:%Y%m%d}' / 'raw/window.json', window)
    r = cli(sandbox, 'run')
    assert r.returncode != 0
    assert '自检没过' in r.stderr and 'API key' in r.stderr
    assert '时间窗不一样' not in r.stderr and 'Traceback' not in r.stderr
    assert json.loads(wf.read_text(encoding='utf-8')) == window, '已有的导出不动'
    assert not (wf.parent.parent / 'run.json').exists()
