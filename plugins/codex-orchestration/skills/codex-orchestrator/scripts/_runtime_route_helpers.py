from __future__ import annotations

import json
from typing import Final

from _runtime_dispatch import DispatchResult


UPSTREAM_CONTEXT_LIMIT: Final = 12_000


def bounded_context(entries: list[str]) -> str:
    """Keep upstream evidence available without allowing unbounded prompt growth."""
    context = "\n\n".join(entries)
    return context if len(context) <= UPSTREAM_CONTEXT_LIMIT else context[:UPSTREAM_CONTEXT_LIMIT]


def review_output(final_text: str) -> tuple[str, str, tuple[str, ...]] | None:
    """Parse exactly the bundled reviewer output schema without permissive coercion."""
    try:
        raw = json.loads(final_text)
    except json.JSONDecodeError:
        return None
    if type(raw) is not dict or set(raw) != {"verdict", "summary", "findings"}:
        return None
    verdict = raw.get("verdict")
    summary = raw.get("summary")
    findings = raw.get("findings")
    if verdict not in {"approved", "changes_required"}:
        return None
    if not isinstance(summary, str) or not summary.strip():
        return None
    if type(findings) is not list or any(not isinstance(item, str) or not item.strip() for item in findings):
        return None
    return verdict, summary, tuple(findings)


def correction_task(original_task: str, summary: str, findings: tuple[str, ...]) -> str:
    """Build the bounded single-retry worker instruction from reviewer evidence."""
    finding_lines = "\n".join(f"- {finding}" for finding in findings) or "- No detailed findings supplied."
    return "\n\n".join(
        (
            "Correct the implementation after independent review.",
            f"Original task:\n{original_task}",
            f"Reviewer summary:\n{summary}",
            f"Reviewer findings:\n{finding_lines}",
        )
    )


def dispatch_record(result: DispatchResult, agent_id: str) -> dict[str, object]:
    """Project one dispatch into the public JSONL telemetry contract."""
    return {
        "requested_role": result.role,
        "agent_id": agent_id,
        "thread_id": result.thread_id,
        "model": result.model,
        "reasoning_effort": result.reasoning_effort,
        "sandbox": result.sandbox,
        "started_at": result.started_at,
        "completed_at": result.completed_at,
        "completion": result.completion,
        "exit_code": result.exit_code,
        "source_rollout": result.source_rollout,
    }
