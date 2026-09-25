// Scripts written without spaces between words need a segmenter to be split.
const UNSPACED_SCRIPT_PATTERN = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}]/u;

let segmenter: Intl.Segmenter | null = null;

export function normalizeWords(text: string) {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function isUnspacedScript(text: string) {
  return UNSPACED_SCRIPT_PATTERN.test(text);
}

export function splitWords(text: string) {
  const tokens = normalizeWords(text).split(" ").filter(Boolean);

  if (!isUnspacedScript(text) || typeof Intl.Segmenter === "undefined") {
    return tokens;
  }

  segmenter ??= new Intl.Segmenter(undefined, { granularity: "word" });
  const wordSegmenter = segmenter;

  return tokens.flatMap((token) =>
    isUnspacedScript(token) ? Array.from(wordSegmenter.segment(token), (part) => part.segment) : [token],
  );
}
