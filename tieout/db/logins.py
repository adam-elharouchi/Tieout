"""Turn the live database's owner login into a new login for another user (DESIGN.md §9.1).

Reads the owner login and prints the new one, with a random password:
pbpaste | python -m tieout.db.logins | pbcopy
The next `python -m tieout.db.migrate` gives that user the password.
"""

import sys
from secrets import token_urlsafe
from urllib.parse import urlsplit

USERS = ("tieout_app", "tieout_eval")


def login(owner_url: str, user: str) -> str:
    """The same database, for another user. Error messages never repeat the login."""
    parts = urlsplit(owner_url.strip())
    if parts.scheme not in ("postgresql", "postgres") or not parts.password or not parts.hostname:
        raise ValueError("That isn't a database login. It starts with postgresql://")
    if "-pooler" in parts.hostname:
        raise ValueError("That's the pooled login. Turn off connection pooling and copy it again.")
    server = parts.netloc.rpartition("@")[2]
    return parts._replace(netloc=f"{user}:{token_urlsafe(32)}@{server}").geturl()


def main() -> int:
    user = sys.argv[1] if len(sys.argv) > 1 else USERS[0]
    if user not in USERS:
        print(f"Pick one of: {', '.join(USERS)}", file=sys.stderr)
        return 2
    try:
        print(login(sys.stdin.read(), user))
    except ValueError as why:
        print(why, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
