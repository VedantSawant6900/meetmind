import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchModelWithRetry } from "./model-api";

describe("fetchModelWithRetry", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it.each([
    ["a rate limit", () => Promise.resolve(new Response("busy", { status: 429 }))],
    ["a server error", () => Promise.resolve(new Response("down", { status: 503 }))],
    ["a network failure", () => Promise.reject(new TypeError("fetch failed"))],
  ])("recovers after %s", async (_name, failure) => {
    fetchMock.mockImplementationOnce(failure).mockResolvedValueOnce(new Response("ok"));

    const pending = fetchModelWithRetry("https://example.test", {});
    await vi.runAllTimersAsync();

    await expect(pending).resolves.toMatchObject({ body: "ok", retryCount: 1 });
  });

  it("does not retry a rejected key", async () => {
    fetchMock.mockResolvedValue(new Response("bad key", { status: 401 }));

    await expect(fetchModelWithRetry("https://example.test", {})).resolves.toMatchObject({ retryCount: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("throws once network retries run out", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    const assertion = expect(fetchModelWithRetry("https://example.test", {}, { maxRetries: 1 })).rejects.toThrow("fetch failed");
    await vi.runAllTimersAsync();
    await assertion;
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
