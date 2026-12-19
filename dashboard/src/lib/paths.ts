import { homedir } from "node:os";
import { join, resolve } from "node:path";

export interface Paths {
  dataDir: string;
  runsDir: string;
  sendDir: string;
  configPath: string;
  fixturesDir: string | null;
}

/**
 * Where the dashboard reads from. The app runs from `<job-hunting>/dashboard`, so the default data folder is
 * `<cwd>/../data`. An empty variable counts as unset. Nothing here touches the disk.
 */
export function resolvePaths(
  env: Readonly<Record<string, string | undefined>> = process.env,
  cwd: string = process.cwd(),
): Paths {
  const dataDir = env.JOBS_DATA_DIR || resolve(cwd, "..", "data");
  return {
    dataDir,
    runsDir: join(dataDir, "runs"),
    sendDir: join(dataDir, "send"),
    configPath: env.JOBS_CONFIG || join(homedir(), ".job-hunting", "jobs.json"),
    fixturesDir: env.DASHBOARD_FIXTURES || null,
  };
}
