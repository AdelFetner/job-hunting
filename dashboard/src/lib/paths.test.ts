import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { resolvePaths } from "./paths";

const cwd = resolve("job-hunting", "dashboard");

describe("resolvePaths", () => {
  it("puts the data folder next to the dashboard folder when no variable is set", () => {
    const p = resolvePaths({}, cwd);
    expect(p.dataDir).toBe(resolve(cwd, "..", "data"));
    expect(p.runsDir).toBe(join(p.dataDir, "runs"));
    expect(p.sendDir).toBe(join(p.dataDir, "send"));
    expect(p.fixturesDir).toBeNull();
  });

  it("lets JOBS_DATA_DIR win over the default and derives the runs and send folders from it", () => {
    const custom = resolve("somewhere", "else");
    const p = resolvePaths({ JOBS_DATA_DIR: custom }, cwd);
    expect(p.dataDir).toBe(custom);
    expect(p.runsDir).toBe(join(custom, "runs"));
    expect(p.sendDir).toBe(join(custom, "send"));
  });

  it("uses ~/.job-hunting/jobs.json unless JOBS_CONFIG says otherwise", () => {
    expect(resolvePaths({}, cwd).configPath).toBe(join(homedir(), ".job-hunting", "jobs.json"));
    const custom = resolve("tmp", "jobs.json");
    expect(resolvePaths({ JOBS_CONFIG: custom }, cwd).configPath).toBe(custom);
  });

  it("fills fixturesDir from DASHBOARD_FIXTURES and ignores an empty value", () => {
    const fixtures = resolve("tmp", "fixtures");
    expect(resolvePaths({ DASHBOARD_FIXTURES: fixtures }, cwd).fixturesDir).toBe(fixtures);
    expect(resolvePaths({ DASHBOARD_FIXTURES: "" }, cwd).fixturesDir).toBeNull();
  });

  it("treats empty variables as unset", () => {
    const p = resolvePaths({ JOBS_DATA_DIR: "", JOBS_CONFIG: "" }, cwd);
    expect(p.dataDir).toBe(resolve(cwd, "..", "data"));
    expect(p.configPath).toBe(join(homedir(), ".job-hunting", "jobs.json"));
  });
});
