import { defineConfig } from "@playwright/test";

// Uses the Chrome that's already installed, so Playwright doesn't download its own.
export default defineConfig({
  testDir: ".",
  testMatch: ["shots.mjs", "keys.mjs"],
  outputDir: "../../test-results",
  fullyParallel: true,
  workers: 4,
  use: { channel: "chrome" },
  webServer: {
    command: ".venv/bin/python -m tests.visual.serve",
    cwd: "../..",
    url: "http://127.0.0.1:5013/queue",
    reuseExistingServer: false,
  },
});
