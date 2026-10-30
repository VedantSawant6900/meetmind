"""The API the Next.js app calls. It uses OpenAI's request format, whichever model answers.

Start it with `uv run uvicorn meetmind_checker.server:app --port 8000`.
"""

import math
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .models import DEFAULTS, MODELS, Message, ModelError, Models
from .settings import load_env

load_env()
app = FastAPI(title="MeetMind backend")
# The Next.js app does the retrying, so a failure must come back at once.
models = Models(attempts=1)

GroqKey = Annotated[str, Header(alias="x-groq-api-key")]


class ChatRequest(BaseModel):
    messages: list[Message]
    model: str = ""
    max_tokens: int = 2048
    temperature: float = 0


@app.exception_handler(ModelError)
def model_error(request: Request, error: ModelError) -> JSONResponse:
    headers = {} if error.retry_after is None else {"retry-after": str(math.ceil(error.retry_after))}
    return JSONResponse({"error": {"message": str(error)}}, error.status or 503, headers)


@app.get("/v1/models")
def list_models() -> dict[str, Any]:
    defaults = {kind: models.default(kind) for kind in DEFAULTS}
    names = {name: spec.kind for name, spec in MODELS.items()} | {name: kind for kind, name in defaults.items()}
    return {
        "defaults": defaults,
        "models": [
            {
                "name": name,
                "kind": kind,
                "provider": MODELS[name].provider if name in MODELS else name.partition(":")[0],
                "ready": models.is_ready(name, kind),
            }
            for name, kind in names.items()
        ],
    }


@app.post("/v1/chat/completions")
def chat(body: ChatRequest, groq_key: GroqKey = "") -> dict[str, Any]:
    reply = models.complete(
        body.messages, body.model, body.max_tokens, body.temperature, keys={"groq": groq_key}
    )
    return {"choices": [{"finish_reason": reply.finish_reason, "message": {"content": reply.text}}]}


@app.post("/v1/audio/transcriptions")
def transcribe(
    file: Annotated[UploadFile, File()],
    model: Annotated[str, Form()] = "",
    language: Annotated[str, Form()] = "",
    groq_key: GroqKey = "",
) -> dict[str, Any]:
    return models.transcribe(
        file.file.read(),
        file.filename or "meeting-chunk.webm",
        file.content_type or "audio/webm",
        model,
        language,
        {"groq": groq_key},
    )
