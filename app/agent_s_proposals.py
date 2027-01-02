"""Agent S-derived single-action parser, adapted for Persona proposals only.

Adapted from simular-ai/Agent-S, gui_agents/utils.py parse_agent_action,
commit 6c25f31303bed7f8bd05265577fcd91ba5890471, blob
0e4cff9e0ff32a4f51e685190b98e27f038af416 (Apache-2.0).
Modified: no dynamic method lookup, no literal arguments or dispatch;
only fixed Persona read-only job identifiers. No execution or approval.
See AGENT-S-LICENSE.txt at the review bundle root.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass

MAX_PROPOSAL_BYTES = 256
JOB_LABELS = {
    "todo_summary": "Review current task summary",
    "database_integrity_check": "Review database integrity",
    "dependency_status": "Review dependency status",
    "approved_source_inventory": "Review approved source inventory",
    "rea_health_status": "Review REA health status",
}

@dataclass(frozen=True, slots=True)
class AgentSProposal:
    job_type: str
    description: str
    approval_required: bool = True

def parse_agent_action(code: str) -> AgentSProposal:
    """Parse one agent.<fixed_job>() proposal, never run it."""
    if type(code) is not str or len(code) > MAX_PROPOSAL_BYTES:
        raise ValueError("invalid_proposal")
    if not code.isascii() or len(code.encode("utf-8")) > MAX_PROPOSAL_BYTES:
        raise ValueError("invalid_proposal")
    try:
        call = ast.parse(code.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("invalid_proposal") from exc
    if not isinstance(call, ast.Call):
        raise ValueError("invalid_proposal")
    func = call.func
    if (
        not isinstance(func, ast.Attribute)
        or not isinstance(func.value, ast.Name)
        or func.value.id != "agent"
    ):
        raise ValueError("invalid_proposal")
    if func.attr not in JOB_LABELS:
        raise ValueError("disallowed_job")
    if call.args or call.keywords:
        raise ValueError("arguments_not_allowed")
    # Reject comments, grouping, line continuation, or disguised equivalent syntax.
    if code.strip() != f"agent.{func.attr}()":
        raise ValueError("noncanonical_proposal")
    return AgentSProposal(func.attr, JOB_LABELS[func.attr])
