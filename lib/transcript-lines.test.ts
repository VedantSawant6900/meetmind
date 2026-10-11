import { describe, expect, it } from "vitest";
import { canRetryTranscription, getLinesBefore, insertTranscriptLine } from "./transcript-lines";

const line = (id: number, second: number) => ({
  id,
  time: "",
  text: `line ${id}`,
  startedAt: `2026-01-01T10:00:${String(second).padStart(2, "0")}.000Z`,
  endedAt: "",
});

describe("transcript-lines", () => {
  it("places recovered audio by when it was spoken", () => {
    const lines = [line(1, 0), line(2, 40)];

    expect(insertTranscriptLine(lines, line(3, 20)).map((item) => item.id)).toEqual([1, 3, 2]);
    expect(insertTranscriptLine(lines, line(4, 50)).map((item) => item.id)).toEqual([1, 2, 4]);
    expect(getLinesBefore(lines, line(3, 20).startedAt).map((item) => item.id)).toEqual([1]);
  });

  it("keeps audio for temporary failures and fixable keys, not for rejected audio", () => {
    expect([null, 401, 429, 500, 503].map(canRetryTranscription)).toEqual([true, true, true, true, true]);
    expect([400, 413].map(canRetryTranscription)).toEqual([false, false]);
  });
});
