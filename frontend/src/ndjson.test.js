import { describe, expect, test, vi } from "vitest";
import { NDJSONParseError, parseNDJSONStream } from "./ndjson";

const byteStream = (chunks, finalError = null) => {
  let index = 0;
  return new ReadableStream({
    pull(controller) {
      if (index < chunks.length) {
        controller.enqueue(chunks[index++]);
      } else if (finalError) {
        controller.error(finalError);
      } else {
        controller.close();
      }
    },
  });
};

describe("parseNDJSONStream", () => {
  test("handles split records and UTF-8 boundaries", async () => {
    const bytes = new TextEncoder().encode('{"text":"café"}\n{"done":true}\n');
    const accent = bytes.indexOf(0xc3);
    const events = [];
    await parseNDJSONStream(
      byteStream([bytes.slice(0, accent + 1), bytes.slice(accent + 1, 18), bytes.slice(18)]),
      async (event) => events.push(event),
      { inactivityMs: 0 },
    );
    expect(events).toEqual([{ text: "café" }, { done: true }]);
  });

  test("awaits asynchronous callbacks in order", async () => {
    const bytes = new TextEncoder().encode('{"n":1}\n{"n":2}\n');
    const order = [];
    await parseNDJSONStream(byteStream([bytes]), async ({ n }) => {
      if (n === 1) await new Promise((resolve) => setTimeout(resolve, 5));
      order.push(n);
    }, { inactivityMs: 0 });
    expect(order).toEqual([1, 2]);
  });

  test("propagates callback errors without relabeling them", async () => {
    const callbackError = new Error("callback failed");
    await expect(parseNDJSONStream(
      byteStream([new TextEncoder().encode('{"n":1}\n')]),
      vi.fn().mockRejectedValue(callbackError),
      { inactivityMs: 0 },
    )).rejects.toBe(callbackError);
  });

  test("reports a malformed final record", async () => {
    await expect(parseNDJSONStream(
      byteStream([new TextEncoder().encode('{"unfinished":')]),
      () => {},
      { inactivityMs: 0 },
    )).rejects.toBeInstanceOf(NDJSONParseError);
  });

  test("propagates stream aborts", async () => {
    const abort = new DOMException("aborted", "AbortError");
    await expect(parseNDJSONStream(byteStream([], abort), () => {}, { inactivityMs: 0 }))
      .rejects.toHaveProperty("name", "AbortError");
  });
});
