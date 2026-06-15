"""
ReflectiveAgent: an autonomous multi-step loop with self-healing primitives.

Core ideas
----------
* The agent decomposes a high-level goal into ordered *steps* and runs each step
  through a bounded retry loop.
* Every tool exception is *caught*, the stack trace is captured and appended
  back into the agent's own message history as a `system` message, and a
  self-correction prompt is generated. The agent never crashes on a tool error.
* A strict per-step max-retry budget plus exponential backoff prevents infinite
  inference / runaway loops.
* Every repair action is logged, and recovery metrics are tracked.
"""

from __future__ import annotations

import json
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Optional

from reasoner import Decision, get_reasoner
from tools import Tool, ToolError, build_default_toolset


# --------------------------------------------------------------------------- #
# Telemetry
# --------------------------------------------------------------------------- #
@dataclass
class Metrics:
    steps_total: int = 0
    steps_succeeded: int = 0
    tool_calls: int = 0
    failures: int = 0
    failures_by_type: dict[str, int] = field(default_factory=dict)
    recoveries: int = 0          # a step that failed >=1 time then succeeded
    retries: int = 0
    backoff_seconds: float = 0.0
    gave_up_steps: int = 0

    def record_failure(self, exc_name: str) -> None:
        self.failures += 1
        self.failures_by_type[exc_name] = self.failures_by_type.get(exc_name, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "steps_total": self.steps_total,
            "steps_succeeded": self.steps_succeeded,
            "gave_up_steps": self.gave_up_steps,
            "tool_calls": self.tool_calls,
            "failures": self.failures,
            "failures_by_type": self.failures_by_type,
            "recoveries": self.recoveries,
            "retries": self.retries,
            "backoff_seconds": round(self.backoff_seconds, 3),
        }


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #
class ReflectiveAgent:
    def __init__(
        self,
        goal: str,
        *,
        max_retries: int = 3,
        backoff_base: float = 0.1,
        backoff_factor: float = 2.0,
        seed: int | None = None,
        failure_rate: float = 0.5,
        reasoner: Any | None = None,
        verbose: bool = True,
    ):
        self.goal = goal
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_factor = backoff_factor
        self.verbose = verbose

        self.tools: dict[str, Tool] = build_default_toolset(
            failure_rate=failure_rate, seed=seed
        )
        self.reasoner = reasoner or get_reasoner()

        # The agent's own working context. `messages` is the LLM-style history
        # that stack traces get appended into. `scratch` is structured state
        # carried between steps.
        self.messages: list[dict[str, str]] = [
            {"role": "system", "content": f"GOAL: {goal}"}
        ]
        self.scratch: dict[str, Any] = {}
        self.metrics = Metrics()
        self.repair_log: list[dict[str, Any]] = []

    # ----- logging helpers ------------------------------------------------- #
    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg)

    def _remember(self, role: str, content: str) -> None:
        self.messages.append({"role": role, "content": content})

    # ----- the self-healing primitive ------------------------------------- #
    def _reflect_on_error(self, step: str, attempt: int, exc: BaseException) -> dict[str, Any]:
        """Capture a failure, inject it into context, and craft a correction.

        Returns a structured `last_error` dict that is fed to the reasoner on
        the next attempt so it can decide retry-vs-repair.
        """
        stack = traceback.format_exc()
        exc_name = type(exc).__name__
        transient = self._is_transient(exc)

        # 1) Append the raw stack trace back into the agent's LLM context as a
        #    system message — this is the "reflection" memory.
        self._remember(
            "system",
            f"[TOOL_ERROR] step={step} attempt={attempt} "
            f"type={exc_name} transient={transient}\n{stack}",
        )

        # 2) Generate a self-correction prompt and also store it in context.
        if transient:
            correction = (
                f"The previous {exc_name} is transient. Back off and retry the "
                f"same tool with identical arguments."
            )
        else:
            correction = (
                f"The previous {exc_name} indicates malformed input. Inspect "
                f"the error message, fix the arguments, and retry."
            )
        self._remember("system", f"[SELF_CORRECTION] {correction}")

        self.metrics.record_failure(exc_name)
        record = {
            "step": step,
            "attempt": attempt,
            "error_type": exc_name,
            "transient": transient,
            "message": str(exc).splitlines()[0] if str(exc) else "",
            "correction": correction,
        }
        self.repair_log.append(record)
        self._log(
            f"  ✗ attempt {attempt} failed: {exc_name}: "
            f"{record['message']}  →  {('retry' if transient else 'repair args')}"
        )
        return record

    @staticmethod
    def _is_transient(exc: BaseException) -> bool:
        """Classify an error as transient (retry) vs deterministic (repair).

        * Anything carrying `transient=True` (e.g. RateLimitException) -> retry.
        * A JSONDecodeError from the DB driver is a corrupted-payload blip ->
          retry with the same args.
        * Everything else (bad/missing args, unknown tool) is deterministic ->
          the agent must mutate its arguments to recover.
        """
        if getattr(exc, "transient", False):
            return True
        if isinstance(exc, json.JSONDecodeError):
            return True
        return False

    def _backoff(self, attempt: int) -> None:
        delay = self.backoff_base * (self.backoff_factor ** (attempt - 1))
        self.metrics.backoff_seconds += delay
        self._log(f"    ↺ exponential backoff: sleeping {delay:.3f}s")
        time.sleep(delay)

    # ----- single step with bounded retry --------------------------------- #
    def _run_step(self, step: str) -> bool:
        """Run one logical step until success or retry budget exhausted."""
        self.metrics.steps_total += 1
        self._log(f"\n▶ STEP: {step}")
        last_error: Optional[dict[str, Any]] = None

        for attempt in range(1, self.max_retries + 1):
            # Ask the reasoner (LLM or fallback) for the next concrete action.
            decision: Decision = self.reasoner.next_action(
                goal=self.goal,
                step=step,
                scratch=self.scratch,
                last_error=last_error,
            )
            self._remember(
                "assistant",
                json.dumps({"tool": decision.tool, "args": decision.args,
                            "rationale": decision.rationale}),
            )
            self._log(
                f"  → attempt {attempt}/{self.max_retries}: "
                f"{decision.tool}({_short(decision.args)})"
            )

            tool = self.tools.get(decision.tool)
            if tool is None:
                # Hallucinated tool name — treat as a recoverable error.
                last_error = self._reflect_on_error(
                    step, attempt,
                    ToolError(f"Unknown tool '{decision.tool}'."),
                )
                continue

            try:
                self.metrics.tool_calls += 1
                result = tool(**decision.args)
            except BaseException as exc:  # noqa: BLE001 — we recover from anything
                last_error = self._reflect_on_error(step, attempt, exc)
                if attempt < self.max_retries:
                    self._backoff(attempt)
                    self.metrics.retries += 1
                continue

            # --- success: fold result into scratch ------------------------- #
            self._remember("system", f"[TOOL_OK] {decision.tool} → {_short(result)}")
            self._absorb_result(step, result)
            self.metrics.steps_succeeded += 1
            if attempt > 1:
                self.metrics.recoveries += 1
                self._log(f"  ✓ recovered on attempt {attempt}")
            else:
                self._log(f"  ✓ succeeded on attempt {attempt}")
            return True

        # Budget exhausted.
        self.metrics.gave_up_steps += 1
        self._log(f"  ⚠ step '{step}' exhausted {self.max_retries} retries — giving up")
        return False

    def _absorb_result(self, step: str, result: Any) -> None:
        if not isinstance(result, dict):
            return
        if step == "search":
            self.scratch["results"] = result.get("results", [])
            self.scratch["customer_ids"] = [
                c["id"] for c in result.get("results", [])
            ]
        elif step == "aggregate":
            self.scratch["average_lifetime_value"] = result.get("average_lifetime_value")
            self.scratch["n_rows"] = result.get("n_rows")
        elif step == "write":
            self.scratch["written"] = result

    # ----- top-level loop -------------------------------------------------- #
    def run(self, out_path: str = "ltv_report.json") -> dict[str, Any]:
        self.scratch["out_path"] = out_path
        self._log("=" * 70)
        self._log(f"AGENT START — reasoner={self.reasoner.name}  goal={self.goal!r}")
        self._log("=" * 70)

        plan = ["search", "aggregate", "write"]
        completed: list[str] = []
        for step in plan:
            ok = self._run_step(step)
            if not ok:
                self._log("\nAGENT HALTED: could not recover a required step.")
                break
            completed.append(step)

        success = completed == plan
        self._log("\n" + "=" * 70)
        self._log(f"AGENT END — success={success}")
        self._log("RECOVERY METRICS: " + json.dumps(self.metrics.as_dict(), indent=2))
        self._log("=" * 70)

        return {
            "success": success,
            "completed_steps": completed,
            "result": self.scratch.get("written"),
            "average_lifetime_value": self.scratch.get("average_lifetime_value"),
            "metrics": self.metrics.as_dict(),
            "repair_log": self.repair_log,
        }


def _short(obj: Any, limit: int = 120) -> str:
    s = json.dumps(obj, default=str) if not isinstance(obj, str) else obj
    return s if len(s) <= limit else s[: limit - 1] + "…"
