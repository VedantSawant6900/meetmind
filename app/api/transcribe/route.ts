import { writeErrorLog, writeLog } from "../../../lib/server-logger";
import {
  fetchModelWithRetry,
  getModelError,
  groqKeyHeaders,
  modelApiUrl,
  type ModelFetchResult,
} from "../../../lib/model-api";
import { BACKEND_OFFLINE_MESSAGE } from "../../../lib/model-list";

export const runtime = "nodejs";

const TRANSCRIPTION_MAX_RETRIES = 2;

type GroqTranscriptionResponse = {
  text?: string;
  segments?: Array<{
    avg_logprob?: number;
    compression_ratio?: number;
    no_speech_prob?: number;
    text?: string;
  }>;
  error?: {
    message?: string;
  };
};

function getQualityMetrics(transcription: GroqTranscriptionResponse) {
  const segments = transcription.segments ?? [];
  const numericSegments = segments.filter((segment) => typeof segment.no_speech_prob === "number");
  const noSpeechProbability =
    numericSegments.length > 0
      ? Math.max(...numericSegments.map((segment) => segment.no_speech_prob ?? 0))
      : null;
  const avgLogprobValues = segments
    .map((segment) => segment.avg_logprob)
    .filter((value): value is number => typeof value === "number");
  const compressionRatioValues = segments
    .map((segment) => segment.compression_ratio)
    .filter((value): value is number => typeof value === "number");

  return {
    segmentCount: segments.length,
    noSpeechProbability,
    avgLogprob:
      avgLogprobValues.length > 0
        ? avgLogprobValues.reduce((sum, value) => sum + value, 0) / avgLogprobValues.length
        : null,
    maxCompressionRatio:
      compressionRatioValues.length > 0 ? Math.max(...compressionRatioValues) : null,
  };
}

function jsonError(message: string, status: number) {
  return Response.json({ error: message }, { status });
}

function getRequestedLanguage(value: FormDataEntryValue | null) {
  if (typeof value !== "string" || !value.trim()) {
    return null;
  }

  return value.trim();
}

export async function POST(request: Request) {
  const requestedAt = new Date();
  let incomingForm: FormData;

  try {
    incomingForm = await request.formData();
  } catch {
    await writeErrorLog({
      event: "transcription_rejected",
      reason: "invalid_form_data",
      requestedAt: requestedAt.toISOString(),
    });
    return jsonError("Expected multipart form data with an audio file.", 400);
  }

  const audio = incomingForm.get("audio");
  const model = incomingForm.get("model");
  const language = incomingForm.get("language");
  const requestedModel = typeof model === "string" ? model.trim() : "";
  const requestedLanguage = getRequestedLanguage(language);

  if (!(audio instanceof File)) {
    await writeErrorLog({
      event: "transcription_rejected",
      reason: "missing_audio_file",
      requestedAt: requestedAt.toISOString(),
      model: requestedModel,
    });
    return jsonError("Missing audio file.", 400);
  }

  if (audio.size === 0) {
    await writeErrorLog({
      event: "transcription_rejected",
      reason: "empty_audio_file",
      requestedAt: requestedAt.toISOString(),
      model: requestedModel,
      audio: {
        name: audio.name || "meeting-chunk",
        type: audio.type || "unknown",
        size: audio.size,
      },
    });
    return jsonError("Audio file is empty.", 400);
  }

  const audioLog = {
    name: audio.name || "meeting-chunk",
    type: audio.type || "unknown",
    size: audio.size,
  };

  await writeLog("audio", {
    event: "audio_chunk_received",
    requestedAt: requestedAt.toISOString(),
    model: requestedModel,
    language: requestedLanguage,
    audio: audioLog,
  });

  const groqForm = new FormData();
  groqForm.append("file", audio, audio.name || "meeting-chunk.webm");
  groqForm.append("model", requestedModel);
  if (requestedLanguage) {
    groqForm.append("language", requestedLanguage);
  }

  await writeLog("groq", {
    event: "groq_transcription_request_started",
    requestedAt: requestedAt.toISOString(),
    model: requestedModel,
    language: requestedLanguage,
    audio: audioLog,
  });

  let groqResult: ModelFetchResult;

  try {
    groqResult = await fetchModelWithRetry(
      modelApiUrl("/audio/transcriptions"),
      {
        method: "POST",
        headers: groqKeyHeaders(request),
        body: groqForm,
      },
      { maxRetries: TRANSCRIPTION_MAX_RETRIES },
    );
  } catch (error) {
    await writeErrorLog({
      event: "transcription_failed",
      requestedAt: requestedAt.toISOString(),
      completedAt: new Date().toISOString(),
      model: requestedModel,
      language: requestedLanguage,
      audio: audioLog,
      error: error instanceof Error ? error.message : "Model request failed.",
    });
    return jsonError(BACKEND_OFFLINE_MESSAGE, 503);
  }

  const groqResponse = groqResult.response;
  const responseBody = groqResult.body;
  const completedAt = new Date();
  const durationMs = completedAt.getTime() - requestedAt.getTime();

  if (!groqResponse.ok) {
    const details = `${audio.name || "meeting-chunk"} (${audio.type || "unknown type"}, ${audio.size} bytes)`;
    const error = getModelError(responseBody);

    await writeLog("groq", {
      event: "groq_transcription_request_failed",
      requestedAt: requestedAt.toISOString(),
      completedAt: completedAt.toISOString(),
      durationMs,
      model: requestedModel,
      language: requestedLanguage,
      status: groqResponse.status,
      audio: audioLog,
    });

    await writeErrorLog({
      event: "transcription_failed",
      requestedAt: requestedAt.toISOString(),
      completedAt: completedAt.toISOString(),
      durationMs,
      model: requestedModel,
      language: requestedLanguage,
      status: groqResponse.status,
      audio: audioLog,
      error,
    });

    return jsonError(`${error} Received ${details}.`, groqResponse.status);
  }

  let transcription: GroqTranscriptionResponse;

  try {
    transcription = JSON.parse(responseBody) as GroqTranscriptionResponse;
  } catch {
    await writeErrorLog({
      event: "transcription_parse_failed",
      requestedAt: requestedAt.toISOString(),
      completedAt: completedAt.toISOString(),
      model: requestedModel,
      responseLength: responseBody.length,
    });
    return jsonError("The model returned an unreadable transcription.", 502);
  }

  const text = transcription.text?.trim() ?? "";
  const quality = getQualityMetrics(transcription);

  await writeLog("groq", {
    event: "groq_transcription_request_completed",
    requestedAt: requestedAt.toISOString(),
    completedAt: completedAt.toISOString(),
    durationMs,
    model: requestedModel,
    language: requestedLanguage,
    status: groqResponse.status,
    audio: audioLog,
    textLength: text.length,
    quality,
  });

  await writeLog("transcription", {
    event: "transcription_completed",
    requestedAt: requestedAt.toISOString(),
    completedAt: completedAt.toISOString(),
    durationMs,
    model: requestedModel,
    language: requestedLanguage,
    status: groqResponse.status,
    audio: audioLog,
    textLength: text.length,
    text,
    quality,
  });

  return Response.json({ text, quality });
}
