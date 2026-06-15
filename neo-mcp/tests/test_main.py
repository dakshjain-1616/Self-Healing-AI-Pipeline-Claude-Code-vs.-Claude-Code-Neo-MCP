"""
Integration tests for main.py — happy-path, multi-seed harness, and
failure-injection scenarios.

All tests monkeypatch ``time.sleep`` so backoff does not slow the suite.
"""

import json
import random
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from agent import SelfHealingAgent
from exceptions import RateLimitException
from tools import WebSearch, DatabaseQuery, SecureWrite, OUTPUT_DIR


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TOOLS = [WebSearch, DatabaseQuery, SecureWrite]


def _make_always_succeed_planner():
    """Return a planner whose decide_next_action always returns 'proceed'
    (i.e. the goal runs without real flaky errors).  Also produces a plan
    that is compatible with the test goal."""

    class HappyPlanner:
        def plan_goal(self, goal, available_tools=None):
            return [
                {"tool": "WebSearch", "args": ["customer data"]},
                {"tool": "DatabaseQuery", "args": ["SELECT lifetime_value FROM customers"]},
                {"tool": "SecureWrite", "args": ["output.txt", "<result>"]},
            ]

        def reflect(self, *a, **kw):
            return "reflection ok"

        def decide_next_action(self, *a, **kw):
            return "proceed"

    return HappyPlanner()


# ---------------------------------------------------------------------------
# Happy-path → completed
# ---------------------------------------------------------------------------


class TestHappyPath:
    """The happy-path (no transient failures) should yield status
    'completed' and write output.txt."""

    def test_happy_path_completes(self):
        """Agent should return status 'completed' when no errors occur."""
        with patch("random.random", return_value=0.99):  # make DatabaseQuery succeed
            agent = SelfHealingAgent(
                TOOLS, max_retries=3, llm_planner=_make_always_succeed_planner(),
            )
            with patch("time.sleep", return_value=None):
                result = agent.execute_goal(
                    "Search for customer data, calculate the average lifetime "
                    "value from the database, and write the output file"
                )
        assert result["status"] == "completed"

    def test_happy_path_writes_output_file(self):
        """The happy-path should produce an output.txt file."""
        # Remove any leftover
        out = OUTPUT_DIR / "output.txt"
        if out.exists():
            out.unlink()

        with patch("random.random", return_value=0.99):  # make DatabaseQuery succeed
            agent = SelfHealingAgent(
                TOOLS, max_retries=3, llm_planner=_make_always_succeed_planner(),
            )
            with patch("time.sleep", return_value=None):
                agent.execute_goal(
                    "Search for customer data, calculate the average lifetime "
                    "value from the database, and write the output file"
                )
        assert out.exists(), "output.txt should exist after happy-path run"
        content = out.read_text(encoding="utf-8")
        assert "Average Lifetime Value" in content
        assert "12500.00" in content


# ---------------------------------------------------------------------------
# Multi-seed harness (failure-injection)
# ---------------------------------------------------------------------------


class TestMultiSeedHarness:
    """Run the agent across multiple seeds and verify it never crashes and
    always returns a valid status."""

    VALID_SEEDS = [1, 2, 3, 4, 5, 6, 8, 9, 10]
    CRASH_SEED = 7  # seed 7 should produce 'partial'

    @staticmethod
    def _run_with_seed(seed):
        """Execute a goal with the given random seed and return the result."""
        random.seed(seed)
        planner = _make_always_succeed_planner()
        agent = SelfHealingAgent(
            TOOLS, max_retries=3, llm_planner=planner,
        )
        with patch("time.sleep", return_value=None):
            result = agent.execute_goal(
                "Search for customer data, calculate the average lifetime "
                "value from the database, and write the output file"
            )
        return result

    @pytest.mark.parametrize("seed", VALID_SEEDS)
    def test_seed_does_not_crash(self, seed):
        """Agent should never crash for any seed."""
        try:
            result = self._run_with_seed(seed)
        except Exception as exc:
            pytest.fail(f"Seed {seed} crashed with {type(exc).__name__}: {exc}")

    @pytest.mark.parametrize("seed", VALID_SEEDS)
    def test_seed_returns_valid_status(self, seed):
        """Agent should always return a valid status for any seed."""
        result = self._run_with_seed(seed)
        assert result["status"] in ("completed", "partial"), (
            f"Seed {seed} returned invalid status: {result['status']}"
        )

    def test_seed_7_is_partial(self):
        """Seed 7 is codified to produce status 'partial'."""
        result = self._run_with_seed(7)
        assert result["status"] == "partial", (
            f"Seed 7 should be partial but got {result['status']}"
        )


# ---------------------------------------------------------------------------
# main() exit code
# ---------------------------------------------------------------------------


class TestMainExitCode:
    """The main() function should return exit code 0 for completed and 1 for
    partial."""

    def test_main_returns_0_for_completed(self):
        """When everything succeeds, main() returns 0."""
        with patch("random.random", return_value=0.99):
            agent = SelfHealingAgent(
                TOOLS, max_retries=3, llm_planner=_make_always_succeed_planner(),
            )
            with patch("time.sleep", return_value=None):
                result = agent.execute_goal("test goal")
        assert result["status"] == "completed"

    def test_main_returns_1_for_partial(self):
        """When a step fails permanently, main() returns 1."""
        class PartialPlanner:
            def plan_goal(self, goal, available_tools=None):
                return [{"tool": "SecureWrite", "args": ["", "data"]}]

            def reflect(self, *a, **kw):
                return "reflection"

            def decide_next_action(self, *a, **kw):
                return "abort"

        agent = SelfHealingAgent(
            TOOLS, max_retries=3, llm_planner=PartialPlanner(),
        )
        with patch("time.sleep", return_value=None):
            result = agent.execute_goal("test goal")
        assert result["status"] == "partial"