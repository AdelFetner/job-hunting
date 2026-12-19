/** The server's rule for the `window` cell (`controlOf_` in apps-script/Code.gs): two clock times, the first earlier. */
const WINDOW = /^\s*(\d{1,2}):(\d{2})\D+(\d{1,2}):(\d{2})\s*$/;

/**
 * The hours of the `window` cell as the page says them ("09:00 to 20:00"), or null when the server cannot read the cell
 * either: then it refuses every send (`outside_window`).
 */
export function windowHours(window: string): string | null {
  const match = WINDOW.exec(window);
  if (match === null) return null;
  const [, fromHour, fromMinute, toHour, toMinute] = match;
  if (Number(fromHour) > 24 || Number(toHour) > 24 || Number(fromMinute) >= 60 || Number(toMinute) >= 60) return null;
  if (Number(fromHour) * 60 + Number(fromMinute) >= Number(toHour) * 60 + Number(toMinute)) return null;
  return `${fromHour.padStart(2, "0")}:${fromMinute} to ${toHour.padStart(2, "0")}:${toMinute}`;
}
