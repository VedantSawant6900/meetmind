import os
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


def load_env(path: Path = BACKEND / ".env") -> None:
    """Load backend/.env. Real environment variables win, and empty lines count as not set."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        value = value.strip().strip("\"'")
        if separator and value and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip().removeprefix("export "), value)
