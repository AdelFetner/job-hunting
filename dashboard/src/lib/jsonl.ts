import "server-only";
import { closeSync, fstatSync, openSync, readFileSync, readSync } from "node:fs";

export interface JsonlResult {
  rows: unknown[];
  skipped: number;
}

/**
 * A line exists once its newline is written. Text after the last newline is a line the writer is still
 * appending, so it is never a row: it counts as skipped. Blank lines are not rows and not skipped.
 */
export function parseJsonl(text: string): JsonlResult {
  const lines = text.split("\n");
  const unfinished = lines.pop() ?? "";
  let skipped = unfinished.trim() === "" ? 0 : 1;
  const rows: unknown[] = [];
  for (const line of lines) {
    if (line.trim() === "") continue;
    try {
      rows.push(JSON.parse(line));
    } catch {
      skipped += 1;
    }
  }
  return { rows, skipped };
}

/** A file that is missing or cannot be read counts as empty: the dashboard never fails on a log. */
export function readJsonlFile(path: string): JsonlResult {
  let text: string;
  try {
    text = readFileSync(path, "utf8");
  } catch {
    return { rows: [], skipped: 0 };
  }
  return parseJsonl(text);
}

function isMissing(error: unknown): boolean {
  const code = (error as NodeJS.ErrnoException | null)?.code;
  return code === "ENOENT" || code === "ENOTDIR";
}

/**
 * Complete lines written after byte `offset`, and the offset to pass next time. Only lines that end in a newline
 * are returned, so a line still being appended is picked up whole on a later call. Blank lines are dropped.
 * A file shorter than `offset` was replaced: it is read again from its start. A missing file resets the offset to 0.
 */
export function tailFromOffset(path: string, offset: number): { lines: string[]; offset: number } {
  let fd: number;
  try {
    fd = openSync(path, "r");
  } catch (error) {
    return { lines: [], offset: isMissing(error) ? 0 : offset };
  }
  try {
    const size = fstatSync(fd).size;
    const start = offset > size ? 0 : offset;
    if (size === start) return { lines: [], offset: start };
    const buffer = Buffer.alloc(size - start);
    let filled = 0;
    while (filled < buffer.length) {
      const n = readSync(fd, buffer, filled, buffer.length - filled, start + filled);
      if (n === 0) break;
      filled += n;
    }
    const last = buffer.subarray(0, filled).lastIndexOf(0x0a);
    if (last < 0) return { lines: [], offset: start };
    const lines = buffer
      .toString("utf8", 0, last)
      .split("\n")
      .map((line) => (line.endsWith("\r") ? line.slice(0, -1) : line))
      .filter((line) => line.trim() !== "");
    return { lines, offset: start + last + 1 };
  } catch {
    return { lines: [], offset };
  } finally {
    closeSync(fd);
  }
}
