# Framework Design (`framework.design`)

Generic, project-agnostic 2D design, progressive nesting, assembly cut-list, SE(2) rigid re-anchoring, and magnetic board-snap primitives.

Follows the core framework boundary: **zero imports from `projects.*` and zero UI/Qt/web dependencies**, so any new project in `projects/` can reuse these capabilities directly and debug them independently.

## Package Structure

```text
framework/design/
├── __init__.py       # Public framework API
├── parsers.py        # DXF (1:1 locked), PDF (vector + raster), Image + contour vectorization
├── mosaic_engine.py  # Progressive nesting, straight joint cut lines, trim offcuts, assembly OBB parts, SE(2) re-anchor
└── snap_engine.py    # Oriented board-frame magnetic snap (edges, centerlines, prior boards, angle)
```
