import { eventStream } from "../../../lib/service";

export const dynamic = "force-dynamic";

/**
 * Server-Sent Events: the last 20 events, then each new one. Read-only: this file exports only `GET`, so POST, PUT,
 * PATCH and DELETE answer 405. `no-transform` keeps Next's compression from buffering the stream.
 */
export async function GET(request: Request): Promise<Response> {
  const headers = {
    "Content-Type": "text/event-stream; charset=utf-8",
    "Cache-Control": "no-store, no-transform",
  };
  // Next answers HEAD with this handler and never reads or cancels the body: a stream here would poll forever.
  if (request.method === "HEAD") return new Response(null, { headers });
  return new Response(eventStream({ signal: request.signal }), { headers });
}
