from __future__ import annotations
import os
from dataclasses import dataclass
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Use python-dotenv when installed; otherwise a minimal KEY=VALUE parser.

    Never overrides variables already present in the environment.
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except ModuleNotFoundError:
        pass
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")


OVERRIDES_PATH = ROOT / "config" / "dashboard_overrides.yaml"


def load_overrides() -> dict:
    """Dashboard-saved edits, merged on top of settings.yaml at every load.

    Kept in a separate file so the commented settings.yaml is never mangled.
    """
    if not OVERRIDES_PATH.exists():
        return {}
    try:
        return yaml.safe_load(OVERRIDES_PATH.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError):
        return {}


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def save_override(group: str, key: str, value) -> None:
    """Persist one dashboard edit (group '' = top level)."""
    ov = load_overrides()
    if group:
        ov.setdefault(group, {})[key] = value
    else:
        ov[key] = value
    OVERRIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    OVERRIDES_PATH.write_text(yaml.safe_dump(ov, sort_keys=False), encoding="utf-8")
    OVERRIDES_PATH.chmod(0o600)


def settings() -> dict:
    override = os.getenv("DHANFLIP_CONFIG")
    src = Path(override) if override else ROOT / "config/settings.yaml"
    with src.open(encoding="utf-8") as f:
        d = yaml.safe_load(f)
    d = _deep_merge(d, load_overrides())
    if d["timeframe_minutes"] != 3:
        raise ValueError("Only 3-minute candles are supported in this build")
    return d


def secrets() -> tuple[str, str]:
    return os.getenv("DHAN_CLIENT_ID", "").strip(), os.getenv(
        "DHAN_ACCESS_TOKEN", ""
    ).strip()


def save_credentials_to_env(
    env_path: Path, client_id: str | None = None, token: str | None = None
) -> None:
    """Update DHAN_CLIENT_ID/DHAN_ACCESS_TOKEN in .env, preserving other lines.

    None or empty values are left untouched. File mode 0600.
    """
    updates = {}
    if client_id is not None and str(client_id).strip():
        updates["DHAN_CLIENT_ID"] = str(client_id).strip()
    if token is not None and str(token).strip():
        updates["DHAN_ACCESS_TOKEN"] = str(token).strip()
    if not updates:
        raise ValueError("Nothing to save (empty client id/token)")
    lines = (
        env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    )
    out, seen = [], set()
    for ln in lines:
        key = ln.partition("=")[0].strip() if "=" in ln else ""
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(ln)
    for key, val in updates.items():
        if key not in seen:
            out.append(f"{key}={val}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    env_path.chmod(0o600)


def save_token_to_env(env_path: Path, token: str) -> None:
    """Write DHAN_ACCESS_TOKEN into .env, preserving other lines; mode 0600."""
    if not str(token).strip():
        raise ValueError("Empty token")
    save_credentials_to_env(env_path, token=token)
