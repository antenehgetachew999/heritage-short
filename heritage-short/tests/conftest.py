from pathlib import Path


def fixture_path(name: str) -> Path:
    return Path("tests/fixtures") / name
