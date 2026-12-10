from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

_SKIP_PARTS = ("node_modules", "dist", "__pycache__")


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Return the repository root or skip when running outside a checkout."""
    root = Path(__file__).resolve().parents[3]
    if not (root / "VERSION").is_file():
        pytest.skip("not a repository checkout")
    return root


def read_text(root: Path, rel: str) -> str:
    """Read a repository-relative UTF-8 text file."""
    return (root / rel).read_text(encoding="utf-8")


def load_yaml(root: Path, rel: str) -> dict:
    """Load a repository-relative YAML file with safe_load."""
    data = yaml.safe_load(read_text(root, rel))
    return data if isinstance(data, dict) else {}


def _is_skipped(path: Path) -> bool:
    return any(part in _SKIP_PARTS or part.startswith(".venv") for part in path.parts)


def iter_files(root: Path, rels: tuple[str, ...], suffixes: tuple[str, ...]) -> Iterator[Path]:
    """Recursively yield files under rels matching suffixes, skipping build/venv dirs."""
    for rel in rels:
        target = root / rel
        if not target.exists():
            continue
        if target.is_file():
            if target.suffix in suffixes and not _is_skipped(target):
                yield target
            continue
        for path in sorted(target.rglob("*")):
            if path.is_file() and path.suffix in suffixes and not _is_skipped(path):
                yield path
