from datetime import date

import pytest

from tieout.bank import BadFile, BankLine, parse

HEADER = "bank_ref,payer_name,paid_on,amount_cents,note\n"


def test_reads_a_line_exactly_as_sent() -> None:
    content = (HEADER + 'BK1, Mill Schools ,2026-11-04,1666000,"INV-1, less 2 days"\n').encode()
    assert parse(content) == [
        BankLine("BK1", " Mill Schools ", date(2026, 11, 4), 1_666_000, "INV-1, less 2 days")
    ]


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("BK1,Mill,2026-11-04,166.60,\n", "Payment 1 has the amount '166.60'"),
        ("BK1,Mill,2026-11-04,-5,\n", "Payment 1 has the amount '-5'"),
        ("BK1,Mill,2026-11-04,0,\n", "Payment 1 has the amount '0'"),
        ("BK1,Mill,2026-11-04,5,\nBK2,Mill,11/04/2026,5,\n", "Payment 2 has the date"),
        (",Mill,2026-11-04,5,\n", "Payment 1 has no bank reference"),
        ("BK1,Mill,2026-11-04,5\n", "Payment 1 has the wrong number"),
        ("BK1,Mill,2026-11-04,5,a,b\n", "Payment 1 has the wrong number"),
        ('BK1,Mill,2026-11-04,5,"cut off', "can't be read"),
    ],
)
def test_one_bad_line_refuses_the_whole_file(body: str, why: str) -> None:
    with pytest.raises(BadFile, match=why):
        parse((HEADER + body).encode())


@pytest.mark.parametrize("content", [b"", b"ref,amount\nBK1,5\n", b"\xff\xfe"])
def test_other_files_are_refused(content: bytes) -> None:
    with pytest.raises(BadFile):
        parse(content)
