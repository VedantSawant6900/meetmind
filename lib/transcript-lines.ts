import type { TranscriptLine } from "./client-types";

// The audio itself was rejected, so sending it again cannot succeed.
const PERMANENT_TRANSCRIPTION_FAILURES = new Set([400, 413, 415, 422]);

export function canRetryTranscription(status: number | null) {
  return status === null || !PERMANENT_TRANSCRIPTION_FAILURES.has(status);
}

export function getLinesBefore(lines: TranscriptLine[], startedAt: string) {
  return lines.filter((line) => line.startedAt <= startedAt);
}

// Recovered audio can arrive late, so place each line by when it was spoken.
export function insertTranscriptLine(lines: TranscriptLine[], line: TranscriptLine) {
  const position = getLinesBefore(lines, line.startedAt).length;
  return [...lines.slice(0, position), line, ...lines.slice(position)];
}
