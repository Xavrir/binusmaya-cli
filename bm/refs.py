import json
import os
from pathlib import Path

CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "bm" / "refs.json"


def _load() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except Exception:
        return {}


def save(prefix: str, items: list[dict]) -> list[str]:
    """Replace all refs with this prefix (a, t, c) and return the new names."""
    data = {k: v for k, v in _load().items() if not k.startswith(prefix)}
    names = []
    for i, item in enumerate(items, 1):
        name = f"{prefix}{i}"
        data[name] = item
        names.append(name)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(data))
    return names


def get(name: str, prefix: str) -> dict:
    item = _load().get(name.lower())
    if not item or not name.lower().startswith(prefix):
        what = {"a": "bm assessments", "t": "bm forum COURSE", "c": "bm thread REF"}[prefix]
        raise SystemExit(f"bm: unknown ref '{name}'. Run `{what}` first to get refs like {prefix}1.")
    return item


def clear() -> None:
    try:
        CACHE.unlink()
    except FileNotFoundError:
        pass
