"""Fixed, read-only local maintenance tasks for Persona's owner-triggered queue."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
from importlib import metadata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


APP_ROOT = Path(__file__).resolve().parent.parent
MASTER_TODO_FILE = APP_ROOT / "TODO.md"
MAX_TODO_BYTES = 512_000
MAX_TODO_ITEMS = 12
MAX_TODO_SECTIONS = 24
MAX_TODO_LINE_CHARS = 180
DB_QUERY_TIMEOUT_SECONDS = 8.0
MAX_REQUIREMENTS_BYTES = 65_536
MAX_REQUIREMENT_ROWS = 40
MAX_PIP_CHECK_MESSAGES = 8
MAX_INVENTORY_ENTRIES = 2_500
MAX_INVENTORY_FILES = 600
MAX_INVENTORY_LISTED_FILES = 120
MAX_INVENTORY_DEPTH = 7
INVENTORY_ALLOWED_SUFFIXES = frozenset({
    ".py", ".ps1", ".sh", ".md", ".html", ".css", ".js", ".json",
    ".swift", ".plist", ".entitlements", ".txt",
})
INVENTORY_EXCLUDED_DIRS = frozenset({
    ".git", ".venv", ".codex", "__pycache__", "node_modules", "dist", "build",
    "target", "coverage", "downloads", "backups", "data", "logs", "private",
    "vendor", "maintenance",
})
APPROVED_SOURCE_DIRS = ("app", "scripts", "tests", "web", "ios")
APPROVED_SOURCE_FILES = (
    "README.md", "TODO.md", "desktop_gui.py", "requirements.txt", "requirements-agent.txt",
)
APPROVED_DOC_FILES = (
    "docs/PERSONA_KNOWLEDGE_BASE.md", "docs/REA_PERSONA_BRIDGE_DESIGN.md",
)
APPROVED_DOC_DIR = "docs/persona-library/approved"

TODO_SUMMARY_JOB = "todo_summary"
DATABASE_INTEGRITY_JOB = "database_integrity_check"
DEPENDENCY_STATUS_JOB = "dependency_status"
APPROVED_SOURCE_INVENTORY_JOB = "approved_source_inventory"
REA_HEALTH_STATUS_JOB = "rea_health_status"
ALLOWED_READ_ONLY_JOB_TYPES = frozenset({
    TODO_SUMMARY_JOB,
    DATABASE_INTEGRITY_JOB,
    DEPENDENCY_STATUS_JOB,
    APPROVED_SOURCE_INVENTORY_JOB,
    REA_HEALTH_STATUS_JOB,
})
PROJECT_REQUIREMENTS_FILE = APP_ROOT / "requirements.txt"
REA_HEALTH_TIMEOUT_SECONDS = 90


def _clean_todo_line(value: str) -> str:
    value = re.sub(r"\b[A-Za-z]:\\[^\s`<>]+", "[local path]", value)
    value = re.sub(
        r"(?i)(api[_ -]?key|password|token)(\s*[:=]\s*)\S+",
        r"\1\2[redacted]",
        value,
    )
    return " ".join(value.split())[:MAX_TODO_LINE_CHARS]


def summarize_master_todo() -> dict[str, Any]:
    """Summarize the one project-root TODO file with bounded output."""
    if not MASTER_TODO_FILE.is_file():
        raise RuntimeError("The project master TODO file is missing.")
    raw = MASTER_TODO_FILE.read_bytes()
    if len(raw) > MAX_TODO_BYTES:
        raise RuntimeError("The project master TODO file exceeds the read limit.")
    text = raw.decode("utf-8-sig")

    completed = 0
    open_count = 0
    section_counts: dict[str, dict[str, int]] = {}
    current_section = "General"
    open_items: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", raw_line)
        if heading:
            current_section = _clean_todo_line(heading.group(1)) or "Untitled section"
            if current_section not in section_counts and len(section_counts) < MAX_TODO_SECTIONS:
                section_counts[current_section] = {"open": 0, "completed": 0}
            continue
        item = re.match(r"^\s*[-*]\s+\[([ xX])\]\s+(.+?)\s*$", raw_line)
        if not item:
            continue
        is_complete = item.group(1).lower() == "x"
        counts = section_counts.get(current_section)
        if counts is None and len(section_counts) < MAX_TODO_SECTIONS:
            counts = {"open": 0, "completed": 0}
            section_counts[current_section] = counts
        if is_complete:
            completed += 1
            if counts is not None:
                counts["completed"] += 1
        else:
            open_count += 1
            if counts is not None:
                counts["open"] += 1
            if len(open_items) < MAX_TODO_ITEMS:
                open_items.append({
                    "section": current_section[:100],
                    "item": _clean_todo_line(item.group(2)),
                })

    return {
        "state": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "completed_count": completed,
        "open_count": open_count,
        "sections": [
            {"section": name, **counts}
            for name, counts in section_counts.items()
        ],
        "open_items": open_items,
        "open_items_truncated": open_count > len(open_items),
        "read_limit_bytes": MAX_TODO_BYTES,
    }


def _configured_db_path(env_name: str, default: str) -> Path:
    path = Path(os.getenv(env_name, default))
    return path if path.is_absolute() else APP_ROOT / path


def _read_only_quick_check(label: str, path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"state": "missing", "quick_check": None, "size_bytes": None}
    started = time.monotonic()
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as conn:
            conn.execute("PRAGMA query_only=ON")
            deadline = started + DB_QUERY_TIMEOUT_SECONDS
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            rows = conn.execute("PRAGMA quick_check").fetchmany(6)
            messages = [str(row[0])[:240] for row in rows]
        healthy = messages == ["ok"]
        return {
            "state": "ok" if healthy else "issue",
            "quick_check": "ok" if healthy else messages,
            "size_bytes": path.stat().st_size,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
    except (sqlite3.Error, OSError, ValueError):
        # Do not return local paths, SQL text, or database content in task errors.
        return {
            "state": "error",
            "quick_check": "check could not complete",
            "size_bytes": path.stat().st_size if path.exists() else None,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }


def check_local_database_integrity() -> dict[str, Any]:
    """Run read-only quick checks and return metadata/counts, never row content."""
    sessions_path = _configured_db_path("SESSIONS_DB_PATH", "./data/sessions.sqlite3")
    usage_path = _configured_db_path("USAGE_DB_PATH", "./data/usage.sqlite3")
    sessions = _read_only_quick_check("sessions", sessions_path)
    usage = _read_only_quick_check("usage", usage_path)
    # Cloud usage storage is initialized lazily by cloud-budget operations.
    # In local-only mode, an absent usage DB is expected and must not be
    # reported as corruption or a failed integrity check.
    if usage["state"] == "missing" and os.getenv("AI_MODE", "").strip().casefold() == "local":
        usage = {"state": "not_required_local_mode", "quick_check": None, "size_bytes": None}

    note_counts: dict[str, int] | None = None
    if sessions["state"] == "ok":
        try:
            uri = sessions_path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as conn:
                conn.execute("PRAGMA query_only=ON")
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='persona_knowledge_notes'"
                ).fetchone()
                if exists:
                    note_counts = {"draft": 0, "approved": 0, "archived": 0}
                    for status, count in conn.execute(
                        "SELECT status, COUNT(*) FROM persona_knowledge_notes GROUP BY status"
                    ):
                        if status in note_counts:
                            note_counts[status] = int(count)
        except sqlite3.Error:
            note_counts = None

    checks_ok = sessions["state"] == "ok" and usage["state"] in {"ok", "not_required_local_mode"}
    return {
        "state": "ok" if checks_ok else "needs_attention",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "databases": {"sessions": sessions, "usage": usage},
        "knowledge_note_counts": note_counts,
        "content_read": False,
    }


def check_project_dependency_status() -> dict[str, Any]:
    """Compare fixed project requirements with installed metadata and run pip check."""
    if not PROJECT_REQUIREMENTS_FILE.is_file():
        raise RuntimeError("The project requirements file is missing.")
    raw = PROJECT_REQUIREMENTS_FILE.read_bytes()
    if len(raw) > MAX_REQUIREMENTS_BYTES:
        raise RuntimeError("The project requirements file exceeds the read limit.")
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement

    packages: list[dict[str, Any]] = []
    parse_issues = 0
    for line in raw.decode("utf-8-sig").splitlines():
        candidate = line.strip()
        if not candidate or candidate.startswith("#"):
            continue
        if candidate.startswith("-"):
            parse_issues += 1
            continue
        if len(packages) >= MAX_REQUIREMENT_ROWS:
            parse_issues += 1
            break
        try:
            requirement = Requirement(candidate)
            if requirement.marker and not requirement.marker.evaluate():
                continue
            try:
                installed = metadata.version(requirement.name)
            except metadata.PackageNotFoundError:
                installed = None
            matches = installed is not None and (
                not requirement.specifier
                or requirement.specifier.contains(installed, prereleases=True)
            )
            packages.append({
                "name": requirement.name[:100],
                "installed_version": installed[:80] if installed else None,
                "matches_requirement": bool(matches),
            })
        except Exception:
            # Do not echo raw requirement lines, which might contain private URLs.
            parse_issues += 1

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        pip_result = subprocess.run(
            [sys.executable, "-m", "pip", "check"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            creationflags=flags,
        )
        lines = [line.strip() for line in f"{pip_result.stdout}\n{pip_result.stderr}".splitlines() if line.strip()]
        messages = []
        for line in lines[:MAX_PIP_CHECK_MESSAGES]:
            line = re.sub(r"\b[A-Za-z]:\\[^\s`<>]+", "[local path]", line)
            line = re.sub(
                r"(?i)(api[_ -]?key|password|token)(\s*[:=]\s*)\S+",
                r"\1\2[redacted]",
                line,
            )
            messages.append(" ".join(line.split())[:220])
        pip_state = "ok" if pip_result.returncode == 0 else "issues"
        pip_check = {
            "state": pip_state,
            "exit_code": int(pip_result.returncode),
            "messages": messages,
            "messages_truncated": len(lines) > len(messages),
        }
    except subprocess.TimeoutExpired:
        pip_check = {"state": "timed_out", "exit_code": None, "messages": []}
    except OSError:
        pip_check = {"state": "unavailable", "exit_code": None, "messages": []}

    mismatches = sum(not item["matches_requirement"] for item in packages)
    healthy = mismatches == 0 and parse_issues == 0 and pip_check["state"] == "ok"
    return {
        "state": "ok" if healthy else "needs_attention",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "requirements_source": "project requirements.txt",
        "direct_requirement_count": len(packages),
        "mismatch_count": mismatches,
        "parse_issue_count": parse_issues,
        "packages": packages,
        "pip_check": pip_check,
        "changes_made": False,
    }


def _inventory_reparse_point(path: Path) -> bool:
    """Reject symbolic links and Windows reparse points without following them."""
    try:
        info = path.lstat()
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse_flag)


def inventory_approved_project_sources() -> dict[str, Any]:
    """List metadata for a fixed set of curated source paths; never read file contents."""
    root = APP_ROOT.resolve()
    found: dict[str, dict[str, Any]] = {}
    entries_seen = 0
    scan_truncated = False
    inaccessible_count = 0

    def add_file(path: Path) -> None:
        nonlocal scan_truncated, inaccessible_count
        if _inventory_reparse_point(path):
            return
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                return
            relative = path.relative_to(root).as_posix()
        except (OSError, ValueError):
            inaccessible_count += 1
            return
        if relative in found:
            return
        if len(found) >= MAX_INVENTORY_FILES:
            scan_truncated = True
            return
        found[relative] = {
            "path": relative,
            "size_bytes": int(info.st_size),
            "modified_at_utc": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(timespec="seconds"),
        }

    def walk(directory: Path, depth: int) -> None:
        nonlocal entries_seen, scan_truncated, inaccessible_count
        if depth > MAX_INVENTORY_DEPTH or _inventory_reparse_point(directory):
            return
        try:
            entries = []
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    entries.append(entry)
                    if len(entries) > MAX_INVENTORY_ENTRIES:
                        scan_truncated = True
                        break
            entries.sort(key=lambda entry: entry.name.casefold())
        except OSError:
            inaccessible_count += 1
            return
        for entry in entries:
            entries_seen += 1
            if entries_seen > MAX_INVENTORY_ENTRIES:
                scan_truncated = True
                return
            name = entry.name
            if name.startswith("."):
                continue
            path = Path(entry.path)
            if _inventory_reparse_point(path):
                continue
            try:
                is_directory = entry.is_dir(follow_symlinks=False)
                is_regular_file = entry.is_file(follow_symlinks=False)
            except OSError:
                inaccessible_count += 1
                continue
            if is_directory:
                if name.casefold() not in INVENTORY_EXCLUDED_DIRS:
                    walk(path, depth + 1)
                    if scan_truncated and entries_seen >= MAX_INVENTORY_ENTRIES:
                        return
            elif is_regular_file and path.suffix.casefold() in INVENTORY_ALLOWED_SUFFIXES:
                add_file(path)
                if scan_truncated and len(found) >= MAX_INVENTORY_FILES:
                    return

    for name in APPROVED_SOURCE_FILES:
        add_file(root / name)
    for name in APPROVED_DOC_FILES:
        add_file(root / name)
    for directory in APPROVED_SOURCE_DIRS:
        walk(root / directory, 0)
    walk(root / APPROVED_DOC_DIR, 0)

    files = sorted(found.values(), key=lambda item: item["path"].casefold())
    extensions: dict[str, int] = {}
    for item in files:
        suffix = Path(item["path"]).suffix.casefold() or "[no extension]"
        extensions[suffix] = extensions.get(suffix, 0) + 1
    listed = files[:MAX_INVENTORY_LISTED_FILES]
    return {
        "state": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scope": [*APPROVED_SOURCE_FILES, *APPROVED_DOC_FILES, *APPROVED_SOURCE_DIRS, APPROVED_DOC_DIR],
        "excluded": ["environment files", "keys/certificates", "databases", "backups", "logs", "downloads", "third-party packages", "unapproved folders"],
        "file_count": len(files),
        "listed_file_count": len(listed),
        "files": listed,
        "extensions": dict(sorted(extensions.items())),
        "total_source_bytes": sum(item["size_bytes"] for item in files),
        "listing_truncated": len(files) > len(listed),
        "scan_truncated": scan_truncated,
        "inaccessible_count": inaccessible_count,
        "file_contents_read": False,
        "network_used": False,
        "changes_made": False,
    }


def _sanitize_rea_initialize_result(result: Any) -> dict[str, Any]:
    """Keep only fixed, non-sensitive fields from the untrusted MCP handshake."""
    server_info = getattr(result, "server_info", None)
    name = str(getattr(server_info, "name", ""))[:80]
    version = str(getattr(server_info, "version", ""))[:80]
    protocol_version = str(getattr(result, "protocol_version", ""))[:80]
    if name.casefold() != "rea" or not version or not protocol_version:
        return {"state": "unexpected_server"}
    return {
        "state": "ok",
        "rea_version": version,
        "protocol_version": protocol_version,
    }


async def _rea_mcp_initialize() -> dict[str, Any]:
    """Start only the fixed Debian REA stdio server and initialize MCP."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    windows_root = os.environ.get("WINDIR", r"C:\Windows")
    wsl = Path(windows_root) / "System32" / "wsl.exe"
    if not wsl.is_file():
        raise FileNotFoundError("WSL launcher unavailable")
    server = StdioServerParameters(
        command=str(wsl),
        args=[
            "-d", "Debian", "--exec",
            "bash", "-lc",
            'exec "$HOME/.local/bin/node" "$HOME/.local/bin/rea" mcp',
        ],
    )
    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            # initialize() negotiates transport readiness only. Never list or call tools.
            result = await session.initialize()
            return _sanitize_rea_initialize_result(result)


def check_rea_health_status() -> dict[str, Any]:
    """Check REA's fixed MCP handshake without inspecting targets or tools."""
    started = time.monotonic()
    try:
        result = asyncio.run(asyncio.wait_for(
            _rea_mcp_initialize(), timeout=REA_HEALTH_TIMEOUT_SECONDS,
        ))
    except asyncio.TimeoutError:
        result = {"state": "unavailable", "failure_category": "timeout"}
    except FileNotFoundError:
        result = {"state": "unavailable", "failure_category": "wsl_launcher_missing"}
    except Exception:
        # Do not disclose command lines, local paths, stderr, or server instructions.
        result = {"state": "unavailable", "failure_category": "handshake_failed"}
    state = result.get("state", "unavailable")
    return {
        "state": state,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime": "Debian on WSL",
        "rea_version": result.get("rea_version"),
        "mcp_transport": "connected" if state == "ok" else "unavailable",
        "protocol_version": result.get("protocol_version"),
        "failure_category": result.get("failure_category"),
        "tool_catalog_requested": False,
        "target_data_accessed": False,
        "optional_analyzers_checked": False,
        "changes_made": False,
        "duration_ms": round((time.monotonic() - started) * 1000),
    }


def run_allowed_read_only_job(job_type: str) -> dict[str, Any]:
    """Dispatch only the static local maintenance job allowlist."""
    if job_type == TODO_SUMMARY_JOB:
        return summarize_master_todo()
    if job_type == DATABASE_INTEGRITY_JOB:
        return check_local_database_integrity()
    if job_type == DEPENDENCY_STATUS_JOB:
        return check_project_dependency_status()
    if job_type == APPROVED_SOURCE_INVENTORY_JOB:
        return inventory_approved_project_sources()
    if job_type == REA_HEALTH_STATUS_JOB:
        return check_rea_health_status()
    raise ValueError("The requested local maintenance task is not allowlisted.")

[executed on device: NUC (5302b4db-67ad-4089-9c3c-0a14dfc545b5)]