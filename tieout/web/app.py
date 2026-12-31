"""The queue, item, aging, scorecard and ledger pages (DESIGN.md §1.1, §5, §7.4, §8, §10).

Run with: flask --app tieout.web.app run --port 5003
/t/<code>/ shows the copy behind that link. The plain address shows the read-only month (§9.2).
On your own computer it shows the newest month you made instead, or the one named in TIEOUT_COPY.
"""

import os
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import date

import psycopg
from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import NotFound
from werkzeug.wrappers import Response as BaseResponse

from tieout import config, review
from tieout.bank import partial_files
from tieout.ledger.invariants import open_invoices, totals
from tieout.ledger.posting import PostingRefused
from tieout.matching.rules import Applied
from tieout.money import dollars
from tieout.reports import aging, export, scorecard
from tieout.review import Outcome
from tieout.web import forms, pages, reports

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CLERKS = tuple(f"clerk-{n}" for n in range(1, 6))
Conn = psycopg.Connection
Page = str | tuple[str, int] | BaseResponse
HERE = ("localhost", "127.0.0.1", "::1")  # a database on the same computer
CODE = re.compile(r"[A-Za-z0-9_-]{43}")
READ_ONLY = "This month is finished, so nothing in it can be changed."


class BadLink(NotFound):
    """Never made, or switched off. The page says the same thing for both."""

    description = "This link doesn't work. Check that you copied all of it."


class Links:
    """Moves /t/<code> out of the path, so every page and link works the same under it."""

    def __init__(self, site: Callable[..., Iterable[bytes]]) -> None:
        self.site = site

    def __call__(self, environ: dict, start: Callable) -> Iterable[bytes]:
        if found := re.fullmatch(r"(/t/([^/]*))(/.*)?", environ.get("PATH_INFO", ""), re.DOTALL):
            environ["tieout.code"] = found[2]
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + found[1]
            environ["PATH_INFO"] = found[3] or "/"
        return self.site(environ, start)


def create_app(url: str | None = None, copy: str | None = None, limit: str = "8s") -> Flask:
    app = Flask(__name__)
    app.wsgi_app = Links(app.wsgi_app)  # type: ignore[method-assign]
    app.add_template_filter(dollars, "money")
    app.add_template_filter(pages.day, "day")
    app.add_template_filter(pages.short_day, "short_day")

    @contextmanager
    def books() -> Iterator[tuple[Conn, int]]:
        """A connection and the copy to show. The read-only month's connection can't write.

        The time limit is shorter than the browser's wait, so when the page asks whether something
        posted, the first try is already over (§10).
        """
        with connect() as conn:
            copy_id, g.purpose = which(conn)
            if g.purpose == "read_only":
                conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            yield conn, copy_id

    def connect() -> Conn:
        return psycopg.connect(
            url or config.app_database_url(),
            autocommit=True,
            connect_timeout=5,
            options=f"-c transaction_timeout={limit}",
        )

    def which(conn: Conn) -> tuple[int, str | None]:
        code = request.environ.get("tieout.code")
        if code is not None:
            if not CODE.fullmatch(code):
                raise BadLink
            # A visitor's link works once "Try it" has given it out. A tester's works right away.
            row = conn.execute(
                "SELECT id, purpose, handed_out_at FROM copies WHERE link_code = %s"
                " AND (purpose = 'tester' OR handed_out_at IS NOT NULL)",
                (code,),
            ).fetchone()
            if row is None:
                raise BadLink
            if row[2] is None:
                conn.execute(
                    "UPDATE copies SET handed_out_at = now()"
                    " WHERE id = %s AND handed_out_at IS NULL",
                    (row[0],),
                )
            return row[0], row[1]
        row = conn.execute(
            "SELECT id, purpose FROM copies WHERE CASE WHEN %(n)s::text IS NOT NULL"
            " THEN name = %(n)s ELSE purpose = 'read_only' OR (purpose IS NULL AND %(here)s) END"
            " ORDER BY id DESC LIMIT 1",
            {
                "n": copy or os.environ.get("TIEOUT_COPY"),
                "here": conn.info.host in HERE or conn.info.host.startswith("/"),
            },
        ).fetchone()
        if row is None:
            abort(404, "There's no month to show yet.")
        return row[0], row[1]

    def show(template: str, conn: Conn, copy_id: int, **values: object) -> str:
        return render_template(
            template,
            books=totals(conn, copy_id),
            partial=partial_files(conn, copy_id),
            clerk=clerk(),
            clerks=CLERKS,
            read_only=g.purpose == "read_only",
            visiting=g.purpose == "visitor",
            has_copy="try" in request.cookies,
            all_in_use="full" in request.args,
            **values,
        )

    def clerk() -> str | None:
        name = request.cookies.get("clerk")
        return name if name in CLERKS and g.get("purpose") != "read_only" else None

    def show_item(
        conn: Conn,
        copy_id: int,
        item_id: int,
        problem: str = "",
        typed: tuple[dict[str, str], set[str]] | None = None,
        editing: bool = False,
    ) -> str:
        page = pages.item(conn, copy_id, item_id)
        if page is None:
            abort(404, "There's no such item.")
        lines = None
        if editing and page.payment and page.waiting:
            choices = pages.choosable(conn, copy_id, item_id)
            lines = pages.edit_lines(conn, copy_id, page, choices, typed)
        return show("item.html", conn, copy_id, item=page, edit=lines, problem=problem)

    def decided(item_id: int, act: Callable[[Conn, int, int, str], Outcome]) -> Page:
        """Do what was pressed, then show the item. A second press shows the first result."""
        by, round_no = clerk(), request.form.get("round", type=int)
        with books() as (conn, copy_id):
            if g.purpose == "read_only":
                return show_item(conn, copy_id, item_id, READ_ONLY), 403
            if by is None or round_no is None:
                return show_item(conn, copy_id, item_id, "Pick who you are first."), 409
            if made := review.decision(conn, copy_id, item_id, round_no):
                return after(item_id, made.by, by)
            try:
                outcome = act(conn, copy_id, round_no, by)
            except (PostingRefused, forms.NotReady) as why:
                # Someone may have decided it between the check above and now.
                if made := review.decision(conn, copy_id, item_id, round_no):
                    return after(item_id, made.by, by)
                editing = request.endpoint == "edit"
                return show_item(conn, copy_id, item_id, str(why), typed(), editing), 409
        return after(item_id, outcome.decision.by, by)

    def after(item_id: int, decided_by: str, me: str) -> BaseResponse:
        beaten = decided_by if decided_by != me else None
        return redirect(url_for("item", item_id=item_id, first=beaten), 303)

    def typed() -> tuple[dict[str, str], set[str]] | None:
        if request.endpoint != "edit":
            return None
        amounts = {
            k.removeprefix("amount-"): v for k, v in request.form.items() if k.startswith("amount-")
        }
        return amounts, set(request.form.getlist("trip"))

    @app.get("/")
    def home() -> BaseResponse:
        return redirect(url_for("queue"))

    @app.post("/try")
    def try_it() -> BaseResponse:
        """Give this browser its own copy, or take it back to the one it has (§9.2)."""
        if "tieout.code" in request.environ:
            abort(404, "There's no such page.")
        mine = request.cookies.get("try", "")
        with connect() as conn:
            row = conn.execute(
                "SELECT link_code FROM copies WHERE link_code = %s AND purpose = 'visitor'"
                " AND handed_out_at IS NOT NULL",
                (mine if CODE.fullmatch(mine) else "",),
            ).fetchone()
            # Skipping locked rows means two visitors at the same moment get different copies.
            row = (
                row
                or conn.execute(
                    "UPDATE copies SET handed_out_at = now() WHERE id = (SELECT id FROM copies"
                    " WHERE purpose = 'visitor' AND link_code IS NOT NULL AND handed_out_at IS NULL"
                    " ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING link_code",
                ).fetchone()
            )
        if row is None:
            return redirect(url_for("queue", full=1), 303)
        response = redirect(f"{request.script_root}/t/{row[0]}/queue", 303)
        response.set_cookie(
            "try",
            row[0],
            max_age=30 * 86400,
            httponly=True,
            samesite="Lax",
            secure=request.is_secure,
        )
        return response

    @app.get("/queue")
    def queue() -> str:
        with books() as (conn, copy_id):
            rows = pages.queue(conn, copy_id)
            left = sum(not r.decided_today for r in rows)
            return show("queue.html", conn, copy_id, rows=rows, left=left)

    @app.get("/aging", endpoint="aging")
    def aging_page() -> str:
        with books() as (conn, copy_id), conn.transaction():
            # One snapshot, so a posting in between can't make the two totals look different.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            today = date.today()
            accounts = aging.age(open_invoices(conn, copy_id), today)
            sums = [sum(cents) for cents in zip(*(a.buckets for a in accounts), strict=True)]
            return show(
                "aging.html",
                conn,
                copy_id,
                accounts=accounts,
                buckets=aging.BUCKETS,
                sums=sums or [0] * len(aging.BUCKETS),
                today=today,
            )

    @app.get("/aging.xlsx")
    def aging_file() -> Response:
        with books() as (conn, copy_id), conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            today = date.today()
            invoices = open_invoices(conn, copy_id)
            receivable = totals(conn, copy_id).receivable
        data = export.workbook(aging.age(invoices, today), invoices, receivable, today)
        response = Response(data, mimetype=XLSX)
        response.headers["Content-Disposition"] = f"attachment; filename=aging-{today}.xlsx"
        return response

    @app.get("/scorecard", endpoint="scorecard")
    def scorecard_page() -> str:
        with books() as (conn, copy_id):
            row = conn.execute("SELECT name FROM copies WHERE id = %s", (copy_id,)).fetchone()
            assert row is not None
            saved = scorecard.saved(row[0])
            runs, rows = reports.measures(reports.live(conn, copy_id), saved)
            return show("scorecard.html", conn, copy_id, runs=runs, rows=rows, saved=saved)

    @app.get("/ledger")
    def ledger() -> str:
        with books() as (conn, copy_id):
            before = request.args.get("before", type=int)
            if before is not None and not 0 < before < 2**63:
                abort(404, "There are no such entries.")
            entries, older = reports.entries(conn, copy_id, before)
            return show(
                "ledger.html",
                conn,
                copy_id,
                balances=reports.balances(conn, copy_id),
                entries=entries,
                older=older,
                before=before,
            )

    @app.get("/item/<int:item_id>")
    def item(item_id: int) -> str:
        with books() as (conn, copy_id):
            first = request.args.get("first")
            problem = (
                f"{first} decided this first. Nothing from you was saved."
                if first in (*CLERKS, review.AUTO)
                else ""
            )
            editing = "edit" in request.args and clerk() is not None
            page = show_item(conn, copy_id, item_id, problem, editing=editing)
            if g.purpose != "read_only":
                conn.execute(
                    "INSERT INTO item_opens (copy_id, item_id) VALUES (%s, %s)"
                    " ON CONFLICT DO NOTHING",
                    (copy_id, item_id),
                )
            return page

    @app.get("/item/<int:item_id>/decided")
    def was_decided(item_id: int) -> Response:
        """The page asks this after a lost connection. It never decides anything."""
        with books() as (conn, copy_id):
            made = review.decision(conn, copy_id, item_id, request.args.get("round", 0, type=int))
            return jsonify(decided=made is not None, by=made.by if made else None)

    @app.post("/item/<int:item_id>/clerk")
    def pick_clerk(item_id: int) -> BaseResponse:
        name = request.form.get("clerk")
        if name not in CLERKS:
            abort(400, "Pick a name from the list.")
        response = redirect(url_for("item", item_id=item_id), 303)
        response.set_cookie(
            "clerk",
            name,
            max_age=30 * 86400,
            httponly=True,
            samesite="Lax",
            secure=request.is_secure,
        )
        return response

    @app.post("/item/<int:item_id>/accept")
    def accept(item_id: int) -> Page:
        def act(conn: Conn, copy_id: int, round_no: int, by: str) -> Outcome:
            page = pages.item(conn, copy_id, item_id)
            option = _chosen(page) if page else None
            if page is None or option is None:
                raise forms.NotReady("This suggestion has changed since you opened it. Look again.")
            if page.action:
                return review.accept_correction(
                    conn, copy_id, item_id, round_no, by, page.action, date.today()
                )
            return review.accept(conn, copy_id, item_id, round_no, by, option.lines, option.reason)

        return decided(item_id, act)

    @app.post("/item/<int:item_id>/edit")
    def edit(item_id: int) -> Page:
        def act(conn: Conn, copy_id: int, round_no: int, by: str) -> Outcome:
            page = pages.item(conn, copy_id, item_id)
            if page is None or page.payment is None or not page.waiting:
                raise forms.NotReady("This item isn't waiting for a decision.")
            found = typed()
            assert found is not None
            lines: list[Applied] = forms.edited(
                page.payment[2], pages.choosable(conn, copy_id, item_id), *found
            )
            reason = f"{by} chose the invoices and amounts"
            if page.live:
                return review.reverse_and_repost(
                    conn, copy_id, item_id, round_no, by, reason, lines
                )
            return review.accept(conn, copy_id, item_id, round_no, by, lines, reason)

        return decided(item_id, act)

    @app.post("/item/<int:item_id>/<any(reject, disagree, keep):kind>")
    def simple(item_id: int, kind: str) -> Page:
        do = {"reject": review.reject, "disagree": review.disagree, "keep": review.keep}[kind]
        return decided(item_id, lambda conn, c, round_no, by: do(conn, c, item_id, round_no, by))

    @app.post("/item/<int:item_id>/reverse")
    def undo(item_id: int) -> Page:
        def act(conn: Conn, copy_id: int, round_no: int, by: str) -> Outcome:
            reason = f"{by} found the posting was wrong"
            return review.reverse_and_repost(conn, copy_id, item_id, round_no, by, reason)

        return decided(item_id, act)

    @app.errorhandler(psycopg.errors.TransactionTimeout)
    @app.errorhandler(psycopg.OperationalError)
    def no_database(error: psycopg.Error) -> tuple[str, int]:
        app.logger.error("database: %s", error)
        return render_template("stopped.html", posting=request.method == "POST"), 503

    @app.errorhandler(BadLink)
    def bad_link(error: BadLink) -> tuple[str, int]:
        return render_template("missing.html", why=error.description, bare=True), 404

    @app.errorhandler(404)
    def not_found(error: Exception) -> tuple[str, int]:
        return render_template("missing.html", why=getattr(error, "description", "")), 404

    @app.after_request
    def never_cache(response: Response) -> Response:
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"  # Back shows what's true now
        if "tieout.code" in request.environ:
            response.headers["Referrer-Policy"] = "same-origin"  # the link is private
            response.headers["X-Robots-Tag"] = "noindex"
        return response

    return app


def _chosen(page: pages.ItemPage) -> pages.Option | None:
    """The suggestion the person accepted, or None if the page no longer offers it.

    For an AI suggestion, every invoice in one set has to be ticked, and nothing else (§8.2).
    """
    if page.pick == "each":
        ticks = set(request.form.getlist("tick"))
        for option in page.options:
            if ticks == {f"{option.key}:{c.invoice}" for c in option.choices}:
                return option
        if any(t.startswith(o.key) for t in ticks for o in page.options) or not ticks:
            raise forms.NotReady("Tick every invoice to turn on Accept.")
        return None
    key = request.form.get("option")
    if page.pick == "one" and not key:
        raise forms.NotReady("Choose an invoice to turn on Accept.")
    return next((o for o in page.options if o.key == key), None)


app = create_app()
