import os
import json
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o")

OPENAI_VL_API_KEY = os.getenv("OPENAI_VL_API_KEY", "") or OPENAI_API_KEY
OPENAI_VL_BASE_URL = os.getenv("OPENAI_VL_BASE_URL", "") or OPENAI_BASE_URL
OPENAI_VL_MODEL = os.getenv("OPENAI_VL_MODEL", "gpt-4o")

OPENAI_MAX_TOKENS = int(os.getenv("OPENAI_MAX_TOKENS", "16384"))

BIND_HOST = "127.0.0.1"
BIND_PORT = 8765

DATA_DIR = BASE_DIR / "data"
DEFAULT_GROUP = "default"

LLM_AVAILABLE = bool(OPENAI_API_KEY or OPENAI_VL_API_KEY)
MAX_UPLOAD_MB = 100


def get_group_dir(group: str) -> Path:
    g = group.strip() or DEFAULT_GROUP
    return DATA_DIR / g


def get_dirs(group: str) -> dict:
    gd = get_group_dir(group)
    return {
        "pdf": gd / "pdfs",
        "notes": gd / "notes",
        "backup": gd / "notes" / ".backup",
        "assets": gd / "notes" / "assets",
        "index": gd / "index",
        "manifest": gd / "manifest.json",
    }


def ensure_dirs(group: str) -> dict:
    dirs = get_dirs(group)
    for key, d in dirs.items():
        if key != "manifest":
            d.mkdir(parents=True, exist_ok=True)
    return dirs


def list_groups() -> list[str]:
    if not DATA_DIR.exists():
        return []
    return sorted(
        d.name for d in DATA_DIR.iterdir()
        if d.is_dir() and (d / "manifest.json").exists()
    )


# ── One-time migration: old flat structure → group structure ────────────────

def _migrate_old_data() -> None:
    old_pdfs = DATA_DIR / "pdfs"
    old_notes = DATA_DIR / "notes"
    old_index = DATA_DIR / "index"
    old_manifest = DATA_DIR / "manifest.json"

    if not old_pdfs.exists() and not old_manifest.exists():
        return

    default_group = DEFAULT_GROUP
    dirs = ensure_dirs(default_group)

    def safe_move(src: Path, dst: Path) -> None:
        if not src.exists():
            return
        if dst.exists():
            try:
                src.unlink()
            except OSError:
                pass
            return
        try:
            src.rename(dst)
        except (FileExistsError, OSError):
            pass

    if old_pdfs.exists():
        for f in list(old_pdfs.iterdir()):
            safe_move(f, dirs["pdf"] / f.name)
        try: old_pdfs.rmdir()
        except OSError: pass

    if old_index.exists():
        for f in list(old_index.iterdir()):
            safe_move(f, dirs["index"] / f.name)
        try: old_index.rmdir()
        except OSError: pass

    if old_notes.exists():
        for f in list(old_notes.iterdir()):
            dest = dirs["notes"] / f.name
            if f.is_dir():
                _move_tree(f, dest)
            else:
                safe_move(f, dest)
        try: old_notes.rmdir()
        except OSError: pass

    if old_manifest.exists():
        dest_manifest = dirs["manifest"]
        if not dest_manifest.exists():
            safe_move(old_manifest, dest_manifest)


def _move_tree(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for child in list(src.iterdir()):
        if child.is_dir():
            _move_tree(child, dst / child.name)
        else:
            dest = dst / child.name
            if not dest.exists():
                try:
                    child.rename(dest)
                except (FileExistsError, OSError):
                    pass
    try:
        src.rmdir()
    except OSError:
        pass


# Run migration on import
_migrate_old_data()
