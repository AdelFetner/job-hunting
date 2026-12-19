import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// `server-only` throws when imported outside a React Server Components build; tests run in plain Node.
const serverOnlyStub = fileURLToPath(new URL("./src/lib/__fixtures__/server-only-stub.ts", import.meta.url));

export default defineConfig({
  resolve: { alias: { "server-only": serverOnlyStub } },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
});
