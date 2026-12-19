import { appendFileSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { parseJsonl, readJsonlFile, tailFromOffset } from "./jsonl";

let dir = "";
beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "dashboard-jsonl-"));
});
afterEach(() => {
  rmSync(dir, { recursive: true, force: true });
});

describe("parseJsonl", () => {
  it("keeps good rows and counts the corrupt line and the unfinished last line as skipped", () => {
    const out = parseJsonl('{"a":1}\n\nnot json\n{"b":2}\n{"c"');
    expect(out.rows).toEqual([{ a: 1 }, { b: 2 }]);
    expect(out.skipped).toBe(2);
  });

  it("is empty and clean for empty text and for blank lines only", () => {
    expect(parseJsonl("")).toEqual({ rows: [], skipped: 0 });
    expect(parseJsonl("\n  \n\n")).toEqual({ rows: [], skipped: 0 });
  });

  it("reads Windows line endings", () => {
    expect(parseJsonl('{"a":1}\r\n{"b":2}\r\n')).toEqual({ rows: [{ a: 1 }, { b: 2 }], skipped: 0 });
  });

  it("does not take a last line without a newline as a row, even when it parses", () => {
    expect(parseJsonl('{"a":1}\n{"b":2}')).toEqual({ rows: [{ a: 1 }], skipped: 1 });
  });
});

describe("readJsonlFile", () => {
  it("returns an empty result for a missing file", () => {
    expect(readJsonlFile(join(dir, "missing.jsonl"))).toEqual({ rows: [], skipped: 0 });
  });

  it("reads a file, counting the corrupt lines", () => {
    const file = join(dir, "log.jsonl");
    writeFileSync(file, '{"a":"é"}\nnot json\n{"b":2}\n', "utf8");
    expect(readJsonlFile(file)).toEqual({ rows: [{ a: "é" }, { b: 2 }], skipped: 1 });
  });

  it("returns an empty result when the file cannot be read", () => {
    expect(readJsonlFile(dir)).toEqual({ rows: [], skipped: 0 });
  });
});

describe("tailFromOffset", () => {
  it("returns the complete lines, leaves an unfinished line for the next call and then returns it", () => {
    const file = join(dir, "log.jsonl");
    writeFileSync(file, '{"n":1}\n{"n":2}\n{"n":', "utf8");
    const first = tailFromOffset(file, 0);
    expect(first.lines).toEqual(['{"n":1}', '{"n":2}']);
    expect(first.offset).toBe(Buffer.byteLength('{"n":1}\n{"n":2}\n'));

    expect(tailFromOffset(file, first.offset)).toEqual({ lines: [], offset: first.offset });

    appendFileSync(file, "3}\n", "utf8");
    const second = tailFromOffset(file, first.offset);
    expect(second.lines).toEqual(['{"n":3}']);
    expect(second.offset).toBe(Buffer.byteLength('{"n":1}\n{"n":2}\n{"n":3}\n'));
  });

  it("counts the offset in bytes, not characters", () => {
    const file = join(dir, "log.jsonl");
    writeFileSync(file, '{"t":"canción"}\n{"t":"año"}\n', "utf8");
    const first = tailFromOffset(file, 0);
    expect(first.lines).toEqual(['{"t":"canción"}', '{"t":"año"}']);
    expect(first.offset).toBe(Buffer.byteLength('{"t":"canción"}\n{"t":"año"}\n'));
    appendFileSync(file, '{"t":"ñ"}\n', "utf8");
    expect(tailFromOffset(file, first.offset).lines).toEqual(['{"t":"ñ"}']);
  });

  it("drops blank lines and the carriage return of Windows line endings, and still moves the offset", () => {
    const file = join(dir, "log.jsonl");
    writeFileSync(file, '{"n":1}\r\n\r\n{"n":2}\r\n', "utf8");
    const out = tailFromOffset(file, 0);
    expect(out.lines).toEqual(['{"n":1}', '{"n":2}']);
    expect(out.offset).toBe(Buffer.byteLength('{"n":1}\r\n\r\n{"n":2}\r\n'));
  });

  it("starts again from the beginning when the file is shorter than the offset", () => {
    const file = join(dir, "log.jsonl");
    writeFileSync(file, '{"n":1}\n', "utf8");
    const out = tailFromOffset(file, 500);
    expect(out.lines).toEqual(['{"n":1}']);
    expect(out.offset).toBe(Buffer.byteLength('{"n":1}\n'));
  });

  it("returns nothing for a missing file", () => {
    expect(tailFromOffset(join(dir, "missing.jsonl"), 0)).toEqual({ lines: [], offset: 0 });
  });
});
