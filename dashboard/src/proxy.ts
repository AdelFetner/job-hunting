import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { decide } from "./lib/guard";

// Next 16 file convention: `proxy.ts` next to `app/`, a named `proxy` export. With no `matcher` it runs for every
// request that reaches it (pages, both API routes including the SSE stream, static files and 404s). It does not see
// what answers before it: the trailing-slash 308 of the config, the 308 for an absolute-form target, Node's own 400s
// (no Host, a lowercase or unknown method) and the 500 for TRACE and CONNECT. None of them reads or sends state.
// The decision lives in `lib/guard.ts`; here it only becomes a response. The pass-through returns the stream of the
// route untouched, it only adds headers.
export function proxy(request: NextRequest) {
  const verdict = decide({
    host: request.headers.get("host"),
    method: request.method,
    extraHosts: process.env.DASHBOARD_ALLOWED_HOSTS,
  });
  if (verdict.kind === "respond") {
    return new NextResponse(verdict.body, { status: verdict.status, headers: verdict.headers });
  }
  const response = NextResponse.next();
  for (const [name, value] of Object.entries(verdict.headers)) response.headers.set(name, value);
  return response;
}
