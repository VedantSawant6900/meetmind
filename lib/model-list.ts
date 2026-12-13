import type { ModelKind, ModelList } from "./client-types";

export const BACKEND_OFFLINE_MESSAGE = "The Python backend is not running. Start it, then try again.";

// Why a model cannot be used yet, or null. An empty name means the backend's default.
export function getModelProblem(
  list: ModelList | "offline" | null,
  name: string,
  kind: ModelKind,
  hasGroqKey: boolean,
) {
  if (list === "offline") {
    return BACKEND_OFFLINE_MESSAGE;
  }

  const wanted = name.trim() || list?.defaults[kind];
  const model = list?.models.find((item) => item.name === wanted && item.kind === kind);

  // The backend checks names it does not list, such as "openrouter:...".
  if (!model || model.ready || (model.provider === "groq" && hasGroqKey)) {
    return null;
  }

  return model.provider === "groq"
    ? `Add a Groq key in Settings or in backend/.env to use ${model.name}.`
    : `Add ${model.provider.toUpperCase()}_API_KEY to backend/.env to use ${model.name}.`;
}
