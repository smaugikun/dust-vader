"""What the program has learned about this robot, kept in settings.json."""

import json
import tempfile
from pathlib import Path
from typing import Any

FILE = Path(__file__).with_name("settings.json")


def load() -> dict[str, Any]:
    try:
        values = json.loads(FILE.read_bytes())
    except (OSError, ValueError):
        return {}
    return values if isinstance(values, dict) else {}


def save(**changes: Any) -> None:
    if FILE.exists():
        try:
            current = json.loads(FILE.read_bytes())
            if not isinstance(current, dict):
                raise ValueError
        except ValueError:
            raise OSError("Invalid settings.json. Back it up before resetting settings.") from None
    else:
        current = {}
    replace_json(FILE, current | changes)


def replace_json(path: Path, values: dict[str, Any]) -> None:
    """Write in the destination directory and replace only after a complete save."""
    data = json.dumps(values, indent=2, ensure_ascii=False).encode("utf-8")
    out = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
