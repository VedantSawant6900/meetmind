const DEFAULT_MAX_RETRIES = 3;
const MIN_RETRY_DELAY_MS = 250;
const MAX_RETRY_DELAY_MS = 5_000;
const RETRYABLE_STATUSES = new Set([429, 500, 502, 503, 504]);

const BACKEND_URL = process.env.MEETMIND_BACKEND_URL?.trim() || "http://127.0.0.1:8000";

// Every AI call goes to the Python backend, which picks the provider from the model name.
export function modelApiUrl(path: string) {
  return `${BACKEND_URL.replace(/\/+$/, "")}/v1${path}`;
}

// A Groq key pasted in Settings, or set for the Next.js server, is passed on. All other keys live in backend/.env.
export function groqKeyHeaders(request: Request): Record<string, string> {
  const key = request.headers.get("x-groq-api-key")?.trim() || process.env.GROQ_API_KEY?.trim();
  return key ? { "x-groq-api-key": key } : {};
}

export function getModelError(body: string) {
  try {
    const parsed = JSON.parse(body) as { error?: { message?: string } };
    return parsed.error?.message ?? body;
  } catch {
    return body;
  }
}

type ModelRetryOptions = {
  maxRetries?: number;
};

export type ModelFetchResult = {
  response: Response;
  body: string;
  retryCount: number;
  totalRetryDelayMs: number;
};

function sleep(delayMs: number) {
  return new Promise<void>((resolve) => setTimeout(resolve, delayMs));
}

function clampDelay(delayMs: number) {
  return Math.min(MAX_RETRY_DELAY_MS, Math.max(MIN_RETRY_DELAY_MS, Math.round(delayMs)));
}

function getRetryAfterHeaderDelayMs(response: Response) {
  const retryAfter = response.headers.get("retry-after");

  if (!retryAfter) {
    return null;
  }

  const numericSeconds = Number(retryAfter);

  if (Number.isFinite(numericSeconds)) {
    return numericSeconds * 1000;
  }

  const retryAt = Date.parse(retryAfter);

  if (Number.isFinite(retryAt)) {
    return retryAt - Date.now();
  }

  return null;
}

function getBodyHintDelayMs(body: string) {
  const msMatch = body.match(/try again in\s+(\d+(?:\.\d+)?)\s*ms/i);

  if (msMatch?.[1]) {
    return Number(msMatch[1]);
  }

  const secondsMatch = body.match(/try again in\s+(\d+(?:\.\d+)?)\s*s(?:econds?)?/i);

  if (secondsMatch?.[1]) {
    return Number(secondsMatch[1]) * 1000;
  }

  return null;
}

function getRetryDelayMs(response: Response, body: string, attempt: number) {
  const explicitDelay = getRetryAfterHeaderDelayMs(response) ?? getBodyHintDelayMs(body);

  if (typeof explicitDelay === "number" && Number.isFinite(explicitDelay)) {
    return clampDelay(explicitDelay + 100);
  }

  return clampDelay(500 * 2 ** attempt);
}

export async function fetchModelWithRetry(
  url: string,
  init: RequestInit,
  options: ModelRetryOptions = {},
): Promise<ModelFetchResult> {
  const maxRetries = options.maxRetries ?? DEFAULT_MAX_RETRIES;
  let retryCount = 0;
  let totalRetryDelayMs = 0;

  for (let attempt = 0; ; attempt += 1) {
    let response: Response;
    let body: string;

    try {
      response = await fetch(url, init);
      body = await response.text();
    } catch (error) {
      if (attempt >= maxRetries) {
        throw error;
      }

      const networkRetryDelayMs = clampDelay(500 * 2 ** attempt);

      retryCount += 1;
      totalRetryDelayMs += networkRetryDelayMs;
      await sleep(networkRetryDelayMs);
      continue;
    }

    if (!RETRYABLE_STATUSES.has(response.status) || attempt >= maxRetries) {
      return {
        response,
        body,
        retryCount,
        totalRetryDelayMs,
      };
    }

    const retryDelayMs = getRetryDelayMs(response, body, attempt);

    retryCount += 1;
    totalRetryDelayMs += retryDelayMs;
    await sleep(retryDelayMs);
  }
}
