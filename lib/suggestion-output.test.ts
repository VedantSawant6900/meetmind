import { describe, expect, it } from "vitest";
import { parseSuggestions } from "./suggestion-output";
import { buildSuggestionPlan } from "./suggestion-strategy";

const plan = buildSuggestionPlan({
  mode: "decision",
  explicitQuestions: ["[10:02:00] Who owns launch readiness?"],
  likelyOpenQuestions: [],
  decisions: ["[10:01:15] We need to decide whether the launch stays on Friday."],
  blockers: ["[10:01:40] Legal review is still blocking the release."],
  actionItems: ["[10:02:20] We need an owner for final launch approval."],
  verificationCandidates: ["[10:02:35] The team said Friday is still feasible."],
  clarificationTerms: [],
  uncertaintyPhrases: ["not sure"],
});

describe("parseSuggestions", () => {
  it("accepts valid JSON and normalizes known type aliases", () => {
    const result = parseSuggestions(
      JSON.stringify({
        suggestions: [
          { type: "question", text: "Ask who owns final launch readiness before Friday." },
          { type: "talking", text: "Say legal review is the blocker and ask for a concrete unblock date." },
          { type: "fact-check", text: "Verify whether Friday is still feasible given the pending legal review." },
        ],
      }),
      plan,
    );

    expect(result).toEqual([
      { type: "question", text: "Ask who owns final launch readiness before Friday." },
      { type: "talking", text: "Say legal review is the blocker and ask for a concrete unblock date." },
      { type: "fact", text: "Verify whether Friday is still feasible given the pending legal review." },
    ]);
  });

  it("rejects generic suggestions", () => {
    expect(() =>
      parseSuggestions(
        JSON.stringify({
          suggestions: [
            { type: "question", text: "Discuss timeline" },
            { type: "talking", text: "Review next steps" },
            { type: "fact", text: "Ask for clarification" },
          ],
        }),
        plan,
      ),
    ).toThrow(/too generic/i);
  });

  it("rejects outputs that miss required meeting-state types", () => {
    expect(() =>
      parseSuggestions(
        JSON.stringify({
          suggestions: [
            { type: "talking", text: "Say launch ownership still needs to be assigned before legal sign-off." },
            { type: "answer", text: "The most likely answer is that launch is blocked until legal approves." },
            { type: "fact", text: "Verify whether Friday is still realistic given the current blocker." },
          ],
        }),
        plan,
      ),
    ).toThrow(/missing required suggestion types/i);
  });

  it("rejects near-duplicate suggestion angles", () => {
    expect(() =>
      parseSuggestions(
        JSON.stringify({
          suggestions: [
            { type: "question", text: "Ask who owns launch readiness before Friday." },
            { type: "talking", text: "Say the team still needs an owner for launch readiness before Friday." },
            { type: "fact", text: "Verify whether Friday is still feasible given legal review." },
          ],
        }),
        plan,
      ),
    ).toThrow(/too similar/i);
  });

  const toJson = (cards: Array<[string, string]>) =>
    JSON.stringify({ suggestions: cards.map(([type, text]) => ({ type, text })) });

  it("accepts different cards about the same topic", () => {
    const cards: Array<[string, string]> = [
      ["question", "Who owns fixing the checkout API latency before Friday's launch?"],
      ["talking", "Propose delaying Friday's launch until checkout API latency drops below 200ms."],
      ["fact", "Verify that Redis caching really cut checkout API latency by 40%."],
    ];

    expect(parseSuggestions(toJson(cards), plan)).toHaveLength(3);
  });

  it.each([
    ["Hindi", ["शुक्रवार से पहले इसे कौन ठीक करेगा?", "पहले दस प्रतिशत ग्राहकों को भेजें", "रेडिस के दावे की पुष्टि करें"]],
    ["Chinese", ["谁负责在星期五之前修复这个问题？", "建议先向少数客户发布", "核实缓存降低延迟的说法"]],
  ])("accepts %s suggestions", (_language, [question, talking, fact]) => {
    expect(
      parseSuggestions(toJson([["question", question], ["talking", talking], ["fact", fact]]), plan),
    ).toHaveLength(3);
  });

  it("lenient mode keeps usable cards but still rejects generic ones", () => {
    const usable = toJson([
      ["talking", "Say launch ownership still needs to be assigned before sign-off."],
      ["answer", "Launch is most likely blocked until legal approves."],
      ["fact", "Verify whether Friday is still realistic."],
    ]);
    const generic = toJson([["question", "Discuss timeline"], ["talking", "Review next steps"], ["fact", "Follow up"]]);

    expect(() => parseSuggestions(usable, plan)).toThrow(/missing required/i);
    expect(parseSuggestions(usable, plan, { lenient: true })).toHaveLength(3);
    expect(() => parseSuggestions(generic, plan, { lenient: true })).toThrow(/too generic/i);
  });
});
