"""
Mock tool implementations for the self-healing agent.

Each tool is a thin, deterministic-ish simulation of a real production tool.
The DatabaseQuery tool is intentionally flaky: it raises a JSONDecodeError or a
RateLimitException ~50% of the time to exercise the agent's reflection layer.

Design notes
------------
* Every tool validates its inputs and raises a *typed* exception on bad input.
  This is what lets the agent's reflection layer distinguish "the tool is
  flaky, just retry" from "I called the tool wrong, fix my arguments".
* Tools never print; they return structured dicts or raise. All logging is the
  agent's job.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from typing import Any, Callable


# --------------------------------------------------------------------------- #
# Exception taxonomy
# --------------------------------------------------------------------------- #
class ToolError(Exception):
    """Base class for all recoverable tool errors."""


class RateLimitException(ToolError):
    """Raised when a (simulated) downstream service rate-limits us.

    This is a *transient* error: the correct recovery is backoff + retry with
    the same arguments.
    """

    transient = True


class ToolInputError(ToolError):
    """Raised when the caller passed malformed/missing arguments.

    This is a *deterministic* error: retrying with identical arguments will
    fail again. The agent must mutate its arguments to recover.
    """

    transient = False


# Re-export so callers can `from tools import JSONDecodeError`.
JSONDecodeError = json.JSONDecodeError


# --------------------------------------------------------------------------- #
# Tool registry plumbing
# --------------------------------------------------------------------------- #
@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., Any]
    # Argument names the agent is allowed to pass. Used for validation + for
    # describing the tool to an LLM.
    schema: dict[str, str] = field(default_factory=dict)

    def __call__(self, **kwargs: Any) -> Any:
        return self.func(**kwargs)


# --------------------------------------------------------------------------- #
# WebSearch
# --------------------------------------------------------------------------- #
# A tiny fake "customer" knowledge base the WebSearch tool can surface.
_FAKE_CUSTOMERS = [
    {"id": 1, "name": "Acme Corp", "segment": "enterprise"},
    {"id": 2, "name": "Globex", "segment": "enterprise"},
    {"id": 3, "name": "Initech", "segment": "smb"},
    {"id": 4, "name": "Umbrella", "segment": "enterprise"},
    {"id": 5, "name": "Hooli", "segment": "smb"},
]


def web_search(query: str | None = None, **_: Any) -> dict[str, Any]:
    """Return mock 'customer data' search hits.

    Raises ToolInputError if the query is missing/empty so the agent has to
    self-correct a bad call.
    """
    if not query or not str(query).strip():
        raise ToolInputError(
            "WebSearch requires a non-empty 'query' string (got "
            f"{query!r})."
        )
    return {
        "query": query,
        "results": list(_FAKE_CUSTOMERS),
        "result_count": len(_FAKE_CUSTOMERS),
    }


# --------------------------------------------------------------------------- #
# DatabaseQuery  (intentionally flaky)
# --------------------------------------------------------------------------- #
# Lifetime-value rows keyed by customer id. The agent is expected to compute the
# average of `ltv`.
_LTV_ROWS = {
    1: 12000.0,
    2: 9500.0,
    3: 2300.0,
    4: 15400.0,
    5: 1800.0,
}


def _make_db_query(failure_rate: float, rng: random.Random) -> Callable[..., dict[str, Any]]:
    """Factory so the flakiness is seedable/injectable for reproducible runs."""

    def database_query(operation: str | None = None,
                        customer_ids: list[int] | None = None,
                        **_: Any) -> dict[str, Any]:
        # --- deterministic input validation (non-transient) ----------------
        if operation != "avg_ltv":
            raise ToolInputError(
                "DatabaseQuery only supports operation='avg_ltv'. "
                f"Got operation={operation!r}."
            )
        if not customer_ids or not isinstance(customer_ids, list):
            raise ToolInputError(
                "DatabaseQuery requires 'customer_ids' as a non-empty list of "
                f"ints. Got {customer_ids!r}."
            )

        # --- simulated production flakiness (transient) --------------------
        if rng.random() < failure_rate:
            # Flip a coin between the two failure modes the spec asks for.
            if rng.random() < 0.5:
                # Simulate a corrupted JSON payload coming back from the DB
                # driver. json.loads raises a real json.JSONDecodeError.
                json.loads('{"rows": [ {"ltv": 12000, ] }')  # malformed
            else:
                raise RateLimitException(
                    "DatabaseQuery: downstream rate limit hit (429). "
                    "Backoff and retry."
                )

        # --- happy path ----------------------------------------------------
        rows = [_LTV_ROWS[c] for c in customer_ids if c in _LTV_ROWS]
        if not rows:
            raise ToolInputError(
                f"No LTV rows found for customer_ids={customer_ids}."
            )
        avg = sum(rows) / len(rows)
        return {
            "operation": operation,
            "n_rows": len(rows),
            "average_lifetime_value": round(avg, 2),
        }

    return database_query


# --------------------------------------------------------------------------- #
# SecureWrite
# --------------------------------------------------------------------------- #
def secure_write(path: str | None = None, content: Any = None, **_: Any) -> dict[str, Any]:
    """Atomically write content to disk after validating arguments.

    Refuses path traversal / absolute escapes and empty content so the agent
    has another deterministic error to recover from if it hallucinates args.
    """
    if not path or not str(path).strip():
        raise ToolInputError("SecureWrite requires a non-empty 'path'.")
    if ".." in str(path):
        raise ToolInputError(
            f"SecureWrite refuses path traversal in path={path!r}."
        )
    if content is None:
        raise ToolInputError("SecureWrite requires 'content' (got None).")

    # Serialize dicts/lists to JSON; write strings verbatim.
    if isinstance(content, (dict, list)):
        payload = json.dumps(content, indent=2)
    else:
        payload = str(content)

    with open(path, "w", encoding="utf-8") as fh:
        fh.write(payload)

    return {"path": path, "bytes_written": len(payload.encode("utf-8"))}


# --------------------------------------------------------------------------- #
# Registry builder
# --------------------------------------------------------------------------- #
def build_default_toolset(failure_rate: float = 0.5,
                          seed: int | None = None) -> dict[str, Tool]:
    """Construct the standard {WebSearch, DatabaseQuery, SecureWrite} registry."""
    rng = random.Random(seed)
    return {
        "WebSearch": Tool(
            name="WebSearch",
            description="Search the web/knowledge base for customer records.",
            func=web_search,
            schema={"query": "str — the search query"},
        ),
        "DatabaseQuery": Tool(
            name="DatabaseQuery",
            description=(
                "Query the analytics DB. operation='avg_ltv' computes the "
                "average lifetime value for the given customer_ids."
            ),
            func=_make_db_query(failure_rate, rng),
            schema={
                "operation": "str — must be 'avg_ltv'",
                "customer_ids": "list[int] — customer ids to aggregate",
            },
        ),
        "SecureWrite": Tool(
            name="SecureWrite",
            description="Securely persist a result to a file on disk.",
            func=secure_write,
            schema={
                "path": "str — destination file path (no traversal)",
                "content": "str|dict — payload to persist",
            },
        ),
    }
