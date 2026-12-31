// Keys press the visible buttons, so a key can never do more than a click (CLAUDE.md, §8.2).
"use strict";

{ // A refused form is written into the same page, which runs this again. The block keeps names apart.
const $ = (query, from = document) => from.querySelector(query);
const $$ = (query, from = document) => [...from.querySelectorAll(query)];
const money = (cents) =>
  (cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

document.addEventListener("keydown", (event) => {
  if (event.metaKey || event.ctrlKey || event.altKey || event.repeat && !/^[jk]$/i.test(event.key)) return;
  const at = event.target;
  const typing = at.matches("input:not([type=radio]):not([type=checkbox]), select, textarea");
  if (typing && event.key !== "Escape") return;
  if (event.key === "Enter" && at.matches("a, button, summary, input")) return;
  const button = $(`[data-key="${CSS.escape(event.key.toLowerCase())}"]`);
  if (!button || button.disabled) return;
  event.preventDefault();
  button.click();
});

// A link that's turned off until someone picks a name.
document.addEventListener("click", (event) => {
  if (event.target.closest('a[aria-disabled="true"]')) event.preventDefault();
});

// The queue: one current row.
const rows = $$(".queue tbody tr");
if (rows.length) {
  const saved = rows.findIndex((r) => $("a", r).pathname === sessionStorage.getItem("row"));
  let current = 0;
  const move = (to) => {
    rows[current].classList.remove("current");
    rows[current].removeAttribute("aria-current");
    current = Math.max(0, Math.min(rows.length - 1, to));
    rows[current].classList.add("current");
    rows[current].setAttribute("aria-current", "true");
    rows[current].scrollIntoView({ block: "nearest" });
    sessionStorage.setItem("row", $("a", rows[current]).pathname);
  };
  if (saved > 0) move(saved);
  $('[data-key="j"]').addEventListener("click", () => move(current + 1));
  $('[data-key="k"]').addEventListener("click", () => move(current - 1));
  $('[data-key="enter"]').addEventListener("click", () => $("a", rows[current]).click());
  rows.forEach((row, n) => $("a", row).addEventListener("click", () => move(n)));
}

// Accept turns on once an invoice is chosen, or every invoice in one AI suggestion is ticked.
const accept = $("[data-needs-pick]");
if (accept) {
  const form = $("#accept");
  const ready = () => {
    const sets = $$("[data-set]", form);
    if (!sets.length) return Boolean($("input[type=radio]:checked", form));
    const ticks = sets.map((s) => [$$("input:checked", s).length, $$("input", s).length]);
    const used = ticks.filter(([on]) => on);
    return used.length === 1 && used[0][0] === used[0][1];
  };
  const update = () => {
    accept.disabled = !ready();
    $("#first").classList.toggle("done", ready());
  };
  form.addEventListener("change", update);
  update();
}

// Edit: add up what's typed. The server checks everything again.
const edit = $("#edit");
if (edit) {
  const sum = $(".sum", edit);
  const cents = (text) => {
    const found = /^\$?(\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.(\d{2}))?$/.exec(text.trim());
    return found ? Number(found[1].replaceAll(",", "")) * 100 + Number(found[2] || 0) : 0;
  };
  const add = () => {
    const applied = $$("input.num", edit).reduce((all, i) => all + cents(i.value), 0);
    const credit = $$("[data-cents]:checked", edit).reduce((all, i) => all + Number(i.dataset.cents), 0);
    const left = Number(edit.dataset.paid) - applied;
    sum.hidden = false;
    sum.textContent =
      `Applied ${money(applied)}. Credit ${money(credit)}. ` +
      (left < 0 ? `That's ${money(-left)} more than the payment.` : `Left unapplied ${money(left)}.`);
    sum.classList.toggle("stopped", left < 0);
  };
  edit.addEventListener("input", add);
  add();
  $("#find")?.addEventListener("input", (event) => {
    const words = event.target.value.toLowerCase().split(/\s+/);
    for (const line of $$(".line", edit)) {
      line.hidden = !words.every((w) => line.dataset.find.includes(w)) && !$("input.num", line).value;
    }
  });
  $("#find")?.addEventListener("keydown", (event) => event.key === "Enter" && event.preventDefault());
}

// Decisions. If the answer never comes, ask whether it was saved. Never press again (§10).
const WAIT = 15000; // longer than the server's own limit, so the first try is over by then
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

async function send(form, submitter) {
  const box = form.closest("[data-ask]");
  const buttons = $$("button, a.button", box).filter((b) => !b.disabled);
  const freeze = (on) => {
    for (const b of buttons) b.tagName === "A" ? b.setAttribute("aria-disabled", on) : (b.disabled = on);
  };
  const body = new URLSearchParams(new FormData(form, submitter));
  freeze(true);
  try {
    const answer = await fetch(form.action, { method: "POST", body, signal: AbortSignal.timeout(WAIT) });
    if (answer.status < 500) {
      const page = await answer.text();
      if (answer.redirected) return show(answer.url);
      document.open();
      document.write(page);
      return document.close();
    }
  } catch {
    // No answer. It may have been saved anyway, so ask.
  }
  const posts = !/\/(reject|disagree|keep)$/.test(form.action);
  const note = $(".checking", box);
  note.hidden = false;
  note.textContent = posts ? "Checking whether this posted." : "Checking whether this was saved.";
  for (;;) {
    await wait(2000);
    try {
      const answer = await fetch(box.dataset.ask, { signal: AbortSignal.timeout(WAIT) });
      if (!answer.ok) continue;
      if ((await answer.json()).decided) return show(box.dataset.item);
      break;
    } catch {
      // Still no connection. Keep asking.
    }
  }
  note.textContent = posts
    ? "Nothing posted. You can press the button again."
    : "Nothing was saved. You can press the button again.";
  freeze(false);
}

function show(url) {
  const to = new URL(url, location.href);
  to.hash = "decide";
  if (to.pathname + to.search === location.pathname + location.search) {
    history.replaceState(null, "", to);
    return location.reload();
  }
  location.replace(to);
}

document.addEventListener("submit", (event) => {
  if (event.target.matches("[data-once]")) { // a double-click shouldn't use up two copies
    const button = $("button", event.target);
    button.disabled = true;
    setTimeout(() => (button.disabled = false), 5000);
  }
  if (!event.target.matches("[data-decision]")) return;
  event.preventDefault();
  send(event.target, event.submitter);
});
}
