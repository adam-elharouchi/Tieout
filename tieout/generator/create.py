"""Make a month and save it. Callers get back where it went, never the answers."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from secrets import token_hex

from tieout import config
from tieout.generator.files import month_files
from tieout.generator.load import load
from tieout.generator.month import generate


@dataclass(frozen=True)
class Created:
    folder: Path
    copy_name: str
    summary: str


def month_folder(seed: int, month: date) -> Path:
    return Path("data") / f"seed-{seed}-{month:%Y-%m}"


def create_month(seed: int, month: date) -> Created:
    made = generate(seed, month)
    folder = month_folder(seed, month)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in month_files(made).items():
        # Copies made at the same moment share this folder. Each file appears whole, or not at all.
        part = folder / f".{name}.{token_hex(8)}"
        part.write_bytes(content)
        part.replace(folder / name)
    copy_name = load(config.database_url(), made, folder.name)
    payments = len(made.bank_file_second_copy)
    summary = f"{len(made.customers)} customers, {len(made.trips)} trips, {payments} payments"
    return Created(folder, copy_name, summary)
