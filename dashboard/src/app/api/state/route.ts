import { getState } from "../../../lib/service";

export const dynamic = "force-dynamic";

/** The dashboard state as JSON. Read-only: this file exports only `GET`, so any other method answers 405. */
export async function GET(): Promise<Response> {
  return Response.json(await getState(), { headers: { "Cache-Control": "no-store" } });
}
