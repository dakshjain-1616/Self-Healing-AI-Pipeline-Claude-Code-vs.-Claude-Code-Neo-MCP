"""
Anthropic-powered planner for the self-healing agent.

Uses the Anthropic Messages API (model ``claude-opus-4-8``) to plan goals,
reflect on failures, and decide next actions.

Falls back gracefully to ``LLMSimulator`` if the SDK is not installed or the
``ANTHROPIC_API_KEY`` environment variable is not set.
"""

import json
import os
from typing import Any, Dict, List, Optional

from planner_interface import PlannerInterface


# ---------------------------------------------------------------------------
# Fallback simulator (imported lazily)
# ---------------------------------------------------------------------------

def _get_fallback_simulator() -> PlannerInterface:
    """Return an ``LLMSimulator`` instance as a fallback when the Anthropic
    API is unavailable."""
    from llm_sim import LLMSimulator
    return LLMSimulator(tools=[])  # tools will be set by the caller


# ---------------------------------------------------------------------------
# System prompt for planning
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are a self-healing agent planner. Given a goal and a list of
available tools, produce a JSON list of steps. Each step must have a "tool" key
(one of the available tool names) and an "args" key (a list of string arguments).

Available tools and their argument patterns:
- WebSearch(query): Search the web. query is a search string.
- DatabaseQuery(query): Run a SQL query. query is a SQL string like "SELECT column FROM table".
- SecureWrite(filename, content): Write content to a file under the outputs directory.

Respond ONLY with a valid JSON array of step objects, nothing else."""


# ---------------------------------------------------------------------------
# AnthropicPlanner
# ---------------------------------------------------------------------------


class AnthropicPlanner(PlannerInterface):
    """Planner that delegates to the Anthropic API (claude-opus-4-8).

    If the SDK or API key is missing, falls back to ``LLMSimulator`` with
    a printed warning.
    """

    def __init__(self, tools: Optional[List[Any]] = None) -> None:
        self._tools = tools or []
        self._client = None
        self._fallback: Optional[PlannerInterface] = None

    # ------------------------------------------------------------------
    # Lazy initialisation
    # ------------------------------------------------------------------

    def _ensure_client(self) -> bool:
        """Try to initialise the Anthropic client.

        Returns ``True`` if the client is ready, ``False`` if fallback is
        needed.
        """
        if self._client is not None:
            return True
        if self._fallback is not None:
            return False

        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            print("[ANTHROPIC] ANTHROPIC_API_KEY not set — falling back to LLMSimulator")
            self._fallback = _get_fallback_simulator()
            return False

        try:
            import anthropic  # lazy import
            self._client = anthropic.Anthropic(api_key=api_key)
            return True
        except ImportError:
            print("[ANTHROPIC] anthropic SDK not installed — falling back to LLMSimulator")
            self._fallback = _get_fallback_simulator()
            return False
        except Exception as exc:
            print(f"[ANTHROPIC] Failed to initialise client: {exc} — falling back to LLMSimulator")
            self._fallback = _get_fallback_simulator()
            return False

    # ------------------------------------------------------------------
    # Planner interface
    # ------------------------------------------------------------------

    def plan_goal(
        self,
        goal: str,
        available_tools: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Generate a plan using the Anthropic API.

        Args:
            goal: Natural-language goal description.
            available_tools: Names of tools the agent has registered.

        Returns:
            List of step dicts with ``"tool"`` and ``"args"`` keys.
        """
        if not self._ensure_client():
            return self._fallback.plan_goal(goal, available_tools)

        tools_str = ", ".join(available_tools or ["WebSearch", "DatabaseQuery", "SecureWrite"])
        user_msg = f"Goal: {goal}\nAvailable tools: {tools_str}\n\nProduce a JSON array of steps."

        try:
            response = self._client.messages.create(
                model="claude-opus-4-8",
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            content = response.content[0].text.strip()

            # Extract JSON array from response
            if content.startswith("```"):
                lines = content.splitlines()
                content = "\n".join(line for line in lines if not line.startswith("```"))

            steps = json.loads(content)
            if isinstance(steps, list) and all("tool" in s and "args" in s for s in steps):
                return steps

            # Fallback to default plan
            return self._default_plan(goal)
        except Exception as exc:
            print(f"[ANTHROPIC] plan_goal API call failed: {exc} — using default plan")
            return self._default_plan(goal)

    def reflect(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Produce a reflection message using the Anthropic API.

        Args:
            goal: The original goal string.
            context_history: Full message history.
            current_step: The step dict that failed.
            exception: The exception (if any).
            tool_result: The tool output (if no exception).

        Returns:
            A reflection message string.
        """
        if not self._ensure_client():
            return self._fallback.reflect(goal, context_history, current_step, exception, tool_result)

        tool_name = current_step.get("tool", "unknown")
        args = current_step.get("args", [])

        if exception is not None:
            exc_name = type(exception).__name__
            exc_msg = str(exception)
            user_msg = (
                f"Tool '{tool_name}' failed with {exc_name}: {exc_msg}.\n"
                f"Args: {args}\n"
                f"Goal: {goal}\n\n"
                f"Provide a brief reflection and self-correction strategy."
            )
        else:
            user_msg = (
                f"Tool '{tool_name}' returned: {tool_result!r}\n"
                f"Args: {args}\n"
                f"Goal: {goal}\n\n"
                f"Provide a brief reflection on whether this output is acceptable."
            )

        try:
            response = self._client.messages.create(
                model="claude-opus-4-8",
                max_tokens=512,
                system="You are a self-healing agent reflecting on a tool execution. Provide a concise reflection and suggested next action.",
                messages=[{"role": "user", "content": user_msg}],
            )
            return response.content[0].text.strip()
        except Exception as exc:
            print(f"[ANTHROPIC] reflect API call failed: {exc} — using fallback")
            return self._fallback.reflect(goal, context_history, current_step, exception, tool_result)

    def decide_next_action(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Decide next action using the Anthropic API.

        Args:
            goal: The original goal string.
            context_history: Full message history.
            current_step: The step dict that executed/failed.
            exception: The exception (if any).
            tool_result: The tool output (if no exception).

        Returns:
            One of ``"retry"``, ``"modify_query"``, ``"switch_tool"``,
            ``"abort"``, or ``"proceed"``.
        """
        if not self._ensure_client():
            return self._fallback.decide_next_action(
                goal, context_history, current_step, exception, tool_result,
            )

        tool_name = current_step.get("tool", "unknown")
        args = current_step.get("args", [])

        if exception is not None:
            exc_name = type(exception).__name__
            exc_msg = str(exception)
            user_msg = (
                f"Tool '{tool_name}' failed with {exc_name}: {exc_msg}.\n"
                f"Args: {args}\n"
                f"Goal: {goal}\n\n"
                f"Respond with exactly one word: RETRY, MODIFY_QUERY, SWITCH_TOOL, or ABORT."
            )
        else:
            user_msg = (
                f"Tool '{tool_name}' returned: {tool_result!r}\n"
                f"Args: {args}\n"
                f"Goal: {goal}\n\n"
                f"Respond with exactly one word: PROCEED or ABORT."
            )

        try:
            response = self._client.messages.create(
                model="claude-opus-4-8",
                max_tokens=32,
                system="You are a classifier. Respond with exactly one word: RETRY, MODIFY_QUERY, SWITCH_TOOL, ABORT, or PROCEED.",
                messages=[{"role": "user", "content": user_msg}],
            )
            decision = response.content[0].text.strip().lower()
            valid = {"retry", "modify_query", "switch_tool", "abort", "proceed"}
            if decision in valid:
                return decision
            # Default to retry if response is unclear
            return "retry"
        except Exception as exc:
            print(f"[ANTHROPIC] decide_next_action API call failed: {exc} — using fallback")
            return self._fallback.decide_next_action(
                goal, context_history, current_step, exception, tool_result,
            )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _default_plan(goal: str) -> List[Dict[str, Any]]:
        """Produce a sensible default plan when the API call fails."""
        from agent import _default_planner  # avoid circular import at module level
        return _default_planner(goal)