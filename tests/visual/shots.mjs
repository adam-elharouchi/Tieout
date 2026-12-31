// The screenshot loop: every screen at phone and desktop width, saved to shots/.
import { expect, test } from "@playwright/test";

const names = [
  "queue",
  "item-short",
  "item-two-invoices",
  "item-ai",
  "item-no-suggestion",
  "item-other-customer",
  "item-late-correction",
  "item-already-posted",
  "item-sent-back",
  "item-totals-off",
  "item-no-clerk",
  "edit-short",
  "edit-unknown-payer",
  "edit-other-customer",
  "aging",
  "scorecard",
  "ledger",
  "ledger-reversal",
  "public-queue",
  "public-waiting",
  "public-decided",
  "public-all-in-use",
  "visitor-queue",
  "wrong-link",
];

for (const name of names) {
  for (const width of [390, 1440]) {
    test(`${name} ${width}`, async ({ page, request }) => {
      const screens = JSON.parse(await (await request.get("http://127.0.0.1:5013/screens.json")).text());
      if (name !== "item-no-clerk") {
        await page.context().addCookies([{ name: "clerk", value: "clerk-1", url: "http://127.0.0.1" }]);
      }
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.goto(screens[name === "item-no-clerk" ? "item-short" : name]);
      await page.evaluate(() => document.fonts.ready);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(wide, "nothing scrolls sideways").toBeLessThanOrEqual(width);
      await page.screenshot({ path: `shots/${name}-${width}.png`, fullPage: true });
    });
  }
}
