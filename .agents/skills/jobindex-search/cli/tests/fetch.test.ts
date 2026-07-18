import { afterEach, describe, expect, test } from "bun:test";
import { htmlFetch } from "../src/helpers";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

describe("htmlFetch", () => {
  test("surfaces the underlying cause when the host is unreachable", async () => {
    globalThis.fetch = (async () => {
      throw new TypeError("fetch failed", {
        cause: new Error("getaddrinfo ENOTFOUND www.jobindex.dk"),
      });
    }) as unknown as typeof fetch;

    await expect(htmlFetch("https://www.jobindex.dk/jobsoegning")).rejects.toThrow(
      /could not reach www\.jobindex\.dk.*ENOTFOUND/,
    );
  });
});
