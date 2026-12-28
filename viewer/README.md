# Stage Layout Inspector / 逐级布局观察器

Standalone browser tool: [viewer/index.html](../viewer/index.html). No Python packages, ZCode process, Virtuoso VM, or internet connection required.

## Start

1. Download this branch or clone it.
2. Open `viewer/index.html` in Chrome/Edge. Or serve the repository with `python -m http.server 8765` and visit `http://localhost:8765/viewer/`.
3. Choose multi-stage inverters, fanout, two-stage feedback, or long-distance feedback.
4. Set stage count and click **生成布局**. Drag a stage up/down; click **优化高度** to compare.
5. Inspect red crossing marks, net labels, Manhattan line length and collision count. Export SVG and JSON.
6. Paste a custom spec with `devices`, `stages`, and `ports` and click **应用 JSON**.

## Model

- Stages have explicit input/output net lists and device membership.
- Each stage interface is a movable vertical net segment; a route attaches to the center of that interval in this first viewer.
- Neighboring stages use orthogonal polylines. Connections spanning more than one stage use logical IN/OUT labels, avoiding falsely depicting a long metal wire.
- The inspector checks pairwise crossings of displayed interstage polyline segments on a **single abstract drawing layer**. It does **not** check collisions with component bodies, text labels, pin spacing, same-net overlap, real layout layers, or design rules.
- Long feedback labels do not represent actual routed metal. DRC/LVS/PEX are **NOT_RUN**.

## Known limitations

- This is a visual sandbox implemented in browser JavaScript; it is **not yet connected to the Python `elastic_plan` or Virtuoso MCP tools**. Similar ideas are implemented independently for interactive inspection, so outputs may differ.
- A stage is a movable rigid box; individual devices cannot yet be repositioned independently.
- The vertical optimizer is a simple iterative heuristic, not a crossing-minimizing router. The crossing counter may increase after optimization.
- Feedback is not guaranteed to be physical-route feasible; name labels are schematic notation only.
- The viewer has not been run in the user's ZCode/Virtuoso VM. Test on the target browser before accepting it as validated.

## Suggested regression workflow

For each sample, capture before/after screenshots and JSON exports. Verify no missing ports, consistent net names, stable layout, no overlapping device bodies, and crossing count. Then add an obstacle-aware router, individual-device optimization, and PDK-specific physical routing validation.
