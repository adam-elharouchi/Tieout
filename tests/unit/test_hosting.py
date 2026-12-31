"""The live site can't call the AI, and gets only the app's login (DESIGN.md §9.1, §9.3)."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tieout.db.logins import login

ROOT = Path(__file__).parents[2]
OWNER = "postgresql://owner:hunter2@ep-calm-1.us-east-1.aws.neon.tech/neondb?sslmode=require"


def test_the_site_never_loads_the_ai_code() -> None:
    code = (
        "import sys; from tieout.web.app import create_app; create_app();"
        "print([m for m in sys.modules if m.startswith('google') or m == 'tieout.suggest'])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_the_site_gets_one_secret() -> None:
    settings = re.findall(r"- key: (\w+)", (ROOT / "render.yaml").read_text())
    assert settings == ["TZ", "APP_DATABASE_URL"]


def test_the_job_never_gets_the_ai_key() -> None:
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        assert "GEMINI" not in path.read_text()
        assert "tieout.suggest" not in path.read_text()


def test_the_health_check_leaves_the_database_asleep() -> None:
    assert "healthCheckPath: /static/" in (ROOT / "render.yaml").read_text()


def test_a_new_login_keeps_the_database_and_changes_the_person() -> None:
    made = login(OWNER + "\n", "tieout_app")
    assert re.fullmatch(
        r"postgresql://tieout_app:[\w-]{43}@ep-calm-1\.us-east-1\.aws\.neon\.tech/neondb"
        r"\?sslmode=require",
        made,
    )
    assert made != login(OWNER, "tieout_app")


@pytest.mark.parametrize(
    "bad", ["", "hunter2", OWNER.replace("ep-calm-1", "ep-calm-1-pooler"), "https://a:hunter2@b/c"]
)
def test_a_wrong_login_is_refused_without_repeating_it(bad: str) -> None:
    with pytest.raises(ValueError) as why:
        login(bad, "tieout_app")
    assert "hunter2" not in str(why.value)
