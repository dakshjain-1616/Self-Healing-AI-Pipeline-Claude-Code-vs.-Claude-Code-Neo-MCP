"""
Deterministic LLM Simulator for the self-healing agent.

This class simulates an LLM planner/reflector without requiring an actual API.
It reads the goal, context history, and available tools, then returns
next-action decisions — retry with same args, modify the query, try a
different tool, or mark the step as failed.
"""

import json
from typing import Any, Dict, List, Optional

from planner_interface import PlannerInterface

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Known tool names & their usual argument patterns
TOOL_SIGNATURES: Dict[str, Dict[str, Any]] = {
    "WebSearch": {"args": ["query"], "returns": "list"},
    "DatabaseQuery": {"args": ["query"], "returns": "list"},
    "SecureWrite": {"args": ["filename", "content"], "returns": "dict"},
}


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


class LLMSimulator(PlannerInterface):
    """Deterministic simulation of an LLM for agent planning and reflection.

    This class does *not* call any external API. It uses rule-based logic
    derived from the observed error context to decide how to proceed.
    """

    def __init__(self, tools: List[Any]) -> None:
        self._tool_names = {t.__name__ if callable(t) else t for t in tools}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def plan_goal(
        self,
        goal: str,
        available_tools: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Parse a high-level goal into ordered tool-call steps.

        This mirrors what an LLM planner would do: extract the intended
        sequence from natural language.

        Args:
            goal: The natural-language goal string.
            available_tools: List of tool names the agent has registered.

        Returns:
            A list of step dicts, each with ``"tool"`` and ``"args"`` keys.
        """
        if available_tools is None:
            available_tools = list(self._tool_names)

        goal_lower = goal.lower()
        steps: List[Dict[str, Any]] = []

        # 1. WebSearch step — any mention of "search" or "customer data"
        if any(kw in goal_lower for kw in ["search", "customer", "web"]):
            steps.append({"tool": "WebSearch", "args": ["customer data"]})

        # 2. DatabaseQuery step — any mention of "database", "query", "average", "lifetime"
        if any(kw in goal_lower for kw in ["database", "query", "average", "lifetime", "calculate"]):
            steps.append({"tool": "DatabaseQuery", "args": ["SELECT lifetime_value FROM customers"]})

        # 3. SecureWrite step — any mention of "write", "output", "file"
        if any(kw in goal_lower for kw in ["write", "output", "file"]):
            # Args will be filled in at execution time; placeholder here
            steps.append({"tool": "SecureWrite", "args": ["output.txt", "<result>"]})

        # Fallback: if nothing matched, provide a sensible default plan
        if not steps:
            steps = [
                {"tool": "WebSearch", "args": ["customer data"]},
                {"tool": "DatabaseQuery", "args": ["SELECT lifetime_value FROM customers"]},
                {"tool": "SecureWrite", "args": ["output.txt", "<result>"]},
            ]

        return steps

    def reflect(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Simulate LLM reflection on a tool failure or bad output.

        Reads the error from context and decides what self-correction to
        apply.  Returns a natural-language reflection string that the agent
        will append to its context history.

        Args:
            goal: The original high-level goal.
            context_history: Full message history for context.
            current_step: The step dict that just failed.
            exception: The exception that was raised (if any).
            tool_result: The return value from the tool (if no exception).

        Returns:
            A string describing the reflection and intended correction.
        """
        tool_name = current_step.get("tool", "unknown")
        args = current_step.get("args", [])

        # Case 1: explicit exception
        if exception is not None:
            exc_name = type(exception).__name__
            exc_msg = str(exception)

            if isinstance(exception, json.JSONDecodeError):
                return (
                    f"Reflection: Tool '{tool_name}' raised {exc_name}. "
                    f"Details: {exc_msg}. "
                    f"Self-correction: The database returned malformed JSON — "
                    f"likely a transient parsing error. Retrying with same query "
                    f"should resolve it."
                )

            if "RateLimit" in exc_name or "rate limit" in exc_msg.lower():
                return (
                    f"Reflection: Tool '{tool_name}' raised {exc_name}. "
                    f"Details: {exc_msg}. "
                    f"Self-correction: Rate limit hit on database. "
                    f"Backing off and retrying with same query after delay."
                )

            # Generic tool error
            return (
                f"Reflection: Tool '{tool_name}' failed with {exc_name}. "
                f"Details: {exc_msg}. "
                f"Self-correction: Unexpected error. Retry with same arguments."
            )

        # Case 2: bad/unexpected output (no exception but result is empty/None)
        if tool_result is None or (isinstance(tool_result, (list, dict)) and len(tool_result) == 0):
            return (
                f"Reflection: Tool '{tool_name}' returned empty/unexpected output. "
                f"Self-correction: Result was empty when data was expected. "
                f"Retrying with same arguments."
            )

        # No problem detected
        return (
            f"Reflection: Tool '{tool_name}' executed successfully. "
            f"No correction needed."
        )

    @staticmethod
    def _is_transient(exc: Exception) -> bool:
        """Determine whether an exception is transient (retryable) or
        deterministic (needs repair).

        Transient exceptions:
          - ``JSONDecodeError``: transient parsing glitch.
          - ``RateLimitException``: transient resource contention.

        Everything else (ValueError, KeyError, TypeError, …) is treated as
        deterministic.

        Args:
            exc: The exception to classify.

        Returns:
            ``True`` if the exception is transient, ``False`` otherwise.
        """
        if isinstance(exc, json.JSONDecodeError):
            return True
        exc_name = type(exc).__name__
        if "RateLimit" in exc_name:
            return True
        return False

    def decide_next_action(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Decide the next action: 'retry', 'modify_query', 'switch_tool',
        or 'abort'.

        Classification logic:
          - Success with non-empty data: ``"proceed"``
          - Transient exceptions (JSONDecodeError, RateLimitException):
            ``"retry"``
          - Deterministic exceptions (ValueError, KeyError, …):
            ``"modify_query"`` (repair then retry)
          - Empty / bad output: ``"modify_query"``
          - Fallback: ``"abort"``

        Args:
            goal: The original high-level goal.
            context_history: Full message history for context.
            current_step: The step dict that just executed/failed.
            exception: The exception that was raised (if any).
            tool_result: The return value from the tool (if no exception).

        Returns:
            One of ``"retry"``, ``"modify_query"``, ``"switch_tool"``,
            ``"abort"`` or ``"proceed"``.
        """
        # If success with good data, no action needed
        if exception is None and tool_result is not None:
            if isinstance(tool_result, (list, dict)) and len(tool_result) > 0:
                return "proceed"
            if isinstance(tool_result, str) and len(tool_result) > 0:
                return "proceed"

        # Exception-based decisions
        if exception is not None:
            if self._is_transient(exception):
                # JSONDecodeError or RateLimitException → transient, retry
                return "retry"
            # ValueError, KeyError, etc. → deterministic, repair
            return "modify_query"

        # Empty/bad output → try modifying the query
        if tool_result is not None:
            if isinstance(tool_result, (list, dict, str)) and len(tool_result) == 0:
                return "modify_query"

        return "abort"