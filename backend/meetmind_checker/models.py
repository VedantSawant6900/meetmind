"""Every AI model MeetMind can use, behind one class. Switch by changing the model name.

    models = Models()
    models.complete([{"role": "user", "content": "Hi"}], model="claude-haiku-5-5")
    models.complete([{"role": "user", "content": "Hi"}], model="deepseek-flash")

To add a model, add a line to MODELS. To add a company with an OpenAI-style API, add a line to
PROVIDERS. A model that is not listed also works as "provider:model", for example
"openrouter:mistralai/mistral-large".
"""

import hashlib
import json
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import anthropic
import httpx

Message = dict[str, str]


@dataclass(frozen=True)
class Provider:
    """An OpenAI-style API. <NAME>_API_KEY holds its key and <NAME>_BASE_URL can replace its URL."""

    base_url: str
    limit_field: str = "max_tokens"
    has_temperature: bool = True


@dataclass(frozen=True)
class Model:
    provider: str
    kind: str = "text"
    options: Mapping[str, Any] = field(default_factory=dict)
    api_name: str = ""


ANTHROPIC = "anthropic"

PROVIDERS = {
    "groq": Provider("https://api.groq.com/openai/v1", limit_field="max_completion_tokens"),
    "openai": Provider(
        "https://api.openai.com/v1", limit_field="max_completion_tokens", has_temperature=False
    ),
    "deepseek": Provider("https://api.deepseek.com"),
    # Newer Qwen accounts have their own URL. Put it in QWEN_BASE_URL.
    "qwen": Provider("https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
    "openrouter": Provider("https://openrouter.ai/api/v1"),
}

# Thinking is off where it is on by default, because it would use up the short reply limits.
_DEEPSEEK = {"thinking": {"type": "disabled"}}
_QWEN = {"enable_thinking": False}

MODELS = {
    "claude-haiku-5-5": Model(ANTHROPIC),
    "claude-sonnet-5-6": Model(ANTHROPIC),
    "claude-opus-5-6": Model(ANTHROPIC),
    "openai/gpt-oss-120b": Model("groq"),
    "gpt-5.6-luna": Model("openai", options={"reasoning_effort": "none"}),
    "deepseek-flash": Model("deepseek", options=_DEEPSEEK),
    "deepseek-v4-pro": Model("deepseek", options=_DEEPSEEK),
    "qwen3.8-flash": Model("qwen", options=_QWEN),
    "qwen3.7-plus": Model("qwen", options=_QWEN),
    "whisper-large-v3": Model("groq", kind="transcription"),
    "whisper-large-v3-turbo": Model("groq", kind="transcription"),
}

DEFAULTS = {"text": "openai/gpt-oss-120b", "transcription": "whisper-large-v3"}
DEFAULT_SETTINGS = {"text": "LLM_MODEL", "transcription": "TRANSCRIPTION_MODEL"}

# Claude counts its thinking towards the limit, so leave room on top of the reply.
CLAUDE_THINKING_ROOM = 4096
JSON_ATTEMPTS = 3


class ModelError(RuntimeError):
    """A model could not answer. `status` is the HTTP status, or None for a network problem."""

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after

    @property
    def temporary(self) -> bool:
        return self.status is None or self.status in (408, 409, 429) or self.status >= 500


class SetupError(ModelError):
    """The model name or its key is missing or wrong."""


class QuotaError(ModelError):
    """The provider wants a longer wait than is worth sitting through."""


@dataclass(frozen=True)
class Completion:
    text: str
    finish_reason: str = "stop"


class JSONModel(Protocol):
    def complete_json(self, system: str, user: str) -> dict[str, Any]: ...


class Models:
    """All model connections. `attempts` and `max_wait` say how patiently to retry."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        cache_dir: Path | None = None,
        attempts: int = 6,
        max_wait: float = 90,
        transport: httpx.BaseTransport | None = None,
        claude: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._env = os.environ if env is None else env
        self._cache_dir = cache_dir
        self._attempts = attempts
        self._max_wait = max_wait
        self._http = httpx.Client(timeout=60, transport=transport)
        self._claude = claude
        self._sleep = sleep

    def default(self, kind: str = "text") -> str:
        return self._env.get(DEFAULT_SETTINGS[kind]) or DEFAULTS[kind]

    def find(self, name: str = "", kind: str = "text") -> tuple[str, Model]:
        """Turn a model name into its connection. An empty name means the default."""
        name = name.strip() or self.default(kind)
        model = MODELS.get(name)
        if not model:
            provider, separator, api_name = name.partition(":")
            if separator and api_name and (provider in PROVIDERS or provider == ANTHROPIC):
                model = Model(provider, kind, api_name=api_name)
            else:
                known = ", ".join(n for n, m in MODELS.items() if m.kind == kind)
                raise SetupError(f'Unknown model "{name}". Use one of: {known}, or "provider:model".', 404)
        if model.kind != kind:
            raise SetupError(f'"{name}" is a {model.kind} model, not a {kind} model.', 404)
        if kind == "transcription" and model.provider == ANTHROPIC:
            raise SetupError("Claude cannot transcribe audio. Pick a Whisper model.", 404)
        return name, model

    def is_ready(self, name: str = "", kind: str = "text") -> bool:
        """Whether the credentials for this model are set up."""
        try:
            _, model = self.find(name, kind)
            if model.provider == ANTHROPIC:
                self._claude_client()
            else:
                self._key(model.provider)
        except SetupError:
            return False
        return True

    def complete(
        self,
        messages: list[Message],
        model: str = "",
        max_tokens: int = 2048,
        temperature: float = 0,
        json_mode: bool = False,
        effort: str = "low",
        keys: Mapping[str, str] | None = None,
    ) -> Completion:
        """Answer a conversation. `effort` is for Claude, which has no temperature setting."""
        name, spec = self.find(model)
        if spec.provider == ANTHROPIC:
            return self._retry(lambda: self._ask_claude(spec.api_name or name, messages, max_tokens, effort))

        provider = PROVIDERS[spec.provider]
        payload: dict[str, Any] = {
            "model": spec.api_name or name,
            "messages": messages,
            provider.limit_field: max_tokens,
            **spec.options,
        }
        if provider.has_temperature:
            payload["temperature"] = temperature
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        def ask() -> Completion:
            data = self._post(spec.provider, "/chat/completions", keys, json=payload)
            try:
                choice = data["choices"][0]
                return Completion(choice["message"].get("content") or "", choice.get("finish_reason") or "stop")
            except (KeyError, IndexError, TypeError, AttributeError):
                raise ModelError(f"{spec.provider} sent a reply without an answer.", 502) from None

        return self._retry(ask)

    def transcribe(
        self,
        audio: bytes,
        filename: str,
        content_type: str,
        model: str = "",
        language: str = "",
        keys: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Turn audio into text, with the per-segment scores the app uses to drop silence."""
        name, spec = self.find(model, "transcription")
        form = {"model": spec.api_name or name, "response_format": "verbose_json", "temperature": "0"}
        if language:
            form["language"] = language
        files = {"file": (filename, audio, content_type)}
        return self._retry(
            lambda: self._post(spec.provider, "/audio/transcriptions", keys, data=form, files=files)
        )

    def json_model(self, model: str = "") -> "BoundModel":
        """One model as the checker needs it: JSON answers, saved on disk if there is a cache."""
        name, _ = self.find(model)
        return BoundModel(self, name, self._cache_dir)

    def _base_url(self, provider: str) -> str:
        return (self._env.get(f"{provider.upper()}_BASE_URL") or PROVIDERS[provider].base_url).rstrip("/")

    def _key(self, provider: str, keys: Mapping[str, str] | None = None) -> str:
        name = f"{provider.upper()}_API_KEY"
        key = (keys or {}).get(provider) or self._env.get(name)
        if not key:
            raise SetupError(f"No key for {provider}. Put {name}=... in backend/.env and restart the backend.", 401)
        return key

    def _post(self, provider: str, path: str, keys: Mapping[str, str] | None, **body: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._key(provider, keys)}"}
        try:
            response = self._http.post(self._base_url(provider) + path, headers=headers, **body)
        except httpx.TransportError as error:
            raise ModelError(f"Could not reach {provider}: {error}") from error
        if response.status_code != 200:
            raise ModelError(
                f"{provider}: {_error_text(response)}", response.status_code, _requested_wait(response)
            )
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ModelError(f"{provider} sent an unreadable reply.", 502)
        return data

    def _claude_client(self) -> Any:
        if self._claude is None:
            try:
                # Finds ANTHROPIC_API_KEY or an `ant auth login` sign-in. Retries happen in _retry.
                client = anthropic.Anthropic(max_retries=0, timeout=60)
            except anthropic.AnthropicError as error:
                raise SetupError(f"Could not set up Claude: {error}", 401) from error
            if not (client.api_key or client.auth_token or client.credentials):
                raise SetupError(
                    "No key for anthropic. Put ANTHROPIC_API_KEY=... in backend/.env and restart the backend.", 401
                )
            self._claude = client
        return self._claude

    def _ask_claude(self, name: str, messages: list[Message], max_tokens: int, effort: str) -> Completion:
        client = self._claude_client()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        try:
            response = client.messages.create(
                model=name,
                max_tokens=max_tokens + CLAUDE_THINKING_ROOM,
                messages=[m for m in messages if m["role"] != "system"],
                output_config={"effort": effort},
                **({"system": system} if system else {}),
            )
        except anthropic.APIStatusError as error:
            raise ModelError(
                f"anthropic: {error.message}", error.status_code, _requested_wait(error.response)
            ) from error
        except anthropic.APIConnectionError as error:
            raise ModelError(f"Could not reach anthropic: {error}") from error
        if response.stop_reason == "refusal":
            raise ModelError(f"{name} declined to answer this request.", 422)
        text = "".join(block.text for block in response.content if block.type == "text")
        return Completion(text, "length" if response.stop_reason == "max_tokens" else "stop")

    def _retry(self, call: Callable[[], Any]) -> Any:
        for attempt in range(1, self._attempts + 1):
            try:
                return call()
            except ModelError as error:
                # Groq answers 400 json_validate_failed when the model writes bad JSON.
                if not error.temporary and "json_validate_failed" not in str(error):
                    raise
                wait = error.retry_after if error.retry_after is not None else 2.0 ** (attempt - 1)
                if attempt == self._attempts:
                    raise
                if wait > self._max_wait:
                    raise QuotaError(
                        f"Limit reached, retry in {wait:.0f}s. {error}", error.status, error.retry_after
                    ) from error
                self._sleep(wait)
        raise AssertionError("attempts must be at least 1")


@dataclass(frozen=True)
class BoundModel:
    """A single model that answers in JSON."""

    models: Models
    name: str
    cache_dir: Path | None = None

    def complete_json(self, system: str, user: str) -> dict[str, Any]:
        cache_file = self._cache_file(system, user)
        if cache_file and cache_file.exists():
            return json.loads(cache_file.read_text(encoding="utf-8"))

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for _ in range(JSON_ATTEMPTS):
            completion = self.models.complete(messages, self.name, json_mode=True, effort="medium")
            reply = _read_json(completion.text)
            if reply is not None:
                break
        else:
            raise ModelError(f"{self.name} did not reply with JSON in {JSON_ATTEMPTS} tries.")

        if cache_file:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            partial = cache_file.with_suffix(".tmp")
            partial.write_text(json.dumps(reply), encoding="utf-8")
            partial.replace(cache_file)
        return reply

    def _cache_file(self, system: str, user: str) -> Path | None:
        if not self.cache_dir:
            return None
        _, spec = self.models.find(self.name)
        url = "" if spec.provider == ANTHROPIC else self.models._base_url(spec.provider)
        key = json.dumps([url, self.name, dict(spec.options), system, user], sort_keys=True).encode()
        return self.cache_dir / f"{hashlib.sha256(key).hexdigest()}.json"


def _read_json(text: str) -> dict[str, Any] | None:
    """Read a JSON object, also when the model wrapped it in a code block or a sentence."""
    start, end = text.find("{"), text.rfind("}")
    try:
        reply = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return reply if isinstance(reply, dict) else None


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        message = error["message"] if isinstance(error, dict) else error
        code = error.get("code") if isinstance(error, dict) else None
        return f"{message} ({code})" if code else str(message)
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code} {response.text[:300]}".strip()


def _requested_wait(response: Any) -> float | None:
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        pass
    match = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)(ms|s))?", response.text)
    if not match or not any(match.group(1, 2, 3)):
        return None
    hours, minutes, amount, unit = match.groups()
    seconds = float(amount or 0) / (1000 if unit == "ms" else 1)
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + seconds
