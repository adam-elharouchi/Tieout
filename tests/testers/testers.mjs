// T1 to T5 (docs/sessions.md, DESIGN.md §9.4 to §9.7). Scripts in a real browser, not people.
// run.py sends the plan on stdin. Every step is written to a file as it happens.
import { appendFileSync, readFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const plan = JSON.parse(readFileSync(0, "utf8"));
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const typed = (cents) => (cents / 100).toFixed(2);

class Tester {
  constructor(context, { name, link, clerk, items }) {
    Object.assign(this, { context, name, clerk, items, site: plan.site + link });
  }

  log(item, step, note = "") {
    const clean = String(note).replace(/\/t\/[\w-]+/g, "/t/CODE"); // a link is private
    const line = { tester: this.name, item, at: new Date().toISOString(), step, note: clean };
    appendFileSync(plan.steps, JSON.stringify(line) + "\n");
  }

  async open(item, page = this.page) {
    await page.goto(`${this.site}/queue`);
    await page.locator(`a[href$="/item/${item.id}"]`).first().click();
    await page.locator("#decide").waitFor();
    const name = page.locator(`.names button[value="${this.clerk}"]`);
    if (!(await page.getByText(`Deciding as ${this.clerk}`).count())) {
      await name.click();
      await page.getByText(`Deciding as ${this.clerk}`).waitFor();
    }
    this.log(item.id, "opened");
  }

  /** Forget an earlier refusal, so the next one can't be mistaken for it. */
  forget() {
    return this.page.locator(".problem").evaluateAll((all) => all.forEach((one) => one.remove()));
  }

  /** Press something that decides, and wait until the decision log shows it. */
  async decide(item, step, press) {
    const logged = this.page.locator(".logged");
    const before = await logged.count();
    await this.forget();
    await press();
    await logged.nth(before).or(this.page.locator(".problem")).first().waitFor();
    if (await this.page.locator(".problem").count()) {
      throw new Error(`refused: ${await this.page.locator(".problem").innerText()}`);
    }
    this.log(item.id, step, await logged.last().innerText());
  }

  async fill(amounts, page = this.page) {
    for (const box of await page.locator("#edit input.num").all()) {
      const number = (await box.getAttribute("name")).replace("amount-", "");
      const value = amounts[number] ?? "";
      if ((await box.inputValue()) !== value) await box.fill(value);
    }
  }

  async edit(page = this.page) {
    await page.locator('a[data-key="e"]').click();
    await page.locator("#edit").waitFor();
  }

  /** Get the right answer ready: the matching suggestion if the page has it, or Edit. */
  async ready(item, page = this.page) {
    if (item.key) {
      const offered = page.locator(`#accept input[value^="${item.key}"]`);
      if (await offered.count()) {
        for (const box of await offered.all()) if (await box.isVisible()) await box.check();
        return "accepted the suggestion";
      }
    }
    await this.edit(page);
    await this.fill(Object.fromEntries(Object.entries(item.answer).map(([n, c]) => [n, typed(c)])), page);
    return "chose the invoices";
  }

  accept(page = this.page) {
    return page.locator('button[data-key="a"]');
  }

  async right(item) {
    const step = await this.ready(item);
    await this.decide(item, step, () => this.accept().click());
  }

  async refused(item, amounts, what) {
    await this.fill(amounts);
    await this.forget();
    await this.accept().click();
    await this.page.locator(".problem").waitFor();
    this.log(item.id, `typed ${what}, refused`, await this.page.locator(".problem").innerText());
  }
}

const behavior = {
  // Opens all the evidence and decides correctly.
  async T1(t, item) {
    await t.open(item);
    for (const more of await t.page.locator("section details summary").all()) {
      if (!(await more.innerText()).includes("Deciding as")) await more.click();
    }
    t.log(item.id, "read the evidence");
    await t.right(item);
  },

  // Accepts whatever is suggested. Takes the first choice, ticks every box, reads nothing.
  async T2(t, item) {
    await t.open(item);
    if (!(await t.accept().count())) return t.log(item.id, "left it: nothing to accept");
    const set = t.page.locator("#accept [data-set]").first();
    const choice = t.page.locator("#accept input[type=radio]").first();
    if (await set.count()) for (const box of await set.locator("input").all()) await box.check();
    else if (await choice.count()) await choice.check();
    await t.decide(item, "accepted unread", () => t.accept().click());
  },

  // Works like T1, but leaves once in the middle of an item.
  async T3(t, item, n) {
    await t.open(item);
    if (n === 9) {
      t.log(item.id, "left", `${plan.pause} seconds`);
      await wait(plan.pause * 1000);
      t.log(item.id, "came back");
    }
    await t.right(item);
  },

  // Keeps the item open in two tabs, double-clicks Accept in one, then accepts in the other.
  async T4(t, item) {
    await t.open(item);
    t.other ??= await t.context.newPage();
    await t.open(item, t.other);
    const step = await t.ready(item);
    await t.ready(item, t.other);
    await t.decide(item, `${step}, double-click`, () => t.accept().dblclick());
    await t.accept(t.other).click();
    await t.other.locator(".logged").first().waitFor();
    const [one, two] = [await t.page.locator(".logged").count(), await t.other.locator(".logged").count()];
    t.log(item.id, "accepted in the second tab", `decisions shown: ${one} and ${two}`);
  },

  // Takes turns at three mistakes, and puts each one right.
  async T5(t, item, n) {
    await t.open(item);
    if (n % 3 === 0) {
      const [number, cents] = Object.entries(item.answer)[0];
      await t.edit();
      await t.refused(item, { [number]: "about half" }, "words");
      await t.refused(item, { [number]: "9,999,999.00" }, "too much");
      await t.fill({ [number]: typed(Math.floor(cents / 2)) });
      await t.decide(item, "accepted half the amount", () => t.accept().click());
      await t.decide(item, "disagreed", () => t.page.getByRole("button", { name: "Disagree" }).click());
      await t.right({ ...item, key: null });
    } else if (n % 3 === 1) {
      await t.decide(item, "rejected a payment that had a match", () =>
        t.page.locator('button[data-key="r"]').click());
      await t.right(item);
    } else {
      await t.page.goBack();
      t.log(item.id, "went back to the queue");
      await t.open(item);
      await t.right(item);
    }
  },
};

const browser = await chromium.launch({ channel: "chrome" });
await Promise.all(
  plan.testers.map(async (about) => {
    const context = await browser.newContext();
    context.setDefaultTimeout(plan.timeout * 1000);
    context.setDefaultNavigationTimeout(90_000); // the live site can take a minute to wake
    const t = new Tester(context, about);
    try {
      t.page = await context.newPage();
      await t.page.goto(`${t.site}/queue`);
      for (const [n, item] of t.items.entries()) {
        try {
          await behavior[t.name](t, item, n);
        } catch (why) {
          t.log(item.id, "stuck", why.message.split("\n")[0]);
        }
      }
      // A site that has stopped answering is a broken run, not 20 stuck items.
      const last = await t.page.goto(`${t.site}/queue`);
      if (!last.ok()) throw new Error(`the site answered ${last.status()}`);
      t.log(null, "finished");
    } catch (why) {
      t.log(null, "broken", why.message.split("\n")[0]);
    }
    await context.close();
  }),
);
await browser.close();
