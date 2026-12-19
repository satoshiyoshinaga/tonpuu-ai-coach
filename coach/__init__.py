"""Local East-only (Tonpuu) Riichi Mahjong AI review & Gemini coaching toolkit."""
from __future__ import annotations

import os
from pathlib import Path

_PATH_ENV_KEYS = frozenset(
    {
        "TONPUU_DATA_DIR",
        "AKOCHAN_TACTICS_PATH",
        "MIKIRI_CLI",
        "MIKIRI_MODEL",
        "MORTAL_MODEL",
        "MORTAL_GRP_MODEL",
    }
)


def load_dotenv_defaults(
    start_dir: Path | None = None,
    env_file: Path | None = None,
) -> Path | None:
    """Load KEY=VALUE pairs from an explicit or local .env without overriding existing env vars.

    Relative paths in path-typed keys are resolved relative to the .env file's directory
    so external workspaces can install tonpuu-ai-coach editable and keep their own .env.
    Set TONPUU_NO_DOTENV=1 to disable automatic .env loading (e.g. in isolated tests).
    """
    if env_file is None and start_dir is None and os.environ.get("TONPUU_NO_DOTENV") == "1":
        return None

    candidates: list[Path] = []
    if env_file is not None:
        candidates.append(Path(env_file))
    explicit_env = os.environ.get("TONPUU_ENV_FILE")
    if explicit_env:
        candidates.append(Path(explicit_env))
    if start_dir is not None:
        candidates.append(Path(start_dir) / ".env")
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path(__file__).resolve().parent.parent / ".env")

    seen: set[Path] = set()
    for env_path in candidates:
        try:
            resolved = env_path.expanduser().resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        env_dir = resolved.parent
        for raw_line in resolved.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if not key or key in os.environ:
                continue
            if key in _PATH_ENV_KEYS and val and not Path(val).is_absolute():
                val = str((env_dir / val).resolve())
            os.environ[key] = val
        return resolved
    return None


load_dotenv_defaults()
