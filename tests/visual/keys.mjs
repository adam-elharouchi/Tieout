// The keys, and what the page does when the connection drops during a decision (§8, §10).
// Each test uses its own payment, so they can run at the same time.
import { expect, test } from "@playwright/test";

const SITE = "http://127.0.0.1:5015";

async function open(page, who, clerk = "clerk-1") {
  if (clerk) await page.context().addCookies([{ name: "clerk", value: clerk, url: SITE }]);
  await page.goto(`${SITE}/queue`);
  await page.getByRole("link", { name: who }).first().click();
  await expect(page.locator("h1")).toHaveText(who);
}

const posts = (page) => {
  const seen = [];
  page.on("request", (r) => r.method() === "POST" && seen.push(r.url()));
  return seen;
};

test("J and K move, Enter opens, and A does nothing in the queue", async ({ page }) => {
  await page.goto(`${SITE}/queue`);
  const current = page.locator("tr.current a");
  const rows = page.locator("tbody a");
  await page.keyboard.press("k");
  await expect(current).toHaveText(await rows.nth(0).innerText());
  await page.keyboard.press("j");
  await page.keyboard.press("j");
  await page.keyboard.press("k");
  const href = await rows.nth(1).getAttribute("href");
  await expect(current).toHaveAttribute("href", href);
  await page.keyboard.press("a");
  await expect(page).toHaveURL(`${SITE}/queue`);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(SITE + href);
  await page.goto(`${SITE}/queue`);
  await expect(current).toHaveAttribute("href", href);
});

test("keys do nothing until someone picks a name, then A accepts", async ({ page }) => {
  await open(page, "Violetmere Valley Schools", null);
  const sent = posts(page);
  for (const key of ["a", "r", "e"]) await page.keyboard.press(key);
  expect(sent).toHaveLength(0);
  await expect(page).not.toHaveURL(/edit/);
  await page.getByRole("button", { name: "clerk-2" }).click();
  await expect(page.getByText("Deciding as clerk-2")).toBeVisible();
  await page.keyboard.press("a");
  await expect(page.locator(".logged")).toContainText("Accepted by clerk-2");
});

test("Accept turns on only after an invoice is chosen", async ({ page }) => {
  await open(page, "Pinemarsh Valley Schools");
  const accept = page.locator('[data-key="a"]');
  await expect(accept).toBeDisabled();
  await page.locator("input[type=radio]").nth(1).check();
  await expect(accept).toBeEnabled();
  await page.keyboard.press("a");
  await expect(page.locator(".logged")).toContainText("Accepted by clerk-1");
});

test("E edits, letters typed in a field aren't shortcuts, and Escape cancels", async ({ page }) => {
  await open(page, "Umberleigh Valley Schools");
  const sent = posts(page);
  await page.keyboard.press("e");
  const amount = page.locator("input.num").first();
  await expect(page.locator(".sum")).toHaveText("Applied 85,200.00. Credit 1,200.00. Left unapplied 0.00.");
  await amount.fill("");
  await amount.pressSequentially("are");
  await page.locator("input[name=trip]").first().uncheck();
  await expect(page.locator(".sum")).toHaveText("Applied 0.00. Credit 800.00. Left unapplied 85,200.00.");
  await page.getByRole("button", { name: "Accept these amounts" }).click();
  await expect(page.locator(".problem")).toContainText("'are' isn't an amount");
  await expect(amount).toHaveValue("are");
  expect(sent).toHaveLength(1);
  await page.keyboard.press("Escape");
  await expect(page.locator("#edit")).toHaveCount(0);
  await expect(page.locator(".logged")).toHaveCount(0);
});

test("the answer is lost after it posted: the page finds out without pressing again", async ({ page }) => {
  await open(page, "Emberlow Charter Group");
  const sent = posts(page);
  await page.route("**/accept", async (route) => {
    await route.fetch({ maxRedirects: 0 });
    await route.abort();
  });
  await page.keyboard.press("a");
  await expect(page.locator(".checking")).toHaveText("Checking whether this posted.");
  await expect(page.locator(".logged")).toContainText("Accepted by clerk-1", { timeout: 10_000 });
  await expect(page.locator(".logged")).toHaveCount(1);
  expect(sent).toHaveLength(1);
});

test("the connection drops before it posts: Accept comes back, and works", async ({ page }) => {
  await open(page, "Wrenfield Unified District");
  const sent = posts(page);
  let asked = 0;
  await page.route("**/accept", (route) => route.abort());
  await page.route("**/decided**", (route) => (++asked < 2 ? route.abort() : route.continue()));
  await page.keyboard.press("a");
  await expect(page.locator('[data-key="a"]')).toBeDisabled();
  await expect(page.locator(".checking")).toContainText("Nothing posted.", { timeout: 10_000 });
  expect(asked).toBe(2);
  expect(sent).toHaveLength(1);
  await page.unroute("**/accept");
  await page.keyboard.press("a");
  await expect(page.locator(".logged")).toContainText("Accepted by clerk-1");
});
