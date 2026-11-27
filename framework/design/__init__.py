"""
Generic, project-agnostic 2D design parsing, progressive nesting, mosaic
tiling, assembly parts extraction, SE(2) rigid re-anchoring, and magnetic
board-snap capabilities for the framework layer.

Zero dependencies on `projects.*` or any UI toolkit.
"""

from framework.design.mosaic_engine import (
    CompletedRegion,
    DesignTransform,
    MosaicConfig,
    MosaicEngine,
    clip_polyline_to_polygons,
    clip_polyline_to_rect,
    compute_board_edge_fiducials,
    effective_scale,
    extract_board_oriented_box,
    extract_polyline_parts,
    point_in_polygon,
    reanchor_transform_to_moved_board,
    suggest_next_board_offset,
    suggest_next_board_placement,
    workspace_to_scaled_design,
)
from framework.design.parsers import (
    ParsedDesign,
    parse_design_file,
    vectorize_raster_contours,
)
from framework.design.snap_engine import (
    SnapConfig,
    compute_board_margin_polygon,
    compute_board_snap,
    snap_rotation_to_board,
)

__all__ = [
    "CompletedRegion",
    "DesignTransform",
    "MosaicConfig",
    "MosaicEngine",
    "ParsedDesign",
    "SnapConfig",
    "clip_polyline_to_polygons",
    "clip_polyline_to_rect",
    "compute_board_edge_fiducials",
    "compute_board_margin_polygon",
    "compute_board_snap",
    "effective_scale",
    "extract_board_oriented_box",
    "extract_polyline_parts",
    "parse_design_file",
    "point_in_polygon",
    "reanchor_transform_to_moved_board",
    "snap_rotation_to_board",
    "suggest_next_board_offset",
    "suggest_next_board_placement",
    "vectorize_raster_contours",
    "workspace_to_scaled_design",
]
