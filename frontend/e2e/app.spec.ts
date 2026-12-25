import { expect, test, type Page } from "@playwright/test";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const API = "http://127.0.0.1:8421";

async function patchConfig(page: Page, patch: Record<string, unknown>) {
  const res = await page.request.patch(`${API}/api/config`, { data: patch });
  expect(res.ok()).toBeTruthy();
}

test.beforeEach(async ({ page }) => {
  // Skip the first-run tour so it doesn't cover the composer.
  await page.addInitScript(() => {
    localStorage.setItem("zenith-onboarded", "1");
    sessionStorage.setItem("zenith-booted", "1");
  });
  await patchConfig(page, { agent_enabled: false, memory_enabled: false });
  await page.goto("/");
  await newChat(page);
});

/** Click "New chat" and return the chat it made. Asking the API for the
 * newest chat right after the click can still return the previous one. */
async function newChat(page: Page): Promise<string> {
  // On a first run the app makes a chat of its own; let that finish first.
  await expect(page.locator(".conversation-item-active")).toBeVisible({ timeout: 15_000 });
  const created = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/conversations" && r.request().method() === "POST");
  await page.locator(".new-chat-btn").click();
  return (await (await created).json()).id;
}

/** A new agent chat working in its own temporary folder. */
async function agentChat(page: Page, prefix: string): Promise<string> {
  const workdir = mkdtempSync(join(tmpdir(), prefix));
  await patchConfig(page, { agent_enabled: true, agent_mode: "manual", agent_sandbox: "off" });
  await page.reload();
  const id = await newChat(page);
  expect((await page.request.patch(`${API}/api/conversations/${id}/workdir`, { data: { workdir } })).ok()).toBeTruthy();
  await page.locator(".mode-picker-btn").click();
  await page.getByRole("option", { name: /Agent/ }).click();
  return workdir;
}

async function send(page: Page, text: string) {
  const box = page.locator("textarea").first();
  await box.fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test("sends a message and streams the reply", async ({ page }) => {
  await send(page, "Hello from the e2e suite");
  await expect(page.getByText("Echo: Hello from the e2e suite")).toBeVisible();
});

test("a message sent right after New chat goes to the new chat and stays on screen", async ({ page }) => {
  await send(page, "First chat");
  await expect(page.getByText("Echo: First chat")).toBeVisible();
  const slow = "**/api/conversations";
  await page.route(slow, async (r) => {
    if (r.request().method() === "POST") await new Promise((d) => setTimeout(d, 700));
    await r.continue();
  });
  await page.locator(".new-chat-btn").click();
  await send(page, "Quick message"); // typed at once; Send becomes available when the chat exists
  await expect(page.getByText("Echo: Quick message")).toBeVisible();
  await expect(page.getByText("Echo: First chat")).toHaveCount(0);
  await page.unroute(slow);
});

test("slash command autocompletes and is stripped before sending", async ({ page }) => {
  const box = page.locator("textarea").first();
  await box.fill("/ch");
  await expect(page.getByRole("listbox", { name: "Commands" })).toContainText("/chat");
  await box.press("Tab");
  await expect(box).toHaveValue("/chat ");
  await box.pressSequentially("plain slash turn");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Echo: plain slash turn")).toBeVisible();
});

test("answers from an uploaded document via RAG", async ({ page }) => {
  const dir = mkdtempSync(join(tmpdir(), "zenith-e2e-"));
  const file = join(dir, "budget.txt");
  writeFileSync(file, "The Q3 marketing budget is 42 thousand euros.");
  await page.locator('input[type="file"]').first().setInputFiles(file);
  await expect(page.getByText("budget.txt").first()).toBeVisible();
  // Give background indexing a moment, then ask.
  await page.waitForTimeout(1000);
  await send(page, "What is the Q3 marketing budget?");
  await expect(page.getByText(/Echo: What is the Q3 marketing budget\?/)).toBeVisible();
  await expect(page.getByText(/docs: budget\.txt/)).toBeVisible();
});

test("agent mode pauses for approval and writes the file once approved", async ({ page }) => {
  const workdir = await agentChat(page, "zenith-e2e-agent-");
  await send(page, "Please create the e2e file");

  const approve = page.getByRole("button", { name: /^Approve$/ });
  await expect(approve).toBeVisible();
  expect(existsSync(join(workdir, "e2e.txt"))).toBe(false); // nothing ran before approval
  await approve.click();

  await expect(page.getByText("Wrote e2e.txt for you.")).toBeVisible();
  await expect
    .poll(() => (existsSync(join(workdir, "e2e.txt")) ? readFileSync(join(workdir, "e2e.txt"), "utf8") : null), { timeout: 10_000 })
    .toBe("hello from e2e");
});

test("agent mode denial leaves the filesystem untouched", async ({ page }) => {
  const workdir = await agentChat(page, "zenith-e2e-deny-");
  await send(page, "Please create the e2e file");
  await page.getByRole("button", { name: /^Deny$/ }).click();
  await expect(page.getByText("Okay, I skipped writing the file.")).toBeVisible();
  expect(existsSync(join(workdir, "e2e.txt"))).toBe(false);
});

test("every settings section renders", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  const nav = page.getByRole("navigation", { name: "Settings sections" });
  await expect(nav).toBeVisible();
  const items = nav.getByRole("button");
  const count = await items.count();
  expect(count).toBeGreaterThanOrEqual(18);
  for (let i = 0; i < count; i++) {
    const item = items.nth(i);
    const label = (await item.innerText()).trim();
    await item.click();
    await expect(page.locator(".settings-section").first(), `section "${label}"`).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test("command palette opens and runs an action", async ({ page }) => {
  await page.keyboard.press("Control+k");
  const input = page.getByLabel("Search commands");
  await expect(input).toBeVisible();
  await input.fill("focus mode");
  await page.keyboard.press("Enter");
  await expect(page.locator(".app-shell-focus")).toBeVisible();
});

test("agent approval works from the keyboard (y)", async ({ page }) => {
  const workdir = await agentChat(page, "zenith-e2e-key-");
  await send(page, "Please create the e2e file");
  await expect(page.getByRole("button", { name: /^Approve$/ })).toBeVisible();
  await page.locator("textarea").first().blur();
  await page.keyboard.press("y");
  await expect(page.getByText("Wrote e2e.txt for you.")).toBeVisible();
  await expect
    .poll(() => (existsSync(join(workdir, "e2e.txt")) ? readFileSync(join(workdir, "e2e.txt"), "utf8") : null), { timeout: 10_000 })
    .toBe("hello from e2e");
});

test("boot splash shows health checks once per session", async ({ browser }) => {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.addInitScript(() => localStorage.setItem("zenith-onboarded", "1"));
  await page.goto("/");
  await expect(page.getByRole("status", { name: "Starting Zenith" })).toBeVisible();
  await expect(page.getByText("[ ok ]").first()).toBeVisible();
  await expect(page.locator(".new-chat-btn")).toBeVisible({ timeout: 5000 });
  await page.reload();
  await expect(page.locator(".new-chat-btn")).toBeVisible();
  await expect(page.getByRole("status", { name: "Starting Zenith" })).toHaveCount(0);
  await ctx.close();
});

test("hands-free voice mode opens the orb and Esc closes it", async ({ page }) => {
  await page.getByTitle(/Hands-free conversation/).click();
  const orb = page.getByRole("dialog", { name: "Hands-free voice mode" });
  await expect(orb).toBeVisible();
  await expect(orb.locator(".voice-orb-label")).toHaveText(/listening|tap to talk/);
  await page.keyboard.press("Escape");
  await expect(orb).toBeHidden();
});

test("pair a phone shows a QR code and the remaining steps", async ({ page }) => {
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  const nav = page.getByRole("navigation", { name: "Settings sections" });
  await expect(nav).toBeVisible();
  await nav.getByRole("button", { name: /connection/i }).click();
  await page.getByRole("button", { name: "Show QR" }).click();
  await expect(page.locator(".pair-steps")).toContainText("Passcode set");
  const qr = page.getByRole("img", { name: "QR code" });
  if ((await page.locator(".pair-tabs button").count()) > 0) await expect(qr.locator("svg")).toBeVisible();
});

test("project settings save instructions for the workspace", async ({ page }) => {
  const res = await page.request.post(`${API}/api/projects`, { data: { name: "E2E Workspace" } });
  const proj = await res.json();
  await page.reload();
  await page.getByRole("button", { name: "Project settings for E2E Workspace" }).click();
  const dlg = page.getByRole("dialog", { name: "Project settings" });
  await dlg.getByLabel(/Instructions/).fill("Answer in haiku.");
  await dlg.getByRole("button", { name: "Save" }).click();
  await expect(dlg).toBeHidden();
  const list = await (await page.request.get(`${API}/api/projects`)).json();
  expect(list.find((p: { id: string }) => p.id === proj.id).instructions).toBe("Answer in haiku.");
});

test("MCP gallery searches the registry and hands keyed servers to the form", async ({ page }) => {
  await page.route("**/api/mcp/registry**", (route) =>
    route.fulfill({
      json: [{ name: "weather", full_name: "io.x/weather", description: "Forecasts", command: "npx",
        args: ["-y", "weather-mcp"], env: [{ name: "WEATHER_KEY", required: true, description: "" }] }],
    })
  );
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  const nav = page.getByRole("navigation", { name: "Settings sections" });
  await nav.getByRole("button", { name: /^agent/i }).click();
  await expect(page.locator(".mcp-card").first()).toContainText("curated");
  await page.getByLabel("Search MCP servers").fill("weather");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const card = page.locator(".mcp-card", { hasText: "weather" });
  await expect(card).toContainText("community");
  await card.getByRole("button", { name: "Set up" }).click();
  await expect(page.getByLabel("MCP server name")).toHaveValue("weather");
  await expect(page.getByRole("status")).toContainText("WEATHER_KEY");
});
