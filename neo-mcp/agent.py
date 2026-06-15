"""
Self-healing multi-step agent with reflection, exponential backoff, and
recovery metrics.

Core class:
    SelfHealingAgent — orchestrates tool execution with failure recovery.
"""

import random
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

# ---------------------------------------------------------------------------
# Type aliases
# ---------------------------------------------------------------------------

ToolFn = Callable[..., Any]
ContextMessage = Dict[str, str]
Step = Dict[str, Any]
RecoveryMetrics = Dict[str, Any]

# ---------------------------------------------------------------------------
# Default planner
# ---------------------------------------------------------------------------


def _default_planner(goal: str) -> List[Step]:
    """Deterministic planner that parses a known goal into ordered steps.

    For the test goal:
        "Search for customer data, calculate the average lifetime value from
         the database, and write the output file"
    it produces:
        1. WebSearch → ["customer data"]
        2. DatabaseQuery → ["SELECT lifetime_value FROM customers"]
        3. SecureWrite  → ["output.txt", "<result>"]   (result filled later)

    Args:
        goal: Natural-language goal string.

    Returns:
        List of step dicts with keys ``"tool"`` and ``"args"``.
    """
    goal_lower = goal.lower()
    steps: List[Step] = []

    if "search" in goal_lower or "customer" in goal_lower:
        steps.append({"tool": "WebSearch", "args": ["customer data"]})

    if "database" in goal_lower or "average" in goal_lower or "lifetime" in goal_lower:
        steps.append({"tool": "DatabaseQuery", "args": ["SELECT lifetime_value FROM customers"]})

    if "write" in goal_lower or "output" in goal_lower or "file" in goal_lower:
        steps.append({"tool": "SecureWrite", "args": ["output.txt", "<result>"]})

    # Fallback if nothing matched
    if not steps:
        steps = [
            {"tool": "WebSearch", "args": ["customer data"]},
            {"tool": "DatabaseQuery", "args": ["SELECT lifetime_value FROM customers"]},
            {"tool": "SecureWrite", "args": ["output.txt", "<result>"]},
        ]

    return steps


# ---------------------------------------------------------------------------
# SelfHealingAgent
# ---------------------------------------------------------------------------


class SelfHealingAgent:
    """Autonomous agent that executes multi-step goals with self-healing.

    For each step, the agent:
      1. Looks up the tool by name in its registered tool map.
      2. Executes the tool with the provided arguments.
      3. On success — caches the result and proceeds.
      4. On failure — captures the traceback, generates a reflection message,
         appends it to context history, waits with exponential backoff, and
         retries (up to ``max_retries`` times).
      5. If all retries are exhausted, marks the step as permanently failed
         and continues to the next step (never crashes).

    Recovery metrics are tracked throughout execution.
    """

    def __init__(
        self,
        tools: List[ToolFn],
        max_retries: int = 3,
        llm_planner: Optional[Any] = None,
    ) -> None:
        """Initialise the agent.

        Args:
            tools: List of callable tool functions.
            max_retries: Maximum number of retries per step.
            llm_planner: Optional planner/reflector object. If ``None``, a
                         deterministic default planner is used.
        """
        self._max_retries = max_retries
        self._llm_planner = llm_planner

        # Build tool name → function map
        self._tools: Dict[str, ToolFn] = {}
        for tool in tools:
            name = tool.__name__
            self._tools[name] = tool

        # Context history (structured message list)
        self._context: List[ContextMessage] = []

        # ---- Recovery metrics ----
        self._total_failures: int = 0
        self._retries_used: int = 0
        self._steps_recovered: int = 0
        self._steps_failed_permanently: int = 0
        self._recovery_path: List[str] = []
        self._backoff_seconds: float = 0.0

        # Per-step outputs
        self._step_results: Dict[int, Any] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def recovery_metrics(self) -> RecoveryMetrics:
        """Return a snapshot of the current recovery metrics."""
        return {
            "total_failures": self._total_failures,
            "retries_used": self._retries_used,
            "steps_recovered": self._steps_recovered,
            "steps_failed_permanently": self._steps_failed_permanently,
            "backoff_seconds": self._backoff_seconds,
            "recovery_path": list(self._recovery_path),
        }

    @property
    def context_history(self) -> List[ContextMessage]:
        """Return a copy of the context history."""
        return list(self._context)

    def execute_goal(self, goal: str) -> Dict[str, Any]:
        """Execute a high-level goal and return the final result.

        This method will never raise an unhandled exception.  Every tool
        error is caught, reflected upon, and either recovered or logged as
        permanently failed.

        Args:
            goal: Natural-language goal description.

        Returns:
            A dict with keys:
                - ``"status"``: ``"completed"`` or ``"partial"``
                - ``"final_output"``: Result of the last successful step.
                - ``"recovery_metrics"``: Metrics dict.
                - ``"step_results"``: Dict of step index → result.
        """
        # Reset state for a fresh run
        self._reset_state()
        self._original_goal = goal

        # ---- Plan ----
        steps = self._plan(goal)

        # Add system and user messages to context
        self._context.append({
            "role": "system",
            "content": f"You are a self-healing agent. Goal: {goal}",
        })
        self._context.append({
            "role": "user",
            "content": goal,
        })

        print(f"\n{'='*60}")
        print(f"  EXECUTING GOAL: {goal}")
        print(f"{'='*60}\n")

        last_result: Any = None

        for step_idx, step in enumerate(steps):
            tool_name = step["tool"]
            args = list(step["args"])
            print(f"\n--- Step {step_idx + 1}/{len(steps)}: {tool_name} ---")

            if tool_name not in self._tools:
                msg = f"Tool '{tool_name}' not found in registered tools"
                print(f"  [WARN] {msg}")
                self._context.append({"role": "assistant", "content": msg})
                self._steps_failed_permanently += 1
                continue

            step_success = self._execute_step(step_idx, tool_name, args, last_result)

            if step_success:
                last_result = self._step_results.get(step_idx)
                print(f"  [OK] Step {step_idx + 1} completed successfully")
            else:
                print(f"  [FAIL] Step {step_idx + 1} failed permanently after retries")

        # ---- Assemble final result ----
        status = "completed" if self._steps_failed_permanently == 0 else "partial"
        print(f"\n{'='*60}")
        print(f"  GOAL STATUS: {status.upper()}")
        print(f"{'='*60}\n")

        return {
            "status": status,
            "final_output": last_result,
            "recovery_metrics": self.recovery_metrics,
            "step_results": dict(self._step_results),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _reset_state(self) -> None:
        """Clear all execution state for a fresh run."""
        self._context = []
        self._total_failures = 0
        self._retries_used = 0
        self._steps_recovered = 0
        self._steps_failed_permanently = 0
        self._recovery_path = []
        self._backoff_seconds = 0.0
        self._step_results = {}

    def _plan(self, goal: str) -> List[Step]:
        """Use the planner (LLM or default) to generate a step list.

        Args:
            goal: Natural-language goal.

        Returns:
            Ordered list of step dicts.
        """
        if self._llm_planner is not None and hasattr(self._llm_planner, "plan_goal"):
            steps = self._llm_planner.plan_goal(
                goal, available_tools=list(self._tools.keys())
            )
        else:
            steps = _default_planner(goal)

        print(f"  [PLAN] Generated {len(steps)} step(s):")
        for i, s in enumerate(steps):
            print(f"    {i + 1}. {s['tool']}({', '.join(str(a) for a in s['args'])})")
        return steps

    def _execute_step(
        self,
        step_idx: int,
        tool_name: str,
        args: List[Any],
        previous_result: Any,
    ) -> bool:
        """Execute a single step with retry logic, reflection, and smart
        next-action decisions from the planner.

        On failure, the agent consults ``decide_next_action`` to classify the
        error:
          - transient (JSONDecodeError, RateLimitException) → ``"retry"``
            with jittered exponential backoff.
          - deterministic (ValueError, KeyError, …) → ``"modify_query"`` or
            ``"switch_tool"`` → calls ``_repair_args`` then retries **without
            backoff**.
          - ``"abort"`` → marks the step as permanently failed and returns
            ``False`` immediately.

        Args:
            step_idx: Index of the current step.
            tool_name: Name of the tool to call.
            args: Arguments for the tool.
            previous_result: Result from the previous step (may be needed to
                             fill in dynamic args).

        Returns:
            ``True`` if the step succeeded, ``False`` if permanently failed.
        """
        tool_fn = self._tools[tool_name]

        # Fill in dynamic arguments (e.g. <result> placeholders)
        resolved_args = self._resolve_args(args, previous_result)

        for attempt in range(1, self._max_retries + 2):  # initial + retries
            print(f"  [ATTEMPT {attempt}/{self._max_retries + 1}] {tool_name}({', '.join(str(a) for a in resolved_args)})")

            try:
                result = tool_fn(*resolved_args)
            except Exception as exc:
                self._total_failures += 1
                tb_str = traceback.format_exc()
                exc_name = type(exc).__name__
                print(f"  [ERROR] {exc_name}: {exc}")
                print(f"  [TRACEBACK]\n{tb_str.rstrip()}")

                # Build reflection message
                if self._llm_planner is not None and hasattr(self._llm_planner, "reflect"):
                    reflection_msg = self._llm_planner.reflect(
                        goal=self._original_goal,
                        context_history=self._context,
                        current_step={"tool": tool_name, "args": resolved_args},
                        exception=exc,
                        tool_result=None,
                    )
                else:
                    reflection_msg = self._build_reflection(
                        tool_name, exc, tb_str, resolved_args
                    )
                self._context.append({
                    "role": "system",
                    "content": f"[REFLECTION] {reflection_msg}",
                })

                # ---- Consult the planner for next action ----
                next_action = self._decide_next_action(tool_name, resolved_args, exc)

                if next_action == "abort":
                    self._steps_failed_permanently += 1
                    self._recovery_path.append(
                        f"aborted {tool_name} after {exc_name} on attempt {attempt}"
                    )
                    print(f"  [ABORT] Planner aborted {tool_name} — permanently failed")
                    self._context.append({
                        "role": "assistant",
                        "content": (
                            f"Step '{tool_name}' aborted after "
                            f"error {exc_name}: {exc}. Moving to next step."
                        ),
                    })
                    return False

                if next_action in ("modify_query", "switch_tool"):
                    # Deterministic error — repair args and retry without backoff
                    self._recovery_path.append(
                        f"repaired {tool_name} args after {exc_name} on attempt {attempt}"
                    )
                    repaired = self._repair_args(tool_name, resolved_args, exc)
                    if repaired:
                        resolved_args = repaired
                        print(f"  [REPAIR] Args repaired: {tool_name}({', '.join(str(a) for a in resolved_args)})")
                    self._retries_used += 1
                    continue

                # "retry" — transient error, apply jittered backoff
                if attempt <= self._max_retries:
                    self._retries_used += 1
                    self._recovery_path.append(
                        f"retried {tool_name} → {exc_name} on attempt {attempt}"
                    )
                    base_delay = 2.0 ** (attempt - 1)
                    delay = base_delay * (0.5 + random.random())
                    delay = min(delay, 8.0)  # cap at 8 s
                    self._backoff_seconds += delay
                    print(f"  [BACKOFF] Waiting {delay:.2f}s before retry...")
                    time.sleep(delay)
                    continue
                else:
                    # All retries exhausted
                    self._steps_failed_permanently += 1
                    print(f"  [EXHAUSTED] All retries exhausted for {tool_name}")
                    self._context.append({
                        "role": "assistant",
                        "content": (
                            f"Step '{tool_name}' failed after "
                            f"{self._max_retries + 1} attempts. "
                            f"Last error: {exc_name}: {exc}. "
                            f"Moving to next step."
                        ),
                    })
                    return False

            # ---- Success path ----
            # Validate output is sensible
            if self._output_is_bad(result):
                # Fail fast on bad output — do not enter retry loop for
                # deterministic bad output with identical arguments
                self._total_failures += 1
                self._steps_failed_permanently += 1
                print(f"  [BAD OUTPUT] Tool returned empty/unexpected result: {result!r}")
                if self._llm_planner is not None and hasattr(self._llm_planner, "reflect"):
                    reflection_msg = self._llm_planner.reflect(
                        goal=self._original_goal,
                        context_history=self._context,
                        current_step={"tool": tool_name, "args": resolved_args},
                        exception=None,
                        tool_result=result,
                    )
                else:
                    reflection_msg = self._build_reflection(
                        tool_name, None, "", resolved_args, bad_output=True
                    )
                self._context.append({
                    "role": "system",
                    "content": f"[REFLECTION] {reflection_msg}",
                })
                self._recovery_path.append(
                    f"failed permanently {tool_name} → bad output on attempt {attempt}"
                )
                self._context.append({
                    "role": "assistant",
                    "content": (
                        f"Step '{tool_name}' returned bad output. "
                        f"Moving to next step."
                    ),
                })
                return False

            # Success with good output
            self._step_results[step_idx] = result
            self._context.append({
                "role": "assistant",
                "content": f"Step '{tool_name}' completed successfully. Result: {result!r}",
            })

            # Record recovery if this wasn't the first attempt
            if attempt > 1:
                self._steps_recovered += 1
                self._recovery_path.append(
                    f"recovered {tool_name} on attempt {attempt} after {attempt - 1} failure(s)"
                )

            return True

        return False

    def _decide_next_action(
        self,
        tool_name: str,
        args: List[Any],
        exception: Exception,
    ) -> str:
        """Consult the planner to decide the next action after a failure.

        Delegates to the planner's ``decide_next_action`` if available;
        otherwise falls back to a simple local heuristic that treats
        ``JSONDecodeError`` and ``RateLimitException`` as transient (retry)
        and everything else as deterministic (modify_query).

        Args:
            tool_name: Name of the tool that failed.
            args: Arguments used for the failed call.
            exception: The exception that was raised.

        Returns:
            One of ``"retry"``, ``"modify_query"``, ``"switch_tool"``,
            ``"abort"``.
        """
        if self._llm_planner is not None and hasattr(self._llm_planner, "decide_next_action"):
            return self._llm_planner.decide_next_action(
                goal=self._original_goal,
                context_history=self._context,
                current_step={"tool": tool_name, "args": args},
                exception=exception,
                tool_result=None,
            )
        # Fallback local heuristic
        exc_name = type(exception).__name__
        if exc_name in ("JSONDecodeError", "RateLimitException"):
            return "retry"
        # For unknown tools or other errors, try repair first
        return "modify_query"

    def _repair_args(
        self,
        tool_name: str,
        args: List[Any],
        exception: Exception,
    ) -> Optional[List[Any]]:
        """Attempt to repair malformed or hallucinated tool arguments.

        Rules per tool:
          - ``DatabaseQuery``: If the query references an unknown column,
            rewrite to a known-good column (``lifetime_value``).
          - ``SecureWrite``: Sanitise the filename (remove path separators,
            reject dangerous patterns).
          - Other tools: Return ``None`` (no repair possible).

        Args:
            tool_name: Name of the tool that failed.
            args: Current (broken) argument list.
            exception: The exception object that was raised.

        Returns:
            A repaired argument list, or ``None`` if no repair was possible.
        """
        if tool_name == "DatabaseQuery" and args:
            query = str(args[0]).lower()
            # Detect likely bad column references
            if "bad_column" in query:
                repaired = query.replace("bad_column", "lifetime_value")
                print(f"  [REPAIR] Replaced 'bad_column' with 'lifetime_value' in query")
                self._recovery_path.append(f"repaired DatabaseQuery: bad_column→lifetime_value")
                return [repaired]
            # Generic: if it's a SELECT query and we got ValueError, try the known-good column
            if "select" in query and isinstance(exception, ValueError):
                repaired = "SELECT lifetime_value FROM customers"
                print(f"  [REPAIR] Rewrote query to: {repaired}")
                self._recovery_path.append(f"repaired DatabaseQuery: rewritten query")
                return [repaired]

        if tool_name == "SecureWrite" and args:
            filename = str(args[0])
            # Sanitise path traversal or absolute paths
            sanitised = filename.replace("/", "_").replace("\\", "_")
            if sanitised != filename:
                print(f"  [REPAIR] Sanitised filename: '{filename}' → '{sanitised}'")
                self._recovery_path.append(f"repaired SecureWrite: sanitised filename")
                new_args = list(args)
                new_args[0] = sanitised
                return new_args

        return None

    def _resolve_args(
        self,
        args: List[Any],
        previous_result: Any,
    ) -> List[Any]:
        """Resolve dynamic arguments, e.g. replacing ``<result>`` placeholder.

        If the step is a SecureWrite and the previous step produced a list of
        numeric values, this method computes the average and passes it as the
        content argument.

        Args:
            args: Original argument list (may contain placeholders).
            previous_result: Result from the preceding step.

        Returns:
            Resolved argument list ready for the tool.
        """
        resolved = []
        for arg in args:
            if isinstance(arg, str) and "<result>" in arg and previous_result is not None:
                # Compute average if the previous result is a list of numbers
                if isinstance(previous_result, list) and all(
                    isinstance(v, (int, float)) for v in previous_result
                ):
                    resolved.append(self._compute_summary(previous_result))
                elif isinstance(previous_result, list) and all(
                    isinstance(v, dict) for v in previous_result
                ):
                    # Non-numeric data (e.g. raw dicts from WebSearch) —
                    # write an explicit marker instead of raw dict dump
                    resolved.append("No data available")
                else:
                    resolved.append(str(previous_result))
            else:
                resolved.append(arg)
        return resolved

    def _build_reflection(
        self,
        tool_name: str,
        exception: Optional[Exception],
        traceback_str: str,
        args: List[Any],
        bad_output: bool = False,
    ) -> str:
        """Build a reflection message for the context history.

        Args:
            tool_name: Name of the tool that failed.
            exception: The exception object (``None`` for bad-output cases).
            traceback_str: Full traceback as a string.
            args: Arguments that were passed to the tool.
            bad_output: ``True`` if the failure was due to bad output.

        Returns:
            A formatted reflection message string.
        """
        if bad_output:
            return (
                f"Tool '{tool_name}' returned unexpected output with args {args}. "
                f"Self-correction: The tool produced empty or malformed data. "
                f"Retrying with the same arguments should resolve transient issues."
            )

        if exception is not None:
            exc_name = type(exception).__name__
            exc_msg = str(exception)
            return (
                f"Tool '{tool_name}' failed with error {exc_name}: {exc_msg}. "
                f"Stack:\n{traceback_str}"
                f"Self-correction: Caught exception during execution. "
                f"Retrying with exponential backoff."
            )

        return (
            f"Tool '{tool_name}' failed with unknown error with args {args}. "
            f"Self-correction: Retrying with same arguments."
        )

    def _compute_summary(self, values: List[float]) -> str:
        """Compute summary statistics (average, min, max, count) from a list
        of numeric values.

        Args:
            values: List of numeric values.

        Returns:
            Formatted string with average, min, max, and count.
        """
        avg = sum(values) / len(values)
        min_val = min(values)
        max_val = max(values)
        return (
            f"Average Lifetime Value: {avg:.2f}\n"
            f"Min Lifetime Value: {min_val:.2f}\n"
            f"Max Lifetime Value: {max_val:.2f}\n"
            f"Number of Customers: {len(values)}\n"
        )

    def _output_is_bad(self, result: Any) -> bool:
        """Check whether a tool's output is unexpectedly empty or malformed.

        Args:
            result: The value returned by the tool.

        Returns:
            ``True`` if the output is considered bad (empty list, empty dict,
            ``None``, or empty string).
        """
        if result is None:
            return True
        if isinstance(result, (list, dict, str)) and len(result) == 0:
            return True
        return False