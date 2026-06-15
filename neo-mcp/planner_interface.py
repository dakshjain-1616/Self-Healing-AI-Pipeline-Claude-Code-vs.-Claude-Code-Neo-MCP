"""
Planner interface (protocol / ABC) for the self-healing agent.

Both ``LLMSimulator`` (offline) and ``AnthropicPlanner`` (real-LLM) satisfy
this interface so the agent can use either transparently.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class PlannerInterface(ABC):
    """Abstract base for planner/reflector components.

    Implementing classes must provide:
      - ``plan_goal``      — generate a list of steps from a goal string.
      - ``reflect``        — produce a reflection string after a tool failure.
      - ``decide_next_action`` — classify next action (retry / modify / abort).
    """

    @abstractmethod
    def plan_goal(
        self,
        goal: str,
        available_tools: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Parse a high-level goal into ordered tool-call steps.

        Args:
            goal: Natural-language goal description.
            available_tools: Names of tools the agent has registered.

        Returns:
            List of step dicts with ``"tool"`` and ``"args"`` keys.
        """
        ...

    @abstractmethod
    def reflect(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Produce a natural-language reflection message after a failure
        or bad output.

        Args:
            goal: The original goal string.
            context_history: Full message history.
            current_step: The step dict that failed.
            exception: The exception (if any).
            tool_result: The tool output (if no exception).

        Returns:
            A reflection message string.
        """
        ...

    @abstractmethod
    def decide_next_action(
        self,
        goal: str,
        context_history: List[Dict[str, str]],
        current_step: Dict[str, Any],
        exception: Optional[Exception] = None,
        tool_result: Any = None,
    ) -> str:
        """Decide the next action after a tool execution or failure.

        Returns one of ``"retry"``, ``"modify_query"``, ``"switch_tool"``,
        ``"abort"``, or ``"proceed"``.
        """
        ...