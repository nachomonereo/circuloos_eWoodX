"""
eWoodX design, nesting, magnetic snap, and operator-runtime configuration.

Lives alongside `sensing.py`, `projection.py`, `communication.py`, and
`synchronization.py` in `projects/ewoodx/config/` so every project-level
setting is centralized and reusable across entrypoints, composers, and apps.
"""

from __future__ import annotations

from projects.ewoodx.config.workspace import (
    EWOODX_PROJECT_ROOT,
)


# ---------------------------------------------------------------------
# Design application identity & paths
# ---------------------------------------------------------------------

DESIGN_APP_NAME = "WX — eWoodX"
DESIGN_APP_SUBTITLE = "Timber Design & Projection"
DESIGN_DEFAULT_LANGUAGE = "en"  # "en" | "es" | "nl"

DESIGN_WINDOW_WIDTH = 1440
DESIGN_WINDOW_HEIGHT = 900

DESIGN_USER_SETTINGS_PATH = (
    EWOODX_PROJECT_ROOT
    / "config"
    / "design_user_settings.json"
)


# ---------------------------------------------------------------------
# Input Source & Simulation Disconnect Switch
# ---------------------------------------------------------------------
#
# PRODUCTION DEPLOYMENT NOTE:
# Set `ALLOW_SIMULATION_MODE = False` and `DEFAULT_INPUT_MODE = "live"`
# when deploying on the physical ceiling-camera + projector rig.
# When `ALLOW_SIMULATION_MODE` is False, ALL fake/simulated board
# generators in `operations/design/simulation_provider.py` are
# completely disconnected and hidden from the interface.

ALLOW_SIMULATION_MODE = True

# Active startup input mode:
#   "live"       -> Only real EWoodXStreamHost (`ewoodx.measurement`)
#                   and real `projector_runtime/timber_*_measurement.json`.
#   "simulation" -> Offline sandbox boards & sample CAD generators for
#                   development/training without physical hardware.
DEFAULT_INPUT_MODE = "simulation"


# ---------------------------------------------------------------------
# Real-Time Streaming & Workshop Safety
# ---------------------------------------------------------------------

# Incoming `ewoodx.measurement` handling policy:
#   "realtime_follow" -> Continuous real-time SE(2) tracking when the
#                        same board shifts slightly.
#   "freeze_on_cut"   -> Freezes projection once Project is active so
#                        hands, saw blades, and sawdust never corrupt cuts.
#   "manual_scan"     -> Updates board geometry only on explicit Re-Scan.
DEFAULT_STREAM_POLICY = "realtime_follow"

REALTIME_JITTER_DEADBAND_MM = 1.5
REALTIME_JITTER_DEADBAND_DEG = 0.35
REALTIME_MAX_UPDATE_HZ = 15.0
AUTO_PUBLISH_PROJECTOR_STREAM = True

STREAM_DESIGN_AGENT_ID = "ewoodx_design_controller_01"


# ---------------------------------------------------------------------
# Physical Hardware Guardrails
# ---------------------------------------------------------------------

# Extra clearance around the 4 corner ArUco markers beyond their physical
# size (150 mm Angetube / 100 mm Arducam) to account for 15 px dilation.
ARUCO_KEEP_OUT_CLEARANCE_MM = 12.0

# Minimum board aspect ratio accepted by SingleTimberSegmenter.
SINGLE_SEGMENTER_MIN_ASPECT_RATIO = 1.8

THICKNESS_PLATE_VALUES_MM = (10.0, 20.0, 30.0, 40.0)
MAX_RECOMMENDED_THICKNESS_MM = 120.0

DEFAULT_SENSING_EQUIPMENT = "webcam"   # "webcam" (Angetube 4K) | "arducam"
DEFAULT_SEGMENTATION_MODE = "multi"    # "single" | "multi"


# ---------------------------------------------------------------------
# Magnetic Board-Snap Defaults (Whole-Design Dragging)
# ---------------------------------------------------------------------

DEFAULT_SNAP_ENABLED = True
DEFAULT_SNAP_EDGES = True
DEFAULT_SNAP_CENTER = True
DEFAULT_SNAP_PRIOR_BOARDS = True
DEFAULT_SNAP_ANGLE = True
DEFAULT_SNAP_THRESHOLD_MM = 18.0
DEFAULT_SNAP_MARGIN_MM = 0.0


# ---------------------------------------------------------------------
# Default Design & Projection Colors
# ---------------------------------------------------------------------

DEFAULT_PROJECTION_COLORS = {
    "timber_color": "#FFFFFF",
    "cut_color": "#FF3B30",
    "mill_color": "#00DCFF",
    "point_color": "#30D158",
    "label_color": "#FFD60A",
}
