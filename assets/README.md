# Blog Artifacts

Hand-authored SVG infographics for [`../BLOG.md`](../BLOG.md). All share one design
system (Inter/system sans, slate text, amber = *Claude Code*, indigo = *Claude Code +
Neo MCP*, green = strengths). SVGs are the source of truth; PNGs are rendered previews.

| File | Used in blog section | Shows |
|------|----------------------|-------|
| `01-tool-failure-flow.svg` | Example: Tool Failure | Blind retry vs. classify → repair → retry → verify → record |
| `02-workflow-transformation.svg` | Workflow Transformation | Reliability bolted on later vs. built in from day one |
| `03-capability-matrix.svg` | Production Readiness Comparison | 9-capability scorecard across both systems |
| `04-architecture.svg` | What Changed With Neo MCP | Tightly coupled monolith vs. pluggable interface-based platform |

## Editing / re-rendering

Edit the `.svg` directly (plain XML). To regenerate the PNG previews:

```bash
cd assets
for f in *.svg; do python3 -c "import cairosvg; cairosvg.svg2png(url='$f', write_to='${f%.svg}.png', output_width=1060)"; done
```

(`pip install cairosvg`, or use `rsvg-convert`/Inkscape.) Validate XML with:

```bash
for f in *.svg; do python3 -c "import xml.dom.minidom; xml.dom.minidom.parse('$f')"; done
```
