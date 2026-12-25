// Regenerates the README screenshots (agent approval + settings; chat shots
// would show the fake model's canned replies): `npm run screenshots`.
// Skipped in the normal e2e run (needs SCREENSHOTS=1).
import { expect, test } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const API = "http://127.0.0.1:8421";
const OUT = "../docs/assets";

test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to regenerate docs images");
test.use({ viewport: { width: 1440, height: 900 }, colorScheme: "dark" });

test("readme screenshots", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("zenith-onboarded", "1");
    sessionStorage.setItem("zenith-booted", "1");
  });
  await page.request.patch(`${API}/api/config`, { data: { agent_enabled: true, agent_mode: "manual", memory_enabled: false } });
  await page.goto("/");

  const box = page.locator("textarea").first();
  // Take the id from the reply to this click: the list can still show the previous chat.
  const created = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/conversations" && r.request().method() === "POST");
  await page.locator(".new-chat-btn").click();
  const convId = (await (await created).json()).id;
  await page.request.patch(`${API}/api/conversations/${convId}/workdir`, { data: { workdir: mkdtempSync(join(tmpdir(), "zenith-shot-agent-")) } });
  await page.locator(".mode-picker-btn").click();
  await page.getByRole("option", { name: /Agent/ }).click();
  await box.fill("Create a short e2e.txt file for me");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("button", { name: /^Approve$/ })).toBeVisible();
  await page.screenshot({ path: `${OUT}/screenshot-agent-approval.png` });

  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  await page.getByRole("navigation", { name: "Settings sections" }).getByRole("button", { name: "Agent tools" }).click();
  await page.screenshot({ path: `${OUT}/screenshot-settings.png` });
});
