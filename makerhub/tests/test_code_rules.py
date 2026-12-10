import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = [ROOT / "makerhub", ROOT / "webui" / "src"]
SUFFIXES = {".py", ".mjs", ".js", ".vue", ".css"}


def _files():
    for base in SOURCE_DIRS:
        if base.exists():
            for p in base.rglob("*"):
                if p.suffix in SUFFIXES and "node_modules" not in p.parts and "dist" not in p.parts:
                    yield p


def test_no_file_over_800_lines():
    too_long = [
        str(p.relative_to(ROOT))
        for p in _files()
        if len(p.read_text(encoding="utf-8").splitlines()) > 800
    ]
    assert too_long == []


SITE_BRANCH = re.compile(r"""(==|!=)\s*["'](cn|global)["']|["'](cn|global)["']\s*(==|!=)""")


def test_no_site_branches_outside_profiles():
    allowed = {ROOT / "makerhub" / "sites" / "profiles.py"}
    offenders = [
        str(p.relative_to(ROOT))
        for p in _files()
        if p not in allowed and "tests" not in p.parts and SITE_BRANCH.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


FORBIDDEN = re.compile(
    r"\b" + "cv" + r"2\b|" + "open" + "cv|captcha_" + "vision|solve_" + "click_challenge"
)


def test_no_captcha_automation():
    offenders = [
        str(p.relative_to(ROOT))
        for p in _files()
        if "tests" not in p.parts and FORBIDDEN.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert ("open" + "cv") not in reqs
