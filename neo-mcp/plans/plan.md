# Self-Healing Agent — 3-Tier Enhancement Plan

## Goal
Enhance the self-healing agent across 10 systematic items (3 tiers) plus discretionary improvements, preserving existing architecture, docstring style, and trace output. After all changes, `python main.py` and `python -m pytest` must pass cleanly.

## Research Summary
- **Anthropic SDK**: Uses `anthropic.Anthropic(api_key=...)` client, `client.messages.create(model=..., max_tokens=..., system=..., messages=[{"role": "user"/"assistant", "content": ...}])` for the Messages API. Response content is `response.content[0].text`. Import lazily to avoid hard dependency.
- **pytest monkeypatch**: `monkeypatch.setattr('time.sleep', lambda s: None)` zeros out backoff delays for fast tests. Built-in fixture.
- **Model ID**: "claude-opus-4-8" is the current latest Anthropic model as of mid-2026.

## Approach
Incremental layered changes: Tier 1 (core recovery logic) → Tier 2 (production hardening) → Tier 3 (testing + polish). Each tier builds on the previous.

## Subtasks

1. **Add `_repair_args` method and wire `decide_next_action` into retry loop** (`agent.py`)
   - In `_execute_step` inside the `if attempt <= self._max_retries` branch, call `decide_next_action`
   - Handle "abort": return False with permanent failure + recovery_path entry
   - Handle "modify_query"/"switch_tool": call `_repair_args` then retry (don't sleep for deterministic errors)
   - Add `_repair_args` method that fixes bad column names in DatabaseQuery, sanitizes filenames in SecureWrite
   - Add `backoff_seconds` to recovery_metrics

2. **Add deterministic-vs-transient classifier** (`llm_sim.py`)
   - JSONDecodeError, RateLimitException → "retry" (transient)
   - ValueError, KeyError, unknown tool → "modify_query" or "abort" (deterministic)
   - Reuse in `decide_next_action`

3. **Add hallucination/bad-argument test scenario** (`main.py` + `tools.py`)
   - Add `run_hallucination_scenario()` that calls DatabaseQuery with bad column
   - DatabaseQuery validates column name, raises ValueError for unknown columns
   - Show before/after repair in trace output

4. **AnthropicPlanner class** (new `anthropic_planner.py`)
   - Implements `plan_goal`, `reflect`, `decide_next_action`
   - Uses Messages API with `claude-opus-4-8`
   - Lazy import of anthropic SDK
   - Falls back to LLMSimulator with warning if SDK missing or no API key
   - Wire selection in `main.py` via env var

5. **Standard message roles** (`agent.py`)
   - Change all `"role": "reflection"` to `"role": "system"` with `"[REFLECTION] "` content prefix
   - Audit all context.append calls — every role is system/user/assistant

6. **Security guard on SecureWrite** (`tools.py`)
   - Reject empty filenames, ".." traversal, absolute paths
   - Verify resolved path is within OUTPUT_DIR.resolve()
   - Raise ValueError on violation

7. **Non-blocking-friendly backoff + jitter** (`agent.py`)
   - `delay = min(base * (0.5 + random.random()), 8.0)` where base = 2^(attempt-1)
   - Accumulate total into `self._backoff_seconds`
   - Print in metrics summary (`main.py`)

8. **Pytest suite** (create `tests/test_*.py`)
   - Test classifier routes each error type correctly
   - Test permanent-failure → status=="partial" and exit code 1
   - Test `_repair_args` recovers bad column
   - Test SecureWrite rejects traversal
   - Test happy-path → status=="completed"
   - Monkeypatch time.sleep for speed
   - `python -m pytest` passes from project root

9. **Multi-seed / failure-injection harness**
   - Parameterize seed via env var or function arg
   - Test across multiple seeds (no crash, valid status)
   - Seed 7 → permanent failure test

10. **Remove remaining dead code**
    - Audit all files for unused imports, methods, branches

11. **Discretionary improvements**
    - Planner Protocol/ABC for shared interface
    - Structured logging helper (keep human-readable trace)
    - README.md with run/test/doc
    - Circuit-breaker / per-goal global retry budget
    - Type hints where missing
    - requirements-dev.txt

## Deliverables
| File Path | Description |
|-----------|-------------|
| `/home/azureuser/selfhealingPipeline/neo-mcp/agent.py` | Core agent with wired decide_next_action, _repair_args, jitter backoff, standard roles |
| `/home/azureuser/selfhealingPipeline/neo-mcp/llm_sim.py` | Updated with deterministic/transient classifier |
| `/home/azureuser/selfhealingPipeline/neo-mcp/tools.py` | SecureWrite security guard, DatabaseQuery column validation |
| `/home/azureuser/selfhealingPipeline/neo-mcp/main.py` | Two scenarios: normal + hallucination, AnthropicPlanner wiring |
| `/home/azureuser/selfhealingPipeline/neo-mcp/anthropic_planner.py` | Real-LLM planner with fallback |
| `/home/azureuser/selfhealingPipeline/neo-mcp/tests/test_agent.py` | Comprehensive pytest suite |
| `/home/azureuser/selfhealingPipeline/neo-mcp/tests/test_tools.py` | Tool security tests |
| `/home/azureuser/selfhealingPipeline/neo-mcp/tests/test_main.py` | Integration tests |
| `/home/azureuser/selfhealingPipeline/neo-mcp/README.md` | Documentation |
| `/home/azureuser/selfhealingPipeline/neo-mcp/requirements-dev.txt` | Dev dependencies |
| `/home/azureuser/selfhealingPipeline/neo-mcp/execution_log.md` | Updated execution log |

## Evaluation Criteria
- [ ] `python main.py` runs clean (exit 0) with both scenarios passing
- [ ] `python -m pytest` passes all tests (exit 0)
- [ ] Recovery metrics show backoff_seconds
- [ ] Hallucination scenario shows repair in action
- [ ] SecureWrite rejects traversal paths
- [ ] All context roles are system/user/assistant (no "reflection")
- [ ] execution_log.md documents new behavior

## Notes
- No GPU needed (mock tools, CPU-only)
- Anthropic API key from env var (ANTHROPIC_API_KEY) — offline fallback is LLMSimulator
- Seed 7 forces permanent failure path deterministically