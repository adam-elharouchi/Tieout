"""Cents as text. Amounts are whole cents everywhere else."""


def dollars(cents: int) -> str:
    text = f"{abs(cents) // 100:,}.{abs(cents) % 100:02}"
    return f"({text})" if cents < 0 else text
