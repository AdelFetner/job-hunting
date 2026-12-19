export type Tier = "top" | "high" | "mid" | "low" | "ignore" | "";
export type Level = "go" | "watch" | "stop" | "info";
export interface Job { id: string; tier: Tier; rank: string; url: string; company: string; title: string; location: string; status: string; score: string; decision: string; posted: string; notes: string }
/** A row of the `queue` tab. `row` is its row number in the tab (the header is row 1), for a link to its `decision` cell. */
export interface QueueRow { ts: string; id: string; company: string; title: string; url: string; reason: string; detail: string; options: string; decision: string; row: number }
export interface Control { enabled: boolean; capLow: number; capMid: number; perHour: number; window: string }
/** The ids (`gid`) of the `queue` and `control` tabs from the config, for links straight to them; null when not set. */
export interface SheetTabs { queue: number | null; control: number | null }
export interface RunMeta { id: string; type: string; started: string; total: number; status: "running" | "ok" | "failed" | "stopped"; done: number; ok: number; fail: number; updated: string; note: string }
export interface OpsEvent { ts: string; source: "run" | "scan" | "send"; kind: "start" | "progress" | "end" | "result" | "info"; type: string; runId: string; text: string; level: Level }
/**
 * A send log event with the log's own `kind` (`sent`, `queued`...) in `raw`, the offer's id in `sendId` and the log's
 * `detail`: the counts of the day, the company names and the last assisted send read them, and they never leave the
 * server (see `publicEvent`).
 */
export interface SendEvent extends OpsEvent { raw: string; sendId: string; detail: string }
export interface LocalSnapshot { sendLog: SendEvent[]; sendLogSkipped: number; breaker: { tripped: boolean; fails: number }; pausedHosts: { host: string; minutesLeft: number }[]; scan: OpsEvent[]; runs: RunMeta[]; runEvents: OpsEvent[]; skipped: number }
