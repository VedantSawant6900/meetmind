import { describe, expect, it } from "vitest";
import { getTranscriptFilterReason } from "./transcript-filter";

describe("transcript-filter", () => {
  it("drops duplicate transcript lines", () => {
    const reason = getTranscriptFilterReason(
      "We need legal approval before Friday launch.",
      [
        {
          id: 1,
          time: "10:00:00",
          text: "We need legal approval before Friday launch.",
          startedAt: "2026-04-23T10:00:00.000Z",
          endedAt: "2026-04-23T10:00:05.000Z",
        },
      ],
    );

    expect(reason).toBe("duplicate");
  });

  it("drops subtitle artifacts when the confidence signal is weak", () => {
    const reason = getTranscriptFilterReason(
      "Subtitles by DimaTorzok",
      [],
      {
        audioStats: {
          audioType: "audio/webm",
          audioSize: 4096,
          durationMs: 2_000,
          speechSamples: 0,
          totalSamples: 10,
          maxRms: 0.01,
        },
        quality: {
          noSpeechProbability: 0.8,
          avgLogprob: -1.4,
          maxCompressionRatio: 0.2,
        },
      },
    );

    expect(reason).toBe("subtitle_artifact_weak_signal");
  });

  it("drops very short low-confidence fragments", () => {
    const reason = getTranscriptFilterReason(
      "yeah",
      [],
      {
        audioStats: {
          audioType: "audio/webm",
          audioSize: 3000,
          durationMs: 1500,
          speechSamples: 1,
          totalSamples: 10,
          maxRms: 0.02,
        },
        quality: {
          noSpeechProbability: 0.2,
          avgLogprob: -1.1,
          maxCompressionRatio: 0.2,
        },
      },
    );

    expect(reason).toBe("low_information_weak_signal");
  });

  it("drops silent hallucinations like a lone word when no-speech confidence is high", () => {
    const reason = getTranscriptFilterReason(
      "you",
      [],
      {
        audioStats: {
          audioType: "audio/wav",
          audioSize: 32_000,
          durationMs: 1_000,
          speechSamples: 0,
          totalSamples: 12,
          maxRms: 0.01,
        },
        quality: {
          noSpeechProbability: 0.7,
          avgLogprob: -0.7,
          maxCompressionRatio: 0.27,
        },
      },
    );

    expect(reason).toBe("low_information_weak_signal");
  });

  const clearAudio = {
    audioStats: {
      audioType: "audio/webm",
      audioSize: 90_000,
      durationMs: 30_000,
      speechSamples: 100,
      totalSamples: 140,
      maxRms: 0.2,
    },
    quality: { noSpeechProbability: 0.01, avgLogprob: -0.2, maxCompressionRatio: 1.2 },
  };
  const lineOf = (text: string) => [{ id: 1, time: "", text, startedAt: "", endedAt: "" }];

  it.each([
    ["Hindi", "हमें शुक्रवार से पहले चेकआउट की समस्या ठीक करनी है"],
    ["Chinese", "我们需要在星期五之前解决结账问题"],
    ["Arabic", "نحتاج إلى إصلاح المشكلة قبل يوم الجمعة"],
  ])("keeps clear %s speech", (_language, text) => {
    expect(getTranscriptFilterReason(text, [], clearAudio)).toBeNull();
    expect(getTranscriptFilterReason(text, lineOf(text), clearAudio)).toBe("duplicate");
  });

  it("keeps clear short replies that echo the previous line", () => {
    expect(getTranscriptFilterReason("Yes", lineOf("I think yes"), clearAudio)).toBeNull();
    expect(getTranscriptFilterReason("Yes", lineOf("Yes"), clearAudio)).toBeNull();
  });

  it("keeps new speech that ends with an earlier phrase", () => {
    expect(
      getTranscriptFilterReason("Legal is done so we can ship on Friday", lineOf("ship on Friday"), clearAudio),
    ).toBeNull();
  });

  it("still drops a repeated tail of the previous line", () => {
    expect(
      getTranscriptFilterReason("we can ship on Friday", lineOf("Legal is done so we can ship on Friday"), clearAudio),
    ).toBe("duplicate");
  });
});
