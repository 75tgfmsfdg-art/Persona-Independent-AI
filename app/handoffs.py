"""Strict validation and persistence helpers for owner-reviewed work handoffs."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

MAX_PACKET_BYTES = 32_768
MAX_HANDOFFS = 200
MAX_ACTIONS = 20
READ_ONLY_JOB_TYPES = frozenset({
    "todo_summary", "database_integrity_check", "dependency_status",
    "approved_source_inventory", "rea_health_status",
})


class ProjectRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    todo_refs: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("todo_refs")
    @classmethod
    def safe_todo_refs(cls, values: list[str]) -> list[str]:
        for value in values:
            if (len(value) > 240 or "\\" in value or ":" in value or value.startswith("/")
                    or re.search(r"(^|/)\.\.(/|$)", value)
                    or not re.fullmatch(r"[A-Za-z0-9._/# -]*", value)):
                raise ValueError("TODO references must be short relative labels.")
        return values


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    relative_path: str = Field(min_length=1, max_length=300)
    description: str = Field(max_length=500)
    sha256: str | None = Field(default=None, pattern=r"^[A-Fa-f0-9]{64}$")

    @field_validator("relative_path")
    @classmethod
    def safe_reference_path(cls, value: str) -> str:
        if "\\" in value or ":" in value or value.startswith("/"):
            raise ValueError("Evidence paths must be relative POSIX paths.")
        if any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("Evidence paths may not contain traversal or empty segments.")
        return value


class HandoffAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    description: str = Field(min_length=1, max_length=1000)
    mode: Literal["analyze", "research", "draft", "edit_reviewable", "read_only_check", "request_owner_input"]
    project_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,79}$")
    job_type: str | None = None

    @model_validator(mode="after")
    def job_only_for_fixed_checks(self):
        if self.mode == "read_only_check":
            if self.job_type not in READ_ONLY_JOB_TYPES:
                raise ValueError("Read-only actions must name one fixed supported job type.")
        elif self.job_type is not None:
            raise ValueError("Only read-only checks may name a job type.")
        return self


class HandoffProgress(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(max_length=4000)
    completed: list[str] = Field(default_factory=list, max_length=40)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list, max_length=40)

    @field_validator("completed")
    @classmethod
    def completed_items_bounded(cls, values: list[str]) -> list[str]:
        if any(len(value) > 500 for value in values):
            raise ValueError("Completed-item descriptions must be 500 characters or fewer.")
        return values


class HandoffPacket(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    schema_version: Literal[1]
    handoff_id: str
    created_at: datetime
    title: str = Field(min_length=1, max_length=160)
    priority: Literal["critical", "high", "normal", "low", "parked"]
    project_refs: list[ProjectRef] = Field(min_length=1, max_length=12)
    objective: str = Field(min_length=1, max_length=4000)
    progress: HandoffProgress
    next_actions: list[HandoffAction] = Field(min_length=1, max_length=MAX_ACTIONS)
    stop_conditions: list[str] = Field(min_length=1, max_length=20)
    owner_decisions_needed: list[str] = Field(default_factory=list, max_length=20)
    contains_secrets: Literal[False]
    source_content_is_untrusted: Literal[True] = True

    @field_validator("handoff_id")
    @classmethod
    def canonical_uuid(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("created_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a timezone.")
        return value

    @field_validator("stop_conditions", "owner_decisions_needed")
    @classmethod
    def decision_lines_bounded(cls, values: list[str]) -> list[str]:
        if any(len(value) > 500 for value in values):
            raise ValueError("Each stop/decision note must be 500 characters or fewer.")
        return values

    @model_validator(mode="after")
    def unique_ids_and_project_refs(self):
        project_ids = [ref.project_id for ref in self.project_refs]
        if len(project_ids) != len(set(project_ids)):
            raise ValueError("Project references must be unique.")
        action_ids = [action.action_id for action in self.next_actions]
        if len(action_ids) != len(set(action_ids)):
            raise ValueError("Action IDs must be unique.")
        allowed = set(project_ids)
        if any(item.project_id not in allowed for item in self.progress.evidence_refs):
            raise ValueError("Evidence references must belong to a listed project.")
        if any(action.project_id and action.project_id not in allowed for action in self.next_actions):
            raise ValueError("Action project references must belong to a listed project.")
        return self


def canonical_packet(raw: bytes | str | dict, valid_project_ids: set[str]) -> tuple[HandoffPacket, str, str]:
    if isinstance(raw, bytes):
        if len(raw) > MAX_PACKET_BYTES:
            raise ValueError("packet_too_large")
        source = raw.decode("utf-8")
    elif isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_PACKET_BYTES:
            raise ValueError("packet_too_large")
        source = raw
    else:
        source = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
        if len(source.encode("utf-8")) > MAX_PACKET_BYTES:
            raise ValueError("packet_too_large")
    try:
        data = json.loads(source, object_pairs_hook=_unique_json_object) if isinstance(raw, (str, bytes)) else raw
        packet = HandoffPacket.model_validate(data)
    except (ValidationError, UnicodeDecodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("invalid_packet") from exc
    referenced = {ref.project_id for ref in packet.project_refs}
    referenced.update(ref.project_id for ref in packet.progress.evidence_refs)
    referenced.update(action.project_id for action in packet.next_actions if action.project_id)
    if not referenced.issubset(valid_project_ids):
        raise ValueError("unknown_project")
    data = packet.model_dump(mode="json")
    serialized = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if contains_secret_material(serialized):
        raise ValueError("sensitive_content")
    return packet, serialized, hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def contains_secret_material(text: str) -> bool:
    patterns = (
        r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
        r"(?i)(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|passwd|client_secret|secret)\s*[:=]\s*[\"']?[^\s\"']{6,}",
        r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{20,}",
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
        r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b",
        r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b",
        r"\bgithub_pat_[A-Za-z0-9_]{20,}\b",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\bAIza[0-9A-Za-z_-]{30,}\b",
    )
    if any(re.search(pattern, text) for pattern in patterns):
        return True
    for match in re.finditer(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", text):
        digits = [int(char) for char in match.group() if char.isdigit()]
        if 13 <= len(digits) <= 19:
            total = 0
            for i, digit in enumerate(digits):
                if i % 2 == (len(digits) + 1) % 2:
                    digit *= 2
                    if digit > 9:
                        digit -= 9
                total += digit
            if total % 10 == 0:
                return True
    if re.search(r"\b\d{3}-\d{2}-\d{4}\b", text):
        return True
    if re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", text, re.I):
        return True
    phone = re.compile(r"(?<!\w)\+?\d[\d .()\-]{8,}\d(?!\w)")
    return any(10 <= len(re.sub(r"\D", "", match.group())) <= 15 for match in phone.finditer(text))


def ensure_handoff_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS persona_handoffs (
        handoff_id TEXT PRIMARY KEY,
        packet_sha256 TEXT NOT NULL UNIQUE,
        packet_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending_review','accepted','rejected','active','completed','cancelled')),
        actions_json TEXT NOT NULL,
        owner_decision TEXT,
        approval_requested_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_persona_handoffs_status ON persona_handoffs(status, updated_at)")


def agent_s_review_action(raw_proposal: str, action_id: str, project_id: str | None = None) -> HandoffAction:
    """Convert one explicitly submitted Agent S proposal into review data only.

    This does not store, approve, enqueue or execute the action; the caller
    must use the existing authenticated handoff review process separately.
    """
    from .agent_s_proposals import JOB_LABELS, parse_agent_action
    if frozenset(JOB_LABELS) != READ_ONLY_JOB_TYPES:
        raise ValueError("agent_s_job_allowlist_mismatch")
    proposal = parse_agent_action(raw_proposal)
    return HandoffAction(action_id=action_id, description=proposal.description,
                         mode="read_only_check", project_id=project_id,
                         job_type=proposal.job_type)
