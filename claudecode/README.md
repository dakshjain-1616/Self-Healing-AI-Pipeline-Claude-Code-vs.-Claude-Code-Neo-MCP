# Self-Healing Autonomous Agent Loop

A resilient, multi-step agent loop in pure Python that survives flaky tools and
LLM hallucinations. It catches every tool exception, feeds the stack trace back
into its own context as a self-correction signal, and retries (or repairs its
arguments, or picks another path) under a strict retry budget with exponential
backoff.

## Files

| File          | Responsibility |
|---------------|----------------|
| `tools.py`    | Three mock tools (`WebSearch`, `DatabaseQuery`, `SecureWrite`) + the exception taxonomy. `DatabaseQuery` fails ~50% of the time with a `JSONDecodeError` or a `RateLimitException`. |
| `reasoner.py` | The planning/decision layer. Uses a real Claude model (`claude-opus-4-8`) when `ANTHROPIC_API_KEY` is set, else a dependency-free deterministic reasoner so the demo runs offline. |
| `agent.py`    | `ReflectiveAgent`: the self-healing loop, reflective exception handlers, retry budget, exponential backoff, and recovery metrics. |
| `run.py`      | Failure-heavy test harness for the compound task + verification. |

## Run

```bash
python3 run.py                      # runs both resilience scenarios
AGENT_SEED=8 python3 run.py         # different flakiness draw (try 8/9 to see the give-up path)
```

No dependencies are required for the deterministic path. To drive planning with
a real model instead, export a key — the agent transparently switches:

```bash
export ANTHROPIC_API_KEY=sk-...     # reasoner becomes AnthropicReasoner(claude-opus-4-8)
python3 run.py
```

## Self-healing design

1. **Bounded reflective retry loop** (`agent._run_step`). Each logical step
   (`search` → `aggregate` → `write`) runs up to `max_retries` (default 3)
   attempts. The loop can never spin forever.

2. **Reflective exception handler** (`agent._reflect_on_error`). On *any*
   exception it:
   - captures the full stack trace via `traceback.format_exc()`,
   - appends it back into the agent's own message history as a
     `[TOOL_ERROR]` **system message** (the reflection memory),
   - appends a generated `[SELF_CORRECTION]` prompt,
   - records the repair action and updates metrics.
   The agent never crashes — it absorbs the failure and decides what to do.

3. **Retry-vs-repair classification** (`agent._is_transient`).
   - `RateLimitException` / `JSONDecodeError` → *transient*: back off and retry
     the same call.
   - `ToolInputError` / unknown-tool (hallucination) → *deterministic*: the
     reasoner must mutate its arguments. The injected stack trace is the cue
     that drives the repaired call on the next attempt.

4. **Exponential backoff** (`agent._backoff`): `base * factor**(attempt-1)`,
   accumulated into the metrics so total wait time is auditable.

5. **Graceful give-up**: if a required step exhausts its budget the agent halts
   cleanly (`gave_up_steps` increments, `success=False`) instead of raising.

## What the test run proves

The harness triggers the compound task:

> "Search for customer data, calculate the average lifetime value from the
> database, and write the output file."

- **Scenario A** — flaky environment: `DatabaseQuery` throws transient errors;
  the agent backs off (0.1s → 0.2s) and recovers, then writes `ltv_report.json`.
- **Scenario B** — hallucination: the reasoner's first DB call uses
  plausible-but-wrong arguments (`operation='average'`, no ids); the reflection
  layer repairs them from the injected stack trace and recovers on attempt 2,
  writing `ltv_report_b.json`.

A full run is captured in `execution_log.txt`, including the per-attempt repair
log and the recovery metrics block:

```
"failures": 2, "failures_by_type": {"RateLimitException": 2},
"recoveries": 1, "retries": 2, "backoff_seconds": 0.3
```

Both scenarios end with the output file on disk
(`average_lifetime_value = 8200.0` over 5 customers) and `OVERALL: PASS`.
