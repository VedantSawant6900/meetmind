import json
from types import SimpleNamespace

import httpx
import httpx2
import anthropic
import pytest
from fastapi.testclient import TestClient

from meetmind_checker import server
from meetmind_checker.models import MODELS, ModelError, Models, QuotaError, SetupError

KEYS = {f"{name}_API_KEY": f"{name.lower()}-key" for name in ("GROQ", "OPENAI", "DEEPSEEK", "QWEN", "OPENROUTER")}
QUESTION = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hi"}]


def reply(content, finish_reason="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]})


class Setup:
    """Models with fake providers that give the queued responses and record what was sent."""

    def __init__(self, responses=(), env=KEYS, **options):
        self.queue, self.requests, self.sleeps = list(responses), [], []
        self.models = Models(
            env, transport=httpx.MockTransport(self.handle), sleep=self.sleeps.append, **options
        )

    def handle(self, request):
        self.requests.append(request)
        result = self.queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def sent(self):
        return json.loads(self.requests[-1].content)


class FakeClaude:
    def __init__(self, *results):
        self.queue, self.calls = list(results), []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **request):
        self.calls.append(request)
        result = self.queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def claude_reply(text, stop_reason="end_turn"):
    blocks = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(content=blocks, stop_reason=stop_reason)


@pytest.mark.parametrize(
    ("name", "host", "key", "sent_name"),
    [
        ("openai/gpt-oss-120b", "api.groq.com", "groq-key", "openai/gpt-oss-120b"),
        ("gpt-5.6-luna", "api.openai.com", "openai-key", "gpt-5.6-luna"),
        ("deepseek-flash", "api.deepseek.com", "deepseek-key", "deepseek-flash"),
        ("qwen3.8-flash", "dashscope-intl.aliyuncs.com", "qwen-key", "qwen3.8-flash"),
        ("openrouter:mistralai/some-model", "openrouter.ai", "openrouter-key", "mistralai/some-model"),
    ],
)
def test_the_name_alone_picks_the_connection(name, host, key, sent_name):
    setup = Setup([reply("hello")])
    assert setup.models.complete(QUESTION, name, 50).text == "hello"
    request = setup.requests[0]
    assert request.url.host == host and request.url.path.endswith("/chat/completions")
    assert request.headers["authorization"] == f"Bearer {key}"
    assert setup.sent()["model"] == sent_name


def test_provider_differences_are_handled():
    setup = Setup([reply("a"), reply("b"), reply("c")])
    setup.models.complete(QUESTION, "deepseek-flash", 50)
    assert setup.sent()["thinking"] == {"type": "disabled"} and setup.sent()["max_tokens"] == 50
    setup.models.complete(QUESTION, "qwen3.8-flash", 50)
    assert setup.sent()["enable_thinking"] is False
    setup.models.complete(QUESTION, "gpt-5.6-luna", 50)
    assert setup.sent()["max_completion_tokens"] == 50 and "temperature" not in setup.sent()


def test_claude_goes_through_its_own_sdk():
    claude = FakeClaude(claude_reply("hello", "max_tokens"))
    result = Setup(claude=claude).models.complete(QUESTION, "claude-haiku-5-5", 50, temperature=0.3)
    assert (result.text, result.finish_reason) == ("hello", "length")
    sent = claude.calls[0]
    assert sent["model"] == "claude-haiku-5-5" and sent["system"] == "Be brief."
    assert sent["messages"] == [{"role": "user", "content": "Hi"}]
    assert sent["max_tokens"] > 50 and "temperature" not in sent


def test_claude_errors_and_refusals():
    busy = httpx2.Response(429, headers={"retry-after": "3"}, request=httpx2.Request("POST", "https://x.test"))
    limit = anthropic.RateLimitError("slow down", response=busy, body=None)
    setup = Setup(claude=FakeClaude(limit, claude_reply("ok"), claude_reply("", "refusal")))
    assert setup.models.complete(QUESTION, "claude-haiku-5-5").text == "ok"
    assert setup.sleeps == [3]
    with pytest.raises(ModelError, match="declined"):
        setup.models.complete(QUESTION, "claude-haiku-5-5")


def test_default_model_comes_from_the_settings():
    setup = Setup([reply("a"), reply("b")], KEYS | {"LLM_MODEL": "deepseek-flash", "DEEPSEEK_BASE_URL": "http://local.test/v9/"})
    setup.models.complete(QUESTION)
    assert str(setup.requests[0].url) == "http://local.test/v9/chat/completions"
    assert Setup(env={}).models.find()[0] == "openai/gpt-oss-120b"


def test_setup_mistakes_are_explained_and_not_retried():
    setup = Setup(env={})
    with pytest.raises(SetupError, match="DEEPSEEK_API_KEY"):
        setup.models.complete(QUESTION, "deepseek-flash")
    with pytest.raises(SetupError, match="claude-haiku-5-5"):
        setup.models.complete(QUESTION, "claude-hiaku")
    with pytest.raises(SetupError, match="not a text model"):
        setup.models.complete(QUESTION, "whisper-large-v3")
    assert setup.sleeps == [] and not setup.models.is_ready("deepseek-flash")


def test_every_listed_model_resolves():
    models = Setup().models
    assert all(models.find(name, spec.kind)[0] == name for name, spec in MODELS.items())


def test_retries_rate_limits_outages_and_bad_json():
    setup = Setup(
        [
            httpx.Response(429, headers={"retry-after": "7"}),
            httpx.ConnectError("offline"),
            httpx.Response(503),
            reply("not json"),
            reply('```json\n{"label": "supported"}\n```'),
        ]
    )
    assert setup.models.json_model().complete_json("s", "u") == {"label": "supported"}
    assert setup.sleeps[0] == 7 and len(setup.sleeps) == 3


@pytest.mark.parametrize("text", ["Please try again in 1h2m3.5s.", "try again in 12m0s"])
def test_daily_quota_stops_at_once(text):
    setup = Setup([httpx.Response(429, text=text)])
    with pytest.raises(QuotaError):
        setup.models.complete(QUESTION)
    assert setup.sleeps == []


def test_millisecond_hint_is_not_read_as_minutes():
    setup = Setup([httpx.Response(429, text="try again in 500ms"), reply("ok")])
    setup.models.complete(QUESTION)
    assert setup.sleeps == [0.5]


def test_bad_key_is_not_retried():
    setup = Setup([httpx.Response(401, json={"error": {"message": "bad key"}})])
    with pytest.raises(ModelError, match="groq: bad key"):
        setup.models.complete(QUESTION)
    assert setup.sleeps == []


def test_cache_is_kept_per_model_and_never_holds_a_key(tmp_path):
    first = Setup([reply('{"a": 1}'), reply('{"a": 2}')], cache_dir=tmp_path)
    first.models.json_model("openai/gpt-oss-120b").complete_json("s", "u")
    assert first.models.json_model("deepseek-flash").complete_json("s", "u") == {"a": 2}
    again = Setup([], cache_dir=tmp_path)
    assert again.models.json_model("openai/gpt-oss-120b").complete_json("s", "u") == {"a": 1}
    assert not any("key" in file.read_text() for file in tmp_path.iterdir())


@pytest.fixture
def api(monkeypatch):
    def start(responses=(), env=KEYS):
        setup = Setup(responses, env, attempts=1)
        monkeypatch.setattr(server, "models", setup.models)
        return TestClient(server.app), setup

    return start


def test_api_lists_models_and_what_is_ready(api):
    client, _ = api(env={"LLM_MODEL": "deepseek-flash", "DEEPSEEK_API_KEY": "k"})
    body = client.get("/v1/models").json()
    ready = {model["name"]: model["ready"] for model in body["models"]}
    assert body["defaults"]["text"] == "deepseek-flash"
    assert ready["deepseek-flash"] and not ready["whisper-large-v3"]


def test_api_answers_chat_with_a_pasted_groq_key(api):
    client, setup = api([reply("hello")], env={})
    body = client.post(
        "/v1/chat/completions", json={"messages": QUESTION, "max_tokens": 9}, headers={"x-groq-api-key": "pasted"}
    ).json()
    assert body["choices"][0]["message"]["content"] == "hello"
    assert setup.requests[0].headers["authorization"] == "Bearer pasted"


def test_api_passes_on_limits_without_waiting(api):
    client, setup = api([httpx.Response(429, headers={"retry-after": "120"}, json={"error": {"message": "slow"}})])
    response = client.post("/v1/chat/completions", json={"messages": QUESTION})
    assert (response.status_code, response.headers["retry-after"]) == (429, "120")
    assert "slow" in response.json()["error"]["message"] and setup.sleeps == []


def test_api_transcribes(api):
    client, setup = api([httpx.Response(200, json={"text": "hi", "segments": [{"no_speech_prob": 0.1}]})])
    body = client.post(
        "/v1/audio/transcriptions",
        files={"file": ("a.webm", b"sound", "audio/webm")},
        data={"model": "whisper-large-v3-turbo", "language": "en"},
    ).json()
    sent = setup.requests[0].content
    assert body["segments"] and b"whisper-large-v3-turbo" in sent and b"verbose_json" in sent and b"sound" in sent
