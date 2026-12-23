import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";

const dir = mkdtempSync(join(tmpdir(), "patchtally-ui-"));
const key = randomUUID();
const repoRoot = resolve("..", "..");
const env = {
  ...process.env,
  ORCHESTRATOR_DATABASE_URL: "sqlite:///" + dir + "/pilot.db",
  ORCHESTRATOR_API_TOKEN: key,
  ORCHESTRATOR_LEDGER: dir + "/ledger.jsonl",
  ORCHESTRATOR_ALLOWED_PROJECTS: "patchtally",
  ORCHESTRATOR_PROJECT_PATHS: "patchtally=" + repoRoot,
  ORCHESTRATOR_ALLOWED_AGENTS: "mock",
};
const options = { cwd: "..", env };
const server = spawn(
  ".venv/bin/python",
  [
    "-m",
    "uvicorn",
    "app.main:create_app",
    "--factory",
    "--port",
    "18724",
    "--log-level",
    "error",
  ],
  options,
);
server.stderr.pipe(process.stderr);

let browser;
const pageErrors = [];
try {
  browser = await chromium.launch({ channel: "chrome" });
  const p = await browser.newPage({ viewport: { width: 390, height: 844 } });
  p.setDefaultTimeout(8000);
  p.on("pageerror", (err) => {
    pageErrors.push(err);
    console.error("PAGEERROR:", err);
  });

  const base = "http://127.0.0.1:18724";
  for (let n = 0; n < 40; n++) {
    if (await fetch(base + "/health").catch(() => false)) break;
    await new Promise((r) => setTimeout(r, 150));
  }
  assert.equal(server.exitCode, null);

  let connections = 0;
  await p.route("**/events", (route) =>
    ++connections === 1 ? route.abort() : route.continue(),
  );

  await p.goto(base);
  await p.locator("[name=key]").fill(key);
  await p.getByRole("button", { name: "Sign in" }).click();
  await p.getByRole("heading", { name: "Dashboard" }).waitFor();

  const checkNoOverflow = async (label) => {
    const ok = await p.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    );
    assert(ok, `Horizontal overflow detected on ${label}`);
  };

  await checkNoOverflow("mobile-dashboard");
  await p.screenshot({ path: join(dir, "mobile-dashboard.png") });

  // Desktop checks
  await p.setViewportSize({ width: 1280, height: 820 });
  await p.getByText("Live").waitFor();
  assert(connections >= 2, "SSE should reconnect");

  // Verify OpenHack-inspired composer on Dashboard
  await p.getByRole("heading", { name: "What should we verify today?" }).waitFor();
  await p.getByRole("button", { name: "Check if I'm ready to push" }).click();
  await p.screenshot({ path: join(dir, "desktop-dashboard-composer.png") });

  // Run 3-step OpenHack-inspired scan wizard
  await p.getByRole("button", { name: "Scan wizard" }).click();
  await p.getByRole("heading", { name: "Choose a project" }).waitFor();
  await p.getByRole("button", { name: /Continue/ }).click();
  await p.getByRole("heading", { name: "Choose verification engine" }).waitFor();
  await p.getByText("PatchTally Local Engine").waitFor();
  await p.getByRole("button", { name: /Continue/ }).click();
  await p.getByRole("heading", { name: "Ready to scan" }).waitFor();
  await p.screenshot({ path: join(dir, "desktop-wizard.png") });
  await p.getByRole("button", { name: /Start scan/ }).click();
  await p.getByRole("heading", { name: "Actionable Fixes & Guardrails" }).waitFor();
  await p.getByRole("button", { name: "Run again" }).waitFor();
  await checkNoOverflow("desktop-scan-detail");
  await p.screenshot({ path: join(dir, "desktop-scan-detail.png") });

  // Fix Handoff view (unslopped: hides INFO-only items)
  await p.getByRole("button", { name: "Fix Handoff" }).first().click();
  await p.getByRole("heading", { name: "Fix Handoff" }).waitFor();
  await p.getByRole("heading", { name: "Nothing to fix" }).waitFor();
  await checkNoOverflow("desktop-handoff");
  await p.screenshot({ path: join(dir, "desktop-handoff.png") });

  // Command palette (⌘K / Find trigger)
  await p.getByRole("button", { name: "Open command palette" }).click();
  await p.getByRole("heading", { name: "Quick jump" }).waitFor();
  await p.locator("[aria-label='Command palette search']").fill("findings");
  await p.locator("[aria-label='Command palette search']").press("Enter");
  await p.getByRole("heading", { name: "Findings" }).waitFor();
  await checkNoOverflow("desktop-findings");
  await p.screenshot({ path: join(dir, "desktop-findings.png") });

  // Notifications view (zero-egress watcher)
  await p.getByRole("button", { name: "Notifications" }).click();
  await p.getByRole("heading", { name: "Notifications" }).waitFor();
  await p.getByRole("button", { name: /Check now/ }).click();
  await p.getByText("0 bytes egress · 0 tokens.").waitFor();
  await checkNoOverflow("desktop-notifications");
  await p.screenshot({ path: join(dir, "desktop-notifications.png") });

  // Settings view (providers, 3-in-1 IDE guardrails & MCP)
  await p.getByRole("button", { name: "Settings" }).click();
  await p.getByRole("heading", { name: "Providers & Trust Boundary" }).waitFor();
  await p.getByText("1. MCP chat rule (AGENTS.md)").waitFor();
  await p.getByText("2. Git pre-commit hook").waitFor();
  await p.getByText("3. GitHub Action (PR check)").waitFor();
  await p.getByText("Connect MCP (zero API key)").waitFor();
  await checkNoOverflow("desktop-settings");

  // Light mode toggle check
  await p.getByRole("button", { name: "Light mode" }).click();
  assert.equal(
    await p.evaluate(() => document.documentElement.dataset.theme),
    "light",
  );
  await p.screenshot({ path: join(dir, "desktop-settings-light.png") });
  await p.getByRole("button", { name: "Dark mode" }).click();

  // Demo missions view
  await p.getByRole("button", { name: /Demo Missions/ }).click();
  await p.getByRole("heading", { name: "Demo Missions" }).waitFor();
  await p.getByRole("button", { name: "Run simulation" }).first().click();
  await p.locator("[name=objective]").fill("Check delivery fee calculation");
  await p.locator("dialog").getByRole("button", { name: /Run simulation/ }).click();
  await p.locator("dialog").getByText("Queued").waitFor();
  await p.getByRole("button", { name: "Cancel mission" }).click();
  await p.getByRole("button", { name: "Confirm" }).click();
  await p.locator("dialog").getByText("Cancelled").waitFor();
  await p.getByRole("button", { name: "Close", exact: true }).click();
  await checkNoOverflow("desktop-missions");

  // Sign out
  await p.getByRole("button", { name: "Sign out" }).click();
  await p.getByRole("heading", { name: "Local Control Center" }).waitFor();

  assert.equal(pageErrors.length, 0, "Zero page errors expected");
  console.log("Smoke test OK", dir);
} finally {
  server.kill();
  await browser?.close();
}
