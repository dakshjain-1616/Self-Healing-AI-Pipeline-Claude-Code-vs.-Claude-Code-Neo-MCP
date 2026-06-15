# Self-Healing Agent (neo-mcp)

A multi-step agent with self-healing capabilities: planner-based orchestration,
reflection on failures, exponential backoff with jitter, and intelligent
argument repair.

## Quick Start

```bash
# Run the default demo (uses offline LLMSimulator)
python main.py
```

This runs **two scenarios**:
1. **Normal compound goal** — search → database (with flaky transient failures)
   → write output file
2. **Hallucination repair** — database query with a bad column name is
   automatically repaired by `_repair_args`

## Prerequisites

- Python 3.10+
- No external API keys required for the offline demo

## Running Tests

```bash
# Install test dependencies
pip install -r requirements-dev.txt

# Run the test suite
python -m pytest tests/ -v

# Run with coverage
python -m pytest tests/ -v --cov=. --cov-report=term
```

### Multi-Seed Harness

The test suite includes a parameterised harness that runs the agent across seeds
`[1, 2, 3, 4, 5, 6, 8, 9, 10]` and asserts it never crashes. Seed 7 is
codified to produce `status == "partial"` (exit code 1).

You can also run individual seeds from the command line:

```bash
SEED=42 python main.py
```

## Real-LLM Path (Anthropic)

When the `ANTHROPIC_API_KEY` environment variable is set, the agent
automatically uses `AnthropicPlanner` — a planner backed by the Anthropic
Messages API (model `claude-opus-4-8`).

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
python main.py
```

If the SDK is not installed:

```bash
pip install anthropic
```

**Fallback behaviour**: If the API key or SDK is missing, the agent prints a
warning and falls back to `LLMSimulator` (offline deterministic planner).

## Architecture

```
planner_interface.py        ← ABC defining plan_goal / reflect / decide_next_action
├── llm_sim.py              ← LLMSimulator (offline, deterministic)
└── anthropic_planner.py    ← AnthropicPlanner (real LLM via API)
agent.py                    ← SelfHealingAgent with retry, repair, metrics
tools.py                    ← WebSearch, DatabaseQuery (flaky), SecureWrite
exceptions.py               ← RateLimitException, ToolExecutionError
main.py                     ← Entry point with both demo scenarios
```

### Self-Healing Flow

1. **Plan** — The planner decomposes a goal into ordered tool-call steps.
2. **Execute** — Each step is attempted. Transient failures (JSON decode, rate
   limits) trigger jittered exponential backoff and retry.
3. **Reflect** — On failure, a reflection message is appended to context.
4. **Classify** — `decide_next_action` determines whether the error is
   transient (retry) or deterministic (repair or abort).
5. **Repair** — `_repair_args` fixes bad arguments (e.g. unknown column →
   known-good column) and retries without backoff.
6. **Metrics** — All failures, retries, backoff time, and recovery steps are
   tracked.

## Project Files

| File | Purpose |
|------|---------|
| `agent.py` | `SelfHealingAgent` — core orchestration with retry/repair |
| `main.py` | Entry point (two demo scenarios) |
| `tools.py` | Mock tools (WebSearch, DatabaseQuery, SecureWrite) |
| `llm_sim.py` | Offline deterministic planner/reflector |
| `anthropic_planner.py` | Real-LLM planner via Anthropic API |
| `planner_interface.py` | ABC that both planners implement |
| `exceptions.py` | Custom exceptions (`RateLimitException`, `ToolExecutionError`) |
| `execution_log.md` | Execution report for the normal scenario |
| `tests/` | Pytest suite |

## Output

The agent writes results to `outputs/output.txt` in the project directory (e.g.
computed customer lifetime statistics).