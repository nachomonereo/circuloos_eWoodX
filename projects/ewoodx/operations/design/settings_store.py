"""
Persistent Settings & Prottay Hardware Configuration Store.

Reads and writes:
1. Operator preferences (`user_settings.json` inside `projects/ewoodx/app/config/`).
2. Master hardware parameters directly in Prottay's canonical config modules:
   - `projects/ewoodx/config/sensing.py`
   - `projects/ewoodx/config/projection.py`
   - `projects/ewoodx/config/communication.py`
   - `projects/ewoodx/config/synchronization.py`

Updating Prottay's config files uses the same clean constant-assignment update
strategy as `projects/ewoodx/operations/tune_angetube_camera.py`, preserving
all comments, formatting, and upstream compatibility.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from projects.ewoodx.config import (
    communication as comm_cfg,
    projection as proj_cfg,
    sensing as sense_cfg,
    synchronization as sync_cfg,
    workspace as ws_cfg,
)
from projects.ewoodx.config import design as design_cfg


def load_user_settings() -> dict[str, Any]:
    """Load operator-level settings merged with app_config defaults."""
    defaults: dict[str, Any] = {
        "language": design_cfg.DESIGN_DEFAULT_LANGUAGE,
        "input_mode": (
            design_cfg.DEFAULT_INPUT_MODE
            if design_cfg.ALLOW_SIMULATION_MODE
            else "live"
        ),
        "stream_policy": design_cfg.DEFAULT_STREAM_POLICY,
        "jitter_deadband_mm": design_cfg.REALTIME_JITTER_DEADBAND_MM,
        "jitter_deadband_deg": design_cfg.REALTIME_JITTER_DEADBAND_DEG,
        "auto_publish_projector": design_cfg.AUTO_PUBLISH_PROJECTOR_STREAM,
        "show_aruco_keepout": True,
        "show_projector_fov": True,
        "show_parallax_vectors": True,
        "sensing_equipment": design_cfg.DEFAULT_SENSING_EQUIPMENT,
        "segmentation_mode": design_cfg.DEFAULT_SEGMENTATION_MODE,
        "enable_handdraw": False,
        "enable_sensing_preview": True,
        "snap_enabled": design_cfg.DEFAULT_SNAP_ENABLED,
        "snap_edges": design_cfg.DEFAULT_SNAP_EDGES,
        "snap_center": design_cfg.DEFAULT_SNAP_CENTER,
        "snap_prior_boards": design_cfg.DEFAULT_SNAP_PRIOR_BOARDS,
        "snap_angle": design_cfg.DEFAULT_SNAP_ANGLE,
        "snap_threshold_mm": design_cfg.DEFAULT_SNAP_THRESHOLD_MM,
        "snap_margin_mm": design_cfg.DEFAULT_SNAP_MARGIN_MM,
    }
    path = design_cfg.DESIGN_USER_SETTINGS_PATH
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass

    if not design_cfg.ALLOW_SIMULATION_MODE:
        defaults["input_mode"] = "live"

    return defaults


def save_user_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Persist operator-level settings atomically to user_settings.json."""
    merged = load_user_settings()
    merged.update(settings)
    if not design_cfg.ALLOW_SIMULATION_MODE:
        merged["input_mode"] = "live"

    path = design_cfg.DESIGN_USER_SETTINGS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return merged


def read_master_hardware_config() -> dict[str, Any]:
    """Read Prottay's complete hardware, calibration, streaming, and sync config."""
    calib_root = Path(sense_cfg.CALIBRATION_ROOT)
    angetube_intr = calib_root / "webcam_angetube" / "intrinsic" / "camera_intrinsics.npz"
    angetube_extr = calib_root / "webcam_angetube" / "extrinsic" / "homography.npz"
    arducam_intr = calib_root / "arducam" / "intrinsic" / "camera_intrinsics.npz"
    arducam_extr = calib_root / "arducam" / "extrinsic" / "homography.npz"
    proj_mode = str(proj_cfg.PROJECTOR_CALIBRATION_MODE)
    proj_manual = calib_root / "projector" / "manual" / "projector_homography.npz"
    proj_auto = calib_root / "projector" / "automatic" / "projector_homography.npz"
    active_proj_file = proj_manual if proj_mode == "manual" else proj_auto

    return {
        "sensing": {
            "TABLE_WIDTH_MM": float(sense_cfg.TABLE_WIDTH_MM),
            "TABLE_HEIGHT_MM": float(sense_cfg.TABLE_HEIGHT_MM),
            "ANGETUBE_CAMERA_INDEX": int(sense_cfg.ANGETUBE_CAMERA_INDEX),
            "ANGETUBE_IMAGE_WIDTH": int(sense_cfg.ANGETUBE_IMAGE_WIDTH),
            "ANGETUBE_IMAGE_HEIGHT": int(sense_cfg.ANGETUBE_IMAGE_HEIGHT),
            "ANGETUBE_CAMERA_FPS": int(sense_cfg.ANGETUBE_CAMERA_FPS),
            "ANGETUBE_FOCUS_MODE": str(sense_cfg.ANGETUBE_FOCUS_MODE),
            "ANGETUBE_FOCUS_VALUE": int(sense_cfg.ANGETUBE_FOCUS_VALUE),
            "ANGETUBE_EXPOSURE_MODE": str(sense_cfg.ANGETUBE_EXPOSURE_MODE),
            "ANGETUBE_EXPOSURE_VALUE": int(sense_cfg.ANGETUBE_EXPOSURE_VALUE),
            "ANGETUBE_BRIGHTNESS": int(sense_cfg.ANGETUBE_BRIGHTNESS),
            "ANGETUBE_CONTRAST": int(sense_cfg.ANGETUBE_CONTRAST),
            "ANGETUBE_DIGITAL_ZOOM": float(sense_cfg.ANGETUBE_DIGITAL_ZOOM),
            "ANGETUBE_MARKER_SIZE_MM": float(sense_cfg.ANGETUBE_MARKER_SIZE_MM),
            "ANGETUBE_CAMERA_HEIGHT_MM": float(sense_cfg.ANGETUBE_CAMERA_HEIGHT_MM),
            "ARDUCAM_CAMERA_INDEX": int(sense_cfg.ARDUCAM_CAMERA_INDEX),
            "ARDUCAM_IMAGE_WIDTH": int(sense_cfg.ARDUCAM_IMAGE_WIDTH),
            "ARDUCAM_IMAGE_HEIGHT": int(sense_cfg.ARDUCAM_IMAGE_HEIGHT),
            "ARDUCAM_MARKER_SIZE_MM": float(sense_cfg.ARDUCAM_MARKER_SIZE_MM),
            "ARDUCAM_CAMERA_HEIGHT_MM": float(sense_cfg.ARDUCAM_CAMERA_HEIGHT_MM),
            "TIMBER_THICKNESS_MM": float(sense_cfg.TIMBER_THICKNESS_MM),
            "TIMBER_MIN_CONTOUR_AREA_PX": int(sense_cfg.TIMBER_MIN_CONTOUR_AREA_PX),
            "MULTI_TIMBER_MIN_CONTOUR_AREA_PX": int(sense_cfg.MULTI_TIMBER_MIN_CONTOUR_AREA_PX),
            "MULTI_TIMBER_MIN_HOLE_AREA_PX": int(sense_cfg.MULTI_TIMBER_MIN_HOLE_AREA_PX),
            "TIMBER_CONTOUR_APPROX_FACTOR": float(sense_cfg.TIMBER_CONTOUR_APPROX_FACTOR),
        },
        "projection": {
            "PROJECTOR_HEIGHT_MM": float(proj_cfg.PROJECTOR_HEIGHT_MM),
            "PROJECTOR_POS_X_MM": float(proj_cfg.PROJECTOR_POS_X_MM),
            "PROJECTOR_POS_Y_MM": float(proj_cfg.PROJECTOR_POS_Y_MM),
            "PROJECTOR_WIDTH": int(proj_cfg.PROJECTOR_WIDTH),
            "PROJECTOR_HEIGHT": int(proj_cfg.PROJECTOR_HEIGHT),
            "PROJECTOR_SCREEN_ORIGIN_X": int(proj_cfg.PROJECTOR_SCREEN_ORIGIN_X),
            "PROJECTOR_SCREEN_ORIGIN_Y": int(proj_cfg.PROJECTOR_SCREEN_ORIGIN_Y),
            "PROJECTOR_OFFSET_X_MM": float(proj_cfg.PROJECTOR_OFFSET_X_MM),
            "PROJECTOR_OFFSET_Y_MM": float(proj_cfg.PROJECTOR_OFFSET_Y_MM),
            "PROJECTOR_CALIBRATION_MODE": proj_mode,
        },
        "communication": {
            "STREAM_BIND_HOST": str(comm_cfg.STREAM_BIND_HOST),
            "STREAM_HOST": str(comm_cfg.STREAM_HOST),
            "SENSING_STREAM_PORT": int(comm_cfg.SENSING_STREAM_PORT),
            "PROJECTOR_STREAM_PORT": int(comm_cfg.PROJECTOR_STREAM_PORT),
            "CONTROLLER_STREAM_PORT": int(comm_cfg.CONTROLLER_STREAM_PORT),
            "STREAM_CAMERA_ID": str(comm_cfg.STREAM_CAMERA_ID),
            "STREAM_PROJECTOR_ID": str(comm_cfg.STREAM_PROJECTOR_ID),
            "STREAM_CONTROLLER_ID": str(comm_cfg.STREAM_CONTROLLER_ID),
        },
        "synchronization": {
            "ENABLE_SYNCHRONIZATION": bool(sync_cfg.ENABLE_SYNCHRONIZATION),
            "SYNC_SETTLING_TIME_MS": int(sync_cfg.SYNC_SETTLING_TIME_MS),
            "SYNC_DISCARD_FRAMES": int(sync_cfg.SYNC_DISCARD_FRAMES),
            "SYNC_MIN_PROJECTION_TIME_MS": int(sync_cfg.SYNC_MIN_PROJECTION_TIME_MS),
            "SYNC_COMMAND_TIMEOUT_MS": int(sync_cfg.SYNC_COMMAND_TIMEOUT_MS),
        },
        "calibration_status": {
            "angetube_intrinsic": angetube_intr.is_file(),
            "angetube_extrinsic": angetube_extr.is_file(),
            "arducam_intrinsic": arducam_intr.is_file(),
            "arducam_extrinsic": arducam_extr.is_file(),
            "projector_manual": proj_manual.is_file(),
            "projector_automatic": proj_auto.is_file(),
            "active_projector_file": str(active_proj_file),
            "active_projector_calibrated": active_proj_file.is_file(),
        },
    }


def _format_python_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".") if "." in f"{value:.4f}" else f"{value}.0"
    if isinstance(value, str):
        return repr(value)
    return repr(value)


def _patch_python_constants(file_path: Path, updates: dict[str, Any]) -> list[str]:
    """
    Safely replace module-level constant assignments in a Prottay config `.py` file.
    Handles both single-line `NAME = val` and multi-line parenthesized `NAME = (\n    val\n)`.
    """
    text = file_path.read_text(encoding="utf-8")
    updated_keys: list[str] = []

    for key, raw_val in updates.items():
        val = float(raw_val) if isinstance(raw_val, float) else raw_val
        lit = _format_python_literal(val)
        if isinstance(val, float) and "." not in lit:
            lit = f"{lit}.0"

        # Match either `KEY = value` or `KEY = (\n    value\n)` at top-level column 0
        pattern = re.compile(
            rf"^({re.escape(key)}\s*=\s*)(?:\(\s*[^\)]*?\s*\)|[^\r\n#]+)",
            flags=re.MULTILINE,
        )
        match = pattern.search(text)
        if match:
            existing = match.group(0)
            if "(" in existing and "\n" in existing:
                replacement = f"{match.group(1)}(\n    {lit}\n)"
            else:
                replacement = f"{match.group(1)}{lit}"
            text = text[:match.start()] + replacement + text[match.end():]
            updated_keys.append(key)

    if updated_keys:
        tmp = file_path.with_suffix(".py.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(file_path)

    return updated_keys


def apply_master_hardware_config(
    updates: dict[str, dict[str, Any]],
    persist_to_files: bool = True,
) -> dict[str, Any]:
    """
    Apply Master Settings changes in-memory and optionally persist them back to
    Prottay's `projects/ewoodx/config/*.py` files.
    """
    config_dir = Path(ws_cfg.EWOODX_PROJECT_ROOT) / "config"
    module_map = {
        "sensing": (sense_cfg, config_dir / "sensing.py"),
        "projection": (proj_cfg, config_dir / "projection.py"),
        "communication": (comm_cfg, config_dir / "communication.py"),
        "synchronization": (sync_cfg, config_dir / "synchronization.py"),
    }

    written: dict[str, list[str]] = {}
    for section, values in updates.items():
        if section not in module_map or not isinstance(values, dict):
            continue
        mod, py_path = module_map[section]
        clean_values: dict[str, Any] = {}
        for k, v in values.items():
            if hasattr(mod, k):
                setattr(mod, k, v)
                clean_values[k] = v
        if persist_to_files and clean_values and py_path.is_file():
            written[section] = _patch_python_constants(py_path, clean_values)
        else:
            written[section] = list(clean_values.keys())

    return {
        "persisted": persist_to_files,
        "updated": written,
        "config": read_master_hardware_config(),
    }
