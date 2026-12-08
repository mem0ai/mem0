/**
 * Cache refreshes (resolved email, telemetry anonymous id) must not persist
 * transient MEM0_API_KEY / MEM0_BASE_URL values to config.json (#8079).
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const home = vi.hoisted(() => ({ dir: "" }));

vi.mock("node:os", async (importOriginal) => {
  const actual = await importOriginal<typeof import("node:os")>();
  return {
    ...actual,
    default: { ...actual, homedir: () => home.dir },
    homedir: () => home.dir,
  };
});

function readDisk() {
  return JSON.parse(
    fs.readFileSync(path.join(home.dir, ".mem0", "config.json"), "utf-8"),
  );
}

describe("updateCachedMetadata", () => {
  beforeEach(() => {
    home.dir = fs.mkdtempSync(path.join(os.tmpdir(), "mem0-cache-test-"));
    vi.resetModules();
    for (const key of Object.keys(process.env)) {
      if (key.startsWith("MEM0_")) delete process.env[key];
    }
  });

  afterEach(() => {
    for (const key of Object.keys(process.env)) {
      if (key.startsWith("MEM0_")) delete process.env[key];
    }
    fs.rmSync(home.dir, { recursive: true, force: true });
  });

  async function writeDiskConfig() {
    const { createDefaultConfig, saveConfig } = await import(
      "../src/config.js"
    );
    const config = createDefaultConfig();
    config.platform.apiKey = "m0-disk-key";
    config.platform.userEmail = "old@example.com";
    saveConfig(config, { syncPlugins: false });
  }

  it("writes the email without persisting env credentials", async () => {
    await writeDiskConfig();
    process.env.MEM0_API_KEY = "m0-env-key";
    process.env.MEM0_BASE_URL = "https://env.example.com";

    const { updateCachedMetadata, loadConfig } = await import(
      "../src/config.js"
    );
    updateCachedMetadata({ userEmail: "new@example.com" });

    const platform = readDisk().platform;
    expect(platform.user_email).toBe("new@example.com");
    expect(platform.api_key).toBe("m0-disk-key");
    expect(platform.base_url).toBe("https://api.mem0.ai");
    // The env values still win for the current run.
    expect(loadConfig().platform.apiKey).toBe("m0-env-key");
  });

  it("writes the anonymous id without persisting env credentials", async () => {
    await writeDiskConfig();
    process.env.MEM0_API_KEY = "m0-env-key";

    const { updateCachedMetadata } = await import("../src/config.js");
    updateCachedMetadata({ anonymousId: "cli-anon-test" });

    const data = readDisk();
    expect(data.telemetry.anonymous_id).toBe("cli-anon-test");
    expect(data.platform.api_key).toBe("m0-disk-key");
  });

  it("skips the email when it was resolved for a non-disk key", async () => {
    await writeDiskConfig();
    process.env.MEM0_API_KEY = "m0-env-key";

    const { updateCachedMetadata } = await import("../src/config.js");
    updateCachedMetadata({ userEmail: "new@example.com", apiKey: "m0-env-key" });

    const platform = readDisk().platform;
    expect(platform.user_email).toBe("old@example.com");
    expect(platform.api_key).toBe("m0-disk-key");
  });

  it("writes the email when it was resolved for the on-disk key", async () => {
    await writeDiskConfig();

    const { updateCachedMetadata } = await import("../src/config.js");
    updateCachedMetadata({
      userEmail: "new@example.com",
      apiKey: "m0-disk-key",
    });

    expect(readDisk().platform.user_email).toBe("new@example.com");
  });

  it("loadConfig can skip env overrides", async () => {
    await writeDiskConfig();
    process.env.MEM0_API_KEY = "m0-env-key";

    const { loadConfig } = await import("../src/config.js");
    expect(loadConfig({ applyEnvOverrides: false }).platform.apiKey).toBe(
      "m0-disk-key",
    );
  });
});
