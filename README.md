# Self-Healing AI Pipeline — Claude Code vs. Claude Code + Neo MCP

A side-by-side benchmark of two ways to build a **production-grade self-healing AI
agent**: one written with **Claude Code** alone, and one written with **Claude Code +
[Neo MCP](https://heyneo.com)**. Both solve the same compound task — *search for customer
data, calculate the average lifetime value from the database, and write an output file* —
against a deliberately flaky tool environment. The interesting result isn't the code; it's
how differently the two systems approach **failure recovery**.

> 📖 Read the write-up: **[BLOG.md](BLOG.md)**

## Get Neo

| | |
|---|---|
| 🌐 Website | **[heyneo.com](https://heyneo.com)** |
| 📚 Neo MCP docs | **[docs.heyneo.com/neo-mcp](https://docs.heyneo.com/neo-mcp)** |
| 🧩 VS Code extension | **[marketplace.visualstudio.com → NeoResearchInc.heyneo](https://marketplace.visualstudio.com/items?itemName=NeoResearchInc.heyneo)** |
| ▶️ Cursor extension | **[marketplace.cursorapi.com → NeoResearchInc.heyneo](https://marketplace.cursorapi.com/items/?itemName=NeoResearchInc.heyneo)** |

![Anatomy of a tool failure: Claude Code blindly retries the same call, while Claude Code + Neo MCP classifies the failure, repairs arguments, retries, verifies, and records the recovery path](assets/01-tool-failure-flow.svg)

---

## Repository layout

```
selfhealingPipeline/
├── BLOG.md            # The write-up comparing both approaches
├── assets/            # SVG infographics used in the blog (+ rendered PNG previews)
├── claudecode/        # Implementation A — Claude Code only (ReflectiveAgent)
└── neo-mcp/           # Implementation B — Claude Code + Neo MCP (SelfHealingAgent)
```

| Folder | What it is | Entry point |
|--------|-----------|-------------|
| [`claudecode/`](claudecode/) | Pure-Python reflective agent: bounded retry loop, stack-trace reflection, retry-vs-repair classification, exponential backoff. | `python3 run.py` |
| [`neo-mcp/`](neo-mcp/) | Modular, interface-based platform: pluggable planning engines, failure classifier, argument repair, backoff + jitter, security-guarded tools, metrics, and a pytest suite. | `python3 main.py` |
| [`assets/`](assets/) | Hand-authored SVG infographics for the blog. | see [`assets/README.md`](assets/README.md) |

Each implementation has its own README with full design notes:
[`claudecode/README.md`](claudecode/README.md) · [`neo-mcp/README.md`](neo-mcp/README.md).

---

## Quick start

Both implementations run **offline with zero dependencies** on the deterministic path
(Python 3.10+).

```bash
# Implementation A — Claude Code only
cd claudecode
python3 run.py

# Implementation B — Claude Code + Neo MCP
cd ../neo-mcp
python3 main.py
```

### Run the Neo MCP test suite

```bash
cd neo-mcp
pip install -r requirements-dev.txt
python3 -m pytest tests/ -v
```

### Drive planning with a real model (optional)

Both agents transparently switch from their offline deterministic planner to a real
**Claude (`claude-opus-4-8`)** planner when an API key is present:

```bash
export ANTHROPIC_API_KEY=sk-...
python3 main.py        # (or run.py) — no code changes needed
```

> The key is read from the environment only; never commit it. `.env` is gitignored.

---

## What the benchmark shows

| Capability | Claude Code | Claude Code + Neo MCP |
|------------|-------------|-----------------------|
| Functional agent | ✅ | ✅ |
| Retry handling | ✅ | ✅ |
| Failure classification | Limited | Comprehensive |
| Argument repair | ❌ | ✅ |
| Structured observability | Partial | Built-in |
| Pluggable planning engines | ❌ | ✅ |
| Testing maturity | Basic | Extensive |

Full discussion and infographics in **[BLOG.md](BLOG.md)**.

---

## Requirements

- Python **3.10+**
- No runtime dependencies for the offline path
- Optional: `anthropic` SDK + `ANTHROPIC_API_KEY` for the real-LLM planner
- Dev/testing: `pip install -r neo-mcp/requirements-dev.txt`

## License

MIT — see [`LICENSE`](LICENSE).
