import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # makerhub/
PATTERN = re.compile(
    r"""(==|!=)\s*["'](cn|global)["']|["'](cn|global)["']\s*(==|!=)|\bin\s*[\(\[\{]\s*["'](cn|global)["']"""
)


def test_no_site_branches_outside_profiles():
    offenders = []
    for path in [*ROOT.rglob("*.py"), *ROOT.rglob("*.mjs")]:
        rel = path.relative_to(ROOT).as_posix()
        if (
            rel == "sites/profiles.py"
            or rel.startswith("tests/")
            or "/tests/" in rel
            or rel.startswith("alembic/")
        ):
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if PATTERN.search(line):
                offenders.append(f"{rel}:{no}: {line.strip()}")
    assert offenders == []
