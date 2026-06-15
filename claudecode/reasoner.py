"""
The 'reasoning' layer that drives the agent's self-correction.

Two interchangeable implementations:

* AnthropicReasoner  — calls a real Claude model (claude-opus-4-8) when an
  ANTHROPIC_API_KEY is present. The full message history (including injected
  stack traces) is sent each turn, and the model returns the next tool call as
  JSON.

* DeterministicReasoner — a dependency-free fallback that mimics an LLM's
  self-correction by inspecting the error/context. This is what makes the demo
  reproducible and runnable with no network or API key, while preserving the
  *exact same control surface* (it consumes the message history and emits a
  next-action decision).

Both return a `Decision`: which tool to call next and with what arguments,
given the goal, the running message history, and the last error (if any).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class Decision:
    tool: str
    args: dict[str, Any]
    rationale: str


# Model id per the current Claude lineup. Opus 4.8 is the most capable model.
ANTHROPIC_MODEL = "claude-opus-4-8"


# --------------------------------------------------------------------------- #
# Deterministic fallback reasoner
# --------------------------------------------------------------------------- #
class DeterministicReasoner:
    """A rule-based stand-in for an LLM planner with reflective correction.

    It plans the compound task as three ordered steps and, when handed an error
    from the previous attempt, decides whether to (a) retry verbatim (transient
    errors) or (b) repair its arguments (deterministic input errors).
    """

    name = "deterministic"

    def next_action(
        self,
        goal: str,
        step: str,
        scratch: dict[str, Any],
        last_error: Optional[dict[str, Any]],
    ) -> Decision:
        if step == "search":
            # Self-correction: if a prior attempt failed because of an empty
            # query (hallucinated empty args), repair it.
            query = scratch.get("query") or "customer data lifetime value"
            return Decision(
                tool="WebSearch",
                args={"query": query},
                rationale="Locate customer records to aggregate.",
            )

        if step == "aggregate":
            ids = scratch.get("customer_ids")
            if not ids:
                ids = [c["id"] for c in scratch.get("results", [])]

            # Demonstrate the *hallucination repair* path: when asked to, the
            # reasoner's first attempt emits plausible-but-wrong arguments
            # (operation='average', no customer_ids) — exactly the kind of
            # mistake an LLM makes. The reflection layer feeds the resulting
            # input-error stack trace back, and on the next attempt the reasoner
            # repairs to the correct call.
            first_try = last_error is None
            if scratch.get("inject_hallucination") and first_try:
                return Decision(
                    tool="DatabaseQuery",
                    args={"operation": "average"},  # wrong op, missing ids
                    rationale="(hallucinated) guess the aggregation call.",
                )
            return Decision(
                tool="DatabaseQuery",
                args={"operation": "avg_ltv", "customer_ids": ids},
                rationale=(
                    "Compute average lifetime value over the discovered "
                    "customer ids."
                    + ("  [repaired arguments after input error]"
                       if last_error and not last_error.get("transient") else "")
                ),
            )

        if step == "write":
            payload = {
                "goal": goal,
                "average_lifetime_value": scratch.get("average_lifetime_value"),
                "n_customers": scratch.get("n_rows"),
            }
            return Decision(
                tool="SecureWrite",
                args={"path": scratch.get("out_path", "ltv_report.json"),
                      "content": payload},
                rationale="Persist the final report to disk.",
            )

        raise ValueError(f"Unknown step: {step}")


# --------------------------------------------------------------------------- #
# Real Anthropic-backed reasoner
# --------------------------------------------------------------------------- #
class AnthropicReasoner:
    """Drives planning with a real Claude model when a key is available.

    The agent owns the message history; this class just turns that history +
    the current step into a single tool-call decision. We force a JSON-only
    response so the agent can parse and dispatch deterministically.
    """

    name = "anthropic"

    def __init__(self, model: str = ANTHROPIC_MODEL):
        import anthropic  # imported lazily so the fallback path needs nothing

        self.model = model
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY

    def next_action(
        self,
        goal: str,
        step: str,
        scratch: dict[str, Any],
        last_error: Optional[dict[str, Any]],
    ) -> Decision:
        system = (
            "You are a resilient task-executing agent. Respond with ONLY a "
            "JSON object: {\"tool\": str, \"args\": object, \"rationale\": str}. "
            "Available tools: WebSearch(query), "
            "DatabaseQuery(operation='avg_ltv', customer_ids=list[int]), "
            "SecureWrite(path, content). If the previous attempt failed, read "
            "the error: rate limits are transient (retry same args); input "
            "errors mean you must fix your arguments."
        )
        user = {
            "goal": goal,
            "current_step": step,
            "known_state": scratch,
            "last_error": last_error,
        }
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=512,
            system=system,
            messages=[{"role": "user", "content": json.dumps(user)}],
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        data = json.loads(text)
        return Decision(
            tool=data["tool"],
            args=data.get("args", {}),
            rationale=data.get("rationale", ""),
        )


def get_reasoner() -> Any:
    """Pick the real reasoner if a key is present, else the fallback."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            return AnthropicReasoner()
        except Exception:
            pass
    return DeterministicReasoner()
