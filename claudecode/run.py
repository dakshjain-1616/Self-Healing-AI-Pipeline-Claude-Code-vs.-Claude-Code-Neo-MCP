"""
Failure-heavy test harness for the ReflectiveAgent.

Triggers the compound task:
    "Search for customer data, calculate the average lifetime value from the
     database, and write the output file."

The DatabaseQuery tool fails ~50% of the time, so this exercises the reflection
layer. We pick a seed that reliably produces failures *and* recovery so the
execution log is meaningful and reproducible.
"""

from __future__ import annotations

import json
import os
import sys

from agent import ReflectiveAgent

GOAL = (
    "Search for customer data, calculate the average lifetime value from the "
    "database, and write the output file."
)


def _run_scenario(title: str, *, seed: int, out_path: str,
                  inject_hallucination: bool) -> dict:
    print("\n" + "#" * 70)
    print(f"# SCENARIO: {title}")
    print("#" * 70)
    agent = ReflectiveAgent(
        goal=GOAL,
        max_retries=3,
        backoff_base=0.1,     # small so the demo is fast; still exponential
        backoff_factor=2.0,
        seed=seed,
        failure_rate=0.5,
        verbose=True,
    )
    if inject_hallucination:
        agent.scratch["inject_hallucination"] = True
    outcome = agent.run(out_path=out_path)

    print("\n----- VERIFICATION -----")
    file_ok = os.path.exists(out_path)
    print(f"output file exists: {file_ok} ({out_path})")
    if file_ok:
        with open(out_path, encoding="utf-8") as fh:
            print("saved contents:", json.dumps(json.load(fh), indent=2))
    print("navigated tool failures:", outcome["metrics"]["failures"] > 0)
    print("auto-recovered:", outcome["metrics"]["recoveries"] > 0)
    print("final success:", outcome["success"])
    return outcome


def main() -> int:
    seed = int(os.environ.get("AGENT_SEED", "3"))
    out_path = os.environ.get("AGENT_OUT", "ltv_report.json")

    # Scenario A: flaky transient failures (rate limits / corrupt payloads)
    # recovered via exponential backoff.
    a = _run_scenario(
        "Flaky tool environment (transient failures + backoff)",
        seed=seed, out_path=out_path, inject_hallucination=False,
    )
    # Scenario B: the reasoner hallucinates bad DB arguments; the reflection
    # layer repairs them from the injected stack trace.
    b = _run_scenario(
        "LLM hallucination (bad arguments repaired via reflection)",
        seed=2, out_path="ltv_report_b.json", inject_hallucination=True,
    )

    ok = a["success"] and b["success"]
    print("\n=== OVERALL:", "PASS" if ok else "FAIL", "===")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
