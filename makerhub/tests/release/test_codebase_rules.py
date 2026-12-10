import re
from pathlib import Path

from .conftest import iter_files

SRC = ("makerhub", "webui/src", "scripts", "docker")
SUFFIXES = (".py", ".mjs", ".js", ".vue", ".sh")
SITE_BRANCH = re.compile(
    r"""(site|platform|key|site_key)\s*(==|!=|===|!==)\s*['"](cn|global)['"]"""
)
BANNED = re.compile(
    r"cv2|opencv|captcha_vision|solve_click|auto_verify|self_update|makerhub_json_state"
    r"|turnstile.*click|geetest.*(solve|recogn)",
    re.I,
)
ALLOW_SITE = ("makerhub/sites/profiles.py", "makerhub/tests/")
ALLOW_BANNED = (
    "makerhub/core/deploy_guard.py",
    "makerhub/migration/",
    "makerhub/tests/release/",
    "makerhub/tests/core/test_deploy_guard.py",
    "makerhub/tests/migration/",
)


def _rel(root: Path, f: Path) -> str:
    return f.relative_to(root).as_posix()


def _is_webui_test(rel: str) -> bool:
    return rel.startswith("webui/src/") and (rel.endswith(".test.js") or rel.endswith(".spec.js"))


def oversized_files(root: Path, limit: int = 800) -> list[str]:
    hits: list[str] = []
    for f in iter_files(root, SRC, SUFFIXES):
        rel = _rel(root, f)
        lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
        if len(lines) > limit:
            hits.append(f"{rel}:{len(lines)}")
    return sorted(hits)


def site_branch_hits(root: Path) -> list[str]:
    hits: list[str] = []
    for f in iter_files(root, SRC, SUFFIXES):
        rel = _rel(root, f)
        if rel.startswith(ALLOW_SITE) or _is_webui_test(rel):
            continue
        for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            if SITE_BRANCH.search(line):
                hits.append(f"{rel}:{lineno}")
    return sorted(hits)


def banned_token_hits(root: Path) -> list[str]:
    hits: list[str] = []
    for f in iter_files(root, SRC, SUFFIXES):
        rel = _rel(root, f)
        if rel.startswith(ALLOW_BANNED):
            continue
        for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            if BANNED.search(line):
                hits.append(f"{rel}:{lineno}")
    return sorted(hits)


def test_scanners_detect_violations(tmp_path):
    (tmp_path / "makerhub/x").mkdir(parents=True)
    (tmp_path / "makerhub/x/big.py").write_text("x = 1\n" * 801)
    (tmp_path / "makerhub/x/branch.py").write_text('if site == "cn":\n    pass\n')
    (tmp_path / "makerhub/x/vision.py").write_text("import cv2\n")
    assert oversized_files(tmp_path) == ["makerhub/x/big.py:801"]
    assert site_branch_hits(tmp_path) == ["makerhub/x/branch.py:1"]
    assert banned_token_hits(tmp_path) == ["makerhub/x/vision.py:1"]


def test_no_file_over_800_lines(repo_root):
    assert oversized_files(repo_root) == []


def test_no_site_branches_outside_profiles(repo_root):
    assert site_branch_hits(repo_root) == []


def test_no_auto_verification_or_self_update(repo_root):
    assert banned_token_hits(repo_root) == []
