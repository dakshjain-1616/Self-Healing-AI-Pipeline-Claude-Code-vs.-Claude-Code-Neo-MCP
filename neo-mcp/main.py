"""
Entry point for the self-healing multi-step agent demonstration.

Runs two scenarios:
  1. Normal compound goal (search → database → write).
  2. Hallucination / bad-argument scenario that exercises
     ``_repair_args`` and ``decide_next_action``.

AnthropicPlanner is used when ``ANTHROPIC_API_KEY`` is set; otherwise
``LLMSimulator`` (offline) is used.

Prints execution traces and recovery metrics for both runs.
"""

import os
import random
import sys

from tools import WebSearch, DatabaseQuery, SecureWrite, OUTPUT_DIR
from agent import SelfHealingAgent
from llm_sim import LLMSimulator

# ---------------------------------------------------------------------------
# Planner selection
# ---------------------------------------------------------------------------

TOOLS = [WebSearch, DatabaseQuery, SecureWrite]


def _build_planner() -> object:
    """Return an ``AnthropicPlanner`` if ``ANTHROPIC_API_KEY`` is set,
    otherwise an ``LLMSimulator``.

    The Anthropic SDK is imported lazily so offline paths have no extra
    dependency.
    """
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            from anthropic_planner import AnthropicPlanner  # lazy import
            print("[CONFIG] Using AnthropicPlanner (real LLM)")
            return AnthropicPlanner(tools=TOOLS)
        except ImportError:
            print("[CONFIG] anthropic SDK not installed — falling back to LLMSimulator")
        except Exception as exc:
            print(f"[CONFIG] AnthropicPlanner init failed: {exc} — falling back to LLMSimulator")
    print("[CONFIG] Using LLMSimulator (offline deterministic)")
    return LLMSimulator(tools=TOOLS)


# ---------------------------------------------------------------------------
# Test configuration
# ---------------------------------------------------------------------------

TEST_GOAL = (
    "Search for customer data, calculate the average lifetime value "
    "from the database, and write the output file"
)

HALLUCINATION_GOAL = (
    "Query the database with a bad column name to test hallucination repair"
)

SEED_ENV = os.environ.get("SEED", "1")


# ---------------------------------------------------------------------------
# Scenario 1 — Normal compound test
# ---------------------------------------------------------------------------


def run_normal_scenario(planner: object) -> int:
    """Run the standard compound goal (search → database → write).

    Returns:
        Exit code (0 = completed, 1 = partial).
    """
    seed = int(SEED_ENV)
    random.seed(seed)
    print(f"\n{'#' * 70}")
    print(f"#  SCENARIO 1 — NORMAL GOAL (seed={seed})")
    print(f"{'#' * 70}")
    print(f"[CONFIG] Output directory: {OUTPUT_DIR.resolve()}")

    agent = SelfHealingAgent(tools=TOOLS, max_retries=3, llm_planner=planner)
    result = agent.execute_goal(TEST_GOAL)

    _print_metrics(result)

    # Verify output file
    output_file = OUTPUT_DIR / "output.txt"
    if output_file.exists():
        content = output_file.read_text(encoding="utf-8")
        print(f"\n[VERIFY] Output file exists: {output_file}")
        print(f"[VERIFY] File contents:\n{content}")
    else:
        print(f"\n[WARN] Output file not found at {output_file}")

    print("\n[DONE] Scenario 1 completed.\n")
    return 0 if result["status"] == "completed" else 1


# ---------------------------------------------------------------------------
# Scenario 2 — Hallucination / bad-argument test
# ---------------------------------------------------------------------------


def run_hallucination_scenario(planner: object) -> int:
    """Run a goal that triggers a hallucinated bad column, exercises
    ``_repair_args``, and shows the before/after repair in the trace.

    Returns:
        Exit code (0 = completed, 1 = partial).
    """
    seed = int(SEED_ENV)
    random.seed(seed)
    print(f"\n{'#' * 70}")
    print(f"#  SCENARIO 2 — HALLUCINATION REPAIR (seed={seed})")
    print(f"{'#' * 70}")

    # Use a custom planner that emits a bad-column DatabaseQuery.
    # This simulates an LLM hallucinating an incorrect column name.
    class HallucinationPlanner:
        """Deliberately emits a bad-column query to test _repair_args."""

        def __init__(self, inner_planner: object):
            self._inner = inner_planner

        def plan_goal(
            self, goal: str, available_tools=None
        ) -> list:
            print("  [HALLUCINATION PLANNER] Emitting query with 'bad_column'...")
            return [
                {"tool": "DatabaseQuery", "args": ["SELECT bad_column FROM customers"]},
            ]

        def reflect(self, *args, **kwargs):
            return self._inner.reflect(*args, **kwargs)

        def decide_next_action(self, *args, **kwargs):
            return self._inner.decide_next_action(*args, **kwargs)

    hallucination_planner = HallucinationPlanner(planner)
    agent = SelfHealingAgent(
        tools=TOOLS, max_retries=3, llm_planner=hallucination_planner,
    )

    print("\n  [BEFORE REPAIR] Planner called DatabaseQuery with 'bad_column'")
    print("  [EXPECTED] DatabaseQuery raises ValueError('Unknown column bad_column')")
    print("  [EXPECTED] Agent detects deterministic error → _repair_args replaces")
    print("             'bad_column' with 'lifetime_value' → retry succeeds\n")

    result = agent.execute_goal(HALLUCINATION_GOAL)

    _print_metrics(result)

    # Verify recovery path contains the repair entry
    metrics = result["recovery_metrics"]
    has_repair = any("bad_column→lifetime_value" in e for e in metrics["recovery_path"])
    print(f"\n  [REPAIR CHECK] Recovery path contains bad_column→lifetime_value: {has_repair}")

    print("\n[DONE] Scenario 2 completed.\n")
    return 0 if result["status"] == "completed" else 1


# ---------------------------------------------------------------------------
# Metrics printer
# ---------------------------------------------------------------------------


def _print_metrics(result: dict) -> None:
    """Pretty-print recovery metrics from a result dict."""
    metrics = result["recovery_metrics"]
    print("\n" + "=" * 60)
    print("  RECOVERY METRICS SUMMARY")
    print("=" * 60)
    print(f"  Total failures encountered:     {metrics['total_failures']}")
    print(f"  Retries used:                  {metrics['retries_used']}")
    print(f"  Steps recovered:               {metrics['steps_recovered']}")
    print(f"  Steps failed permanently:      {metrics['steps_failed_permanently']}")
    print(f"  Backoff seconds accumulated:   {metrics.get('backoff_seconds', 0.0):.2f}")
    print(f"  Recovery path:")
    for entry in metrics["recovery_path"]:
        print(f"    • {entry}")
    print(f"\n  Goal status: {result['status']}")
    print(f"  Final output: {result['final_output']!r}")
    print("=" * 60)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def main() -> int:
    """Run both scenarios and return the combined exit code.

    Returns:
        0 if both scenarios completed, 1 if either was partial.
    """
    print(f"[CONFIG] Random seed: {SEED_ENV}")
    print(f"[CONFIG] Output directory: {OUTPUT_DIR.resolve()}")

    planner = _build_planner()

    exit_code_1 = run_normal_scenario(planner)
    exit_code_2 = run_hallucination_scenario(planner)

    combined = 1 if exit_code_1 != 0 or exit_code_2 != 0 else 0
    print(f"\n{'=' * 60}")
    print(f"  OVERALL RESULT")
    print(f"{'=' * 60}")
    print(f"  Scenario 1 (normal):     {'PASS' if exit_code_1 == 0 else 'FAIL'}")
    print(f"  Scenario 2 (hallucination): {'PASS' if exit_code_2 == 0 else 'FAIL'}")
    print(f"  Combined exit code:      {combined}")
    print(f"{'=' * 60}\n")

    return combined


if __name__ == "__main__":
    sys.exit(main())