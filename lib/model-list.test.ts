import { describe, expect, it } from "vitest";
import type { ModelList } from "./client-types";
import { BACKEND_OFFLINE_MESSAGE, getModelProblem } from "./model-list";

const list: ModelList = {
  defaults: { text: "claude-haiku-5-5", transcription: "whisper-large-v3" },
  models: [
    { name: "claude-haiku-5-5", kind: "text", provider: "anthropic", ready: false },
    { name: "deepseek-flash", kind: "text", provider: "deepseek", ready: true },
    { name: "whisper-large-v3", kind: "transcription", provider: "groq", ready: false },
  ],
};

describe("getModelProblem", () => {
  it("names the missing key of the default model", () => {
    expect(getModelProblem(list, "", "text", true)).toContain("ANTHROPIC_API_KEY");
  });

  it("accepts a Groq key pasted in Settings", () => {
    expect(getModelProblem(list, "", "transcription", false)).toContain("Groq key");
    expect(getModelProblem(list, "", "transcription", true)).toBeNull();
  });

  it("allows ready and unlisted models", () => {
    expect(getModelProblem(list, "deepseek-flash", "text", false)).toBeNull();
    expect(getModelProblem(list, "openrouter:some/model", "text", false)).toBeNull();
  });

  it("reports a stopped backend", () => {
    expect(getModelProblem("offline", "", "text", true)).toBe(BACKEND_OFFLINE_MESSAGE);
  });
});
