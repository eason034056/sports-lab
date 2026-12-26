import { defineConfig } from "@playwright/test";

const PORT = 4317;
const onLinux = process.platform === "linux";

export default defineConfig({
  testDir: "e2e",
  snapshotPathTemplate: "{testDir}/screenshots/{arg}-{projectName}{ext}",
  // Text renders differently on macOS, so only the CI container compares screenshots.
  ignoreSnapshots: !onLinux,
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    ...(onLinux ? {} : { channel: "chrome" }),
    locale: "en-US",
    // Not Eastern on purpose: every time on the site has to be converted.
    timezoneId: "America/Los_Angeles",
    contextOptions: { reducedMotion: "reduce" },
  },
  webServer: { command: `node e2e/serve.mjs ${PORT}`, port: PORT },
  projects: [390, 900, 1280].map((width) => ({
    name: String(width),
    use: { viewport: { width, height: 844 }, hasTouch: width === 390 },
  })),
});
