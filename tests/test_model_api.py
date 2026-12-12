"""调模型的 API 通道（OpenAI 兼容的 /chat/completions）：对着本机的假服务测正常返回、重试、不重试、带图、留档，以及别的通道的自检报错。"""
import base64
import json

import pytest

from wgd import common


@pytest.fixture
def waits(monkeypatch):
    """重试之间本来要等 5 秒、20 秒：换成只记下等了多久。"""
    waits = []
    monkeypatch.setattr(common.time, 'sleep', waits.append)
    return waits


def test_ask_sends_prompt_and_returns_answer(fake_api, waits, tmp_path):
    """正常情况：提示词发到 <base_url>/chat/completions，带着 key 文件里的 key 和配置的模型名，返回回答正文。"""
    fake_api.queue('模型的回答')
    assert common.ask('t1', '提示词正文', tmp_path, timeout=10) == '模型的回答'
    assert len(fake_api.requests) == 1
    req = fake_api.requests[0]
    assert req['path'] == '/v1/chat/completions'
    assert req['auth'] == 'Bearer test-key'
    assert req['json']['model'] == 'fake-model'
    assert req['json']['messages'] == [{'role': 'user', 'content': '提示词正文'}]


def test_ask_keeps_prompt_and_response_in_log_dir(fake_api, waits, tmp_path):
    """每次调用的提示词和回答都存进这一期自己的目录：<label>-prompt.md、<label>-response.md；目录不存在会建。"""
    fake_api.queue('回答全文\n第二行')
    log = tmp_path / 'work' / 'curate'
    common.ask('curate1', '提示词\n第二行', log, timeout=10)
    assert (log / 'curate1-prompt.md').read_text(encoding='utf-8') == '提示词\n第二行'
    assert (log / 'curate1-response.md').read_text(encoding='utf-8') == '回答全文\n第二行'


def test_ask_retries_after_rate_limit(fake_api, waits, tmp_path):
    """先被限流（429）再成功：自动重试，拿到的是成功那次的回答；重试前等过一会儿。"""
    fake_api.queue(429, '第二次才成')
    assert common.ask('t', '你好', tmp_path, timeout=10) == '第二次才成'
    assert len(fake_api.requests) == 2
    assert sum(waits) > 0


@pytest.mark.parametrize('status', [408, 429, 500, 502, 503, 504, 520, 522, 524])
def test_ask_retries_server_errors_then_gives_up(fake_api, waits, tmp_path, status):
    """限流、超时、服务端（或它前面的网关）一直出错：总共试三次，之后抛 RuntimeError（带上标签和最后一次的状态码），不无限重试。"""
    fake_api.queue(status, status, status, '第四次不该被用到')
    with pytest.raises(RuntimeError) as e:
        common.ask('批3', '你好', tmp_path, timeout=10)
    assert len(fake_api.requests) == 3
    assert '批3' in str(e.value) and str(status) in str(e.value)


@pytest.mark.parametrize('status', [400, 401, 403, 404, 422])
def test_ask_does_not_retry_client_errors(fake_api, waits, tmp_path, status):
    """key 不对、地址不对这类重试也没用的错误：只发一次就抛 RuntimeError，错误里带状态码和服务端说的话。"""
    fake_api.queue(status, '不该被用到')
    with pytest.raises(RuntimeError) as e:
        common.ask('t', '你好', tmp_path, timeout=10)
    assert len(fake_api.requests) == 1
    assert sum(waits) == 0
    assert str(status) in str(e.value) and '假服务故意回的' in str(e.value)


def test_failed_ask_leaves_prompt_but_no_response(fake_api, waits, tmp_path):
    """调用失败时提示词已经留档（方便查），不留一个假的回答文件。"""
    fake_api.queue(401)
    with pytest.raises(RuntimeError):
        common.ask('t', '查问题用的提示词', tmp_path, timeout=10)
    assert (tmp_path / 't-prompt.md').read_text(encoding='utf-8') == '查问题用的提示词'
    assert not (tmp_path / 't-response.md').exists()


def test_ask_retries_empty_answer(fake_api, waits, tmp_path):
    """接口回了 200、有 choices，但正文是空的：当成失败重试，下一次正常就用下一次的。"""
    fake_api.queue((200, {'choices': [{'message': {'content': ''}}]}), (200, {'choices': [{'message': {}}]}), '这次好了')
    assert common.ask('t', '你好', tmp_path, timeout=10) == '这次好了'
    assert len(fake_api.requests) == 3


@pytest.mark.parametrize('body, said', [
    ({'error': {'message': '额度用完了', 'code': 'insufficient_quota'}}, '额度用完了'),
    ({'choices': []}, 'choices'),
    ({'choices': None, 'msg': '模型不存在'}, '模型不存在'),
    ([1, 2], '[1, 2]'),
], ids=['错误写在响应体里', 'choices 是空的', 'choices 是 null', '响应体不是对象'])
def test_ask_does_not_retry_errors_wrapped_in_200(fake_api, waits, tmp_path, body, said):
    """有的接口出错也回 200、把错误写在响应体里：重试没用，只发一次就抛 RuntimeError，并带上接口说的话。"""
    fake_api.queue((200, body), '不该被用到')
    with pytest.raises(RuntimeError) as e:
        common.ask('t', '你好', tmp_path, timeout=10)
    assert len(fake_api.requests) == 1 and sum(waits) == 0
    assert said in str(e.value)
    assert not (tmp_path / 't-response.md').exists()


def test_ask_reports_truncated_answer_instead_of_returning_half(fake_api, waits, tmp_path):
    """回答到了输出上限被截断（finish_reason 是 length）：不把半截 JSON 当回答用，也不重试（再问还是截断），报错里提示调大 max_tokens。"""
    fake_api.queue((200, {'choices': [{'message': {'content': '{"leads": [{"id": "L1", "title": "写到一半'}, 'finish_reason': 'length'}]}), '不该被用到')
    with pytest.raises(RuntimeError) as e:
        common.ask('批1', '你好', tmp_path, timeout=10)
    assert len(fake_api.requests) == 1
    assert 'max_tokens' in str(e.value) and '批1' in str(e.value)
    assert not (tmp_path / '批1-response.md').exists()


def test_ask_accepts_normal_finish_reason(fake_api, waits, tmp_path):
    """正常结束（finish_reason 是 stop）的回答照常返回。"""
    fake_api.queue((200, {'choices': [{'message': {'content': '完整的回答'}, 'finish_reason': 'stop'}]}))
    assert common.ask('t', '你好', tmp_path, timeout=10) == '完整的回答'


def test_ask_sends_images_as_base64_labelled_with_file_names(fake_api, waits, tmp_path):
    """带图片附件时：请求里先是提示词，然后每张图前面一段文字写着它的文件名（提示词和材料是按文件名指图的），图本身是 base64 的 data: 地址（类型按扩展名）。"""
    jpg, png = tmp_path / 'a-3.jpg', tmp_path / 'b.png'
    jpg.write_bytes(b'\xff\xd8\xff\xe0jpeg-bytes')
    png.write_bytes(b'\x89PNG\r\n\x1a\npng-bytes')
    fake_api.queue('看到了两张图')
    assert common.ask('批1', '照材料写，图见附件', tmp_path / 'log', attachments=[jpg, png], timeout=10) == '看到了两张图'
    content = fake_api.requests[0]['json']['messages'][0]['content']
    assert content[0] == {'type': 'text', 'text': '照材料写，图见附件'}
    assert [c['type'] for c in content[1:]] == ['text', 'image_url', 'text', 'image_url']
    assert 'a-3.jpg' in content[1]['text'] and 'b.png' in content[3]['text']
    assert content[2]['image_url']['url'] == 'data:image/jpeg;base64,' + base64.b64encode(jpg.read_bytes()).decode()
    assert content[4]['image_url']['url'] == 'data:image/png;base64,' + base64.b64encode(png.read_bytes()).decode()


def test_ask_with_images_uses_main_model_unless_vision(fake_api, waits, tmp_path):
    """成稿时带着原图也用主模型；只有图片抽字（vision=True）才换用配置的 vision_model。"""
    jpg = tmp_path / 'a.jpg'
    jpg.write_bytes(b'\xff\xd8\xff\xe0jpeg-bytes')
    common.ask('批1', '成稿', tmp_path, attachments=[jpg], timeout=10)
    common.ask('img-a.jpg', '抽字', tmp_path, attachments=[jpg], timeout=10, vision=True)
    assert [r['json']['model'] for r in fake_api.requests] == ['fake-model', 'fake-vision']


def test_ask_without_images_uses_text_model(fake_api, waits, tmp_path):
    """没带图时用普通模型，消息正文就是一个字符串。"""
    common.ask('t', '只有字', tmp_path, attachments=[], timeout=10)
    body = fake_api.requests[0]['json']
    assert body['model'] == 'fake-model'
    assert body['messages'][0]['content'] == '只有字'
    assert 'max_tokens' not in body, '配置里没写 max_tokens 时不替接口指定输出上限'


def test_ask_retries_when_connection_is_dropped(fake_api, waits, tmp_path):
    """连接中途被断开（代理抖了一下）和服务端出错一样：重试，下一次正常就用下一次的。"""
    fake_api.queue('drop', '重连后成功')
    assert common.ask('t', '你好', tmp_path, timeout=10) == '重连后成功'


# ---------- 另一份配置的情况：子进程里跑 ----------
PREFLIGHT = 'import json; from wgd import common; print(json.dumps(common.preflight(need_tracememo=False), ensure_ascii=False))'


@pytest.mark.parametrize('model, expect', [
    ('[model]\nbackend = "agy"\n[model.agy]\ncommand = "/nonexistent/bin/agy"\nmodel = "gemini-test"\n', ['找不到 agy 命令行']),
    ('[model]\nbackend = "agy"\n[model.agy]\ncommand = "/nonexistent/bin/agy"\nmodel = ""\n', ['找不到 agy 命令行', '[model.agy] 里要写 model']),
    ('[model]\nbackend = "openai"\n', ['backend 只能是']),
    ('[model]\nbackend = "api"\n[model.api]\nbase_url = "http://127.0.0.1:9/v1"\nkey_file = "api-key"\nmodel = ""\n', ['base_url 和 model']),
    ('[model]\nbackend = "api"\n[model.api]\nbase_url = "http://127.0.0.1:9/v1"\nkey_file = "no-such-key"\nmodel = "m"\n', ['找不到 API key 文件']),
    ('[model]\nbackend = "api"\nverify_model = "claude-test"\nclaude = "/nonexistent/bin/claude"\n[model.api]\nbase_url = "http://127.0.0.1:9/v1"\nkey_file = "api-key"\nmodel = "m"\n', ['找不到 claude 命令行']),
], ids=['agy 没装', 'agy 没写模型', 'backend 写错', 'api 没写模型', 'api 没有 key 文件', '开了联网核对但没有 claude'])
def test_preflight_names_each_problem(sandbox, model, expect):
    """开跑前自检：模型通道缺什么就报什么（每个问题一条，说得出是哪一项），而不是等跑到一半才失败。"""
    sandbox.write_config(model=model)
    r = sandbox.run('-c', PREFLIGHT)
    assert r.returncode == 0, r.stderr
    problems = json.loads(r.stdout)
    assert len(problems) == len(expect)
    for want, got in zip(expect, problems):
        assert want in got


def test_import_without_config_exits_with_hint(sandbox):
    """还没有配置文件时，任何一步一启动就退出，并提示先跑 wgd init（不是一长串 traceback）。"""
    r = sandbox.run('-c', 'import wgd.common', env=sandbox.env(WGD_CONFIG=str(sandbox.config_dir / 'none.toml')))
    assert r.returncode != 0
    assert 'wgd init' in r.stderr and 'Traceback' not in r.stderr


def test_configured_proxy_does_not_capture_local_addresses(sandbox, fake_api):
    """配置里写了代理时，外网请求走代理，但本机地址（本机起的模型接口、TraceMemo）仍然直连：代理指向一个不通的端口，本机的假接口照样调得通。"""
    sandbox.write_config(extra='[network]\nproxy = "http://127.0.0.1:9"\n')
    fake_api.queue('直连成功')
    env = {k: v for k, v in sandbox.env().items() if k.lower() not in ('no_proxy', 'http_proxy', 'https_proxy', 'all_proxy')}
    code = 'import os, sys; from wgd import common; print(common.ask("p", "你好", sys.argv[1], timeout=10)); print(os.environ["HTTPS_PROXY"])'
    r = sandbox.run('-c', code, sandbox.root / 'log', env=env)
    assert r.returncode == 0, r.stderr
    assert '直连成功' in r.stdout.splitlines()
    assert r.stdout.splitlines()[-1] == 'http://127.0.0.1:9'
    assert len(fake_api.requests) == 1


ASK_ONCE = 'import sys; from wgd import common; common.ask("t", "你好", sys.argv[1], attachments=sys.argv[2:], timeout=10, vision=bool(sys.argv[2:]))'


@pytest.mark.parametrize('line, expect', [('max_tokens = 32000', 32000), ('max_tokens = 0', None), ('', None)], ids=['写了上限', '写 0', '没写'])
def test_max_tokens_from_config(sandbox, fake_api, line, expect):
    """配置 [model.api] max_tokens 写了正数就带进请求（回答被截断时调大用）；写 0 或没写就不带，用接口的默认值。"""
    sandbox.write_config(model=f'[model]\nbackend = "api"\n[model.api]\nbase_url = "{fake_api.url}/v1"\nkey_file = "api-key"\nmodel = "m1"\n{line}\n')
    r = sandbox.run('-c', ASK_ONCE, sandbox.root / 'log')
    assert r.returncode == 0, r.stderr
    assert fake_api.requests[0]['json'].get('max_tokens') == expect
    assert fake_api.requests[0]['auth'] == 'Bearer sandbox-key'


def test_vision_falls_back_to_main_model_when_not_configured(sandbox, fake_api):
    """没配 vision_model 时，图片抽字也用主模型。"""
    sandbox.write_config()
    img = sandbox.root / 'x.jpg'
    img.write_bytes(b'\xff\xd8\xff\xe0x')
    r = sandbox.run('-c', ASK_ONCE, sandbox.root / 'log', img)
    assert r.returncode == 0, r.stderr
    assert fake_api.requests[0]['json']['model'] == 'fake-model'
