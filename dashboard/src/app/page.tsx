import { connection } from "next/server";
import { getState } from "../lib/service";
import { usableZone } from "../components/format";
import Live from "./Live";

/**
 * The first paint is the real state, rendered on the server; `Live` keeps it current in the browser. Every time on the
 * page is shown in the zone of this computer, passed down so the browser prints the same text as the server did
 * whatever zone the browser is in (a phone on another continent, a changed system zone).
 */
export default async function Page() {
  await connection(); // state depends on the files and the Sheet at request time, never on the build
  const zone = usableZone(Intl.DateTimeFormat().resolvedOptions().timeZone); // a bad host zone must not take the page down
  return <Live initial={await getState()} zone={zone} />;
}
