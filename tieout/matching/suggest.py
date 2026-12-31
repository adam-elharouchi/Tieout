"""Rule 5: turn a saved AI answer into a suggestion, if it passes the checks (DESIGN.md §4.5, §10).

Nothing here calls the AI. `python -m tieout.suggest` does that, once, and saves the answers as
files. Invariant I7: the only tables this writes to are suggestions and suggestion_lines.
"""

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import psycopg

from tieout.matching.evidence import invoice_facts, invoice_states, payment
from tieout.matching.rules import Applied, Suggestion, decide, sets_that_fit

ANSWERS = Path(__file__).parent / "answers"


@dataclass(frozen=True)
class OpenInvoice:
    invoice_id: str
    school: str
    month: str
    owes_cents: int


@dataclass(frozen=True)
class Question:
    """Everything the AI sees: the payment, its note and that customer's open invoices."""

    payer_name: str
    paid_on: str
    amount_cents: int
    note: str
    invoices: tuple[OpenInvoice, ...]

    @property
    def text(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @property
    def key(self) -> str:
        """The same question in another copy of the month has the same key."""
        return hashlib.sha256(self.text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Answer:
    lines: tuple[tuple[str, int], ...]  # invoice number and cents, exactly as the AI gave them
    quote: str
    reason: str


def read_answer(data: object) -> Answer:
    """Raises ValueError unless it has exactly the right shape. The content isn't checked here."""
    if not isinstance(data, dict) or set(data) != {"invoices", "quote", "reason"}:
        raise ValueError("The answer doesn't have the right fields.")
    if not isinstance(data["quote"], str) or not isinstance(data["reason"], str):
        raise ValueError("The quote and the reason have to be text.")
    if not isinstance(data["invoices"], list):
        raise ValueError("The invoices have to be a list.")
    lines = []
    for x in data["invoices"]:
        if (
            not isinstance(x, dict)
            or set(x) != {"invoice_id", "amount_cents"}
            or not isinstance(x["invoice_id"], str)
            or type(x["amount_cents"]) is not int
        ):
            raise ValueError("Each invoice needs a number and a whole number of cents.")
        lines.append((x["invoice_id"], x["amount_cents"]))
    return Answer(tuple(lines), data["quote"], data["reason"])


def check(question: Question, answer: Answer) -> tuple[Suggestion, ...]:
    """What to show, or nothing. Two or more means nothing is preselected."""
    reason = " ".join(answer.reason.split())
    if not reason or not _in_note(answer.quote, question.note):
        return ()
    if any(not _in_note(q, question.note) for q in re.findall(r'["“]([^"“”]*)["”]', reason)):
        return ()

    owes = {x.invoice_id: x.owes_cents for x in question.invoices}
    times = Counter(number for number, _ in answer.lines)
    kept = {
        number: cents
        for number, cents in answer.lines
        if times[number] == 1 and 0 < cents <= owes.get(number, 0)
    }
    if not kept:
        return ()
    says = f'The note says "{" ".join(answer.quote.split())}".'
    left = question.amount_cents - sum(kept.values())
    if left == 0 and len(kept) == len(answer.lines):
        return (Suggestion(_applied(kept), f"{says} {reason}"),)

    # The AI's reason explains its own answer, not this one, so it isn't shown.
    others = {n: cents for n, cents in owes.items() if n not in times}
    if left == 0:
        fits: list[tuple[str, ...]] = [()]
    else:
        fits = sets_that_fit(left, others, at_least=1) if left > 0 else []
    why = (
        f"{says} Part of the AI's answer was wrong and was left out."
        " What's shown here adds up to exactly this payment."
    )
    return tuple(Suggestion(_applied(kept | {n: others[n] for n in fit}), why) for fit in fits)


def _in_note(quote: str, note: str) -> bool:
    """Whole words, in order. Capital letters and spacing don't matter."""
    words = " ".join(quote.casefold().split())
    text = " ".join(note.casefold().split())
    return bool(words) and re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text) is not None


def _applied(lines: dict[str, int]) -> tuple[Applied, ...]:
    return tuple(Applied(number, lines[number]) for number in sorted(lines))


# Saved answers: one file for each question


def save_answer(question: Question, answer: Answer, model: str, folder: Path = ANSWERS) -> None:
    """The file appears complete or not at all, so a run that dies partway loses nothing."""
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{"invoice_id": n, "amount_cents": cents} for n, cents in answer.lines]
    content = {
        "model": model,
        "question": asdict(question),
        "answer": {"invoices": lines, "quote": answer.quote, "reason": answer.reason},
    }
    unfinished = folder / f"{question.key}.tmp"
    unfinished.write_text(json.dumps(content, indent=2) + "\n")
    unfinished.replace(folder / f"{question.key}.json")


def saved_answer(question: Question, folder: Path = ANSWERS) -> Answer | None:
    path = folder / f"{question.key}.json"
    return read_answer(json.loads(path.read_text())["answer"]) if path.exists() else None


# The database


@dataclass
class Used:
    suggested: int = 0
    failed: int = 0
    missing: list[Question] = field(default_factory=list)


def use_saved_answers(conn: psycopg.Connection, copy_id: int, folder: Path = ANSWERS) -> Used:
    """Add a suggestion to each waiting payment with a saved answer. Running it again is safe."""
    used = Used()
    waiting = conn.execute(
        "SELECT i.id FROM items i JOIN payments p ON p.copy_id = i.copy_id AND p.item_id = i.id"
        " WHERE i.copy_id = %s AND i.state = 'queue' AND i.round = 1 ORDER BY i.id",
        (copy_id,),
    ).fetchall()
    for (item_id,) in waiting:
        with conn.transaction():
            question = _question(conn, copy_id, item_id)
            if question is None:
                continue
            answer = saved_answer(question, folder)
            if answer is None:
                used.missing.append(question)
                continue
            found = check(question, answer)
            for s in found:
                _save(conn, copy_id, item_id, s)
            used.suggested += bool(found)
            used.failed += not found
    return used


def _question(conn: psycopg.Connection, copy_id: int, item_id: int) -> Question | None:
    """None unless it's still the AI's turn: undecided, no suggestion, and no fixed rule fits."""
    row = conn.execute(
        "SELECT b.payer_name, b.paid_on FROM items i JOIN payments p"
        "   ON p.copy_id = i.copy_id AND p.item_id = i.id"
        " JOIN bank_lines b"
        "   ON b.copy_id = p.copy_id AND b.file_id = p.file_id AND b.line_no = p.line_no"
        " WHERE i.copy_id = %s AND i.id = %s AND i.state = 'queue' AND i.round = 1"
        "   AND NOT EXISTS (SELECT 1 FROM suggestions s"
        "     WHERE s.copy_id = i.copy_id AND s.item_id = i.id)"
        " FOR UPDATE OF i",
        (copy_id, item_id),
    ).fetchone()
    if row is None:
        return None
    paid = payment(conn, copy_id, item_id)
    books = invoice_states(conn, copy_id, with_missed=False)
    if decide(paid, books).rule != 5:
        return None
    mine = sorted(
        n for n, x in books.items() if x.customer_id == paid.customer_id and x.open_cents > 0
    )
    facts = invoice_facts(conn, copy_id, mine)
    invoices = tuple(
        OpenInvoice(n, facts[n].school, f"{facts[n].sent:%B %Y}", books[n].open_cents) for n in mine
    )
    return Question(row[0], row[1].isoformat(), paid.amount_cents, paid.note, invoices)


def _save(conn: psycopg.Connection, copy_id: int, item_id: int, s: Suggestion) -> None:
    row = conn.execute(
        "INSERT INTO suggestions (copy_id, item_id, rule_no, reason) VALUES (%s, %s, 5, %s)"
        " RETURNING id",
        (copy_id, item_id, s.reason),
    ).fetchone()
    assert row is not None
    for x in s.lines:
        conn.execute(
            "INSERT INTO suggestion_lines VALUES (%s, %s, %s, %s, 0)",
            (copy_id, row[0], x.invoice_id, x.cents),
        )
