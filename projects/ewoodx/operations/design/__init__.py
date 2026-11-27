"""eWoodX design operations package (physical limits, isolated simulation, settings)."""

from projects.ewoodx.operations.design.physical_limits import (
    analyze_physical_limits,
    compute_aruco_keepout_zones,
    compute_projector_fov_polygon,
    load_active_projector_geometry,
)
from projects.ewoodx.operations.design.settings_store import (
    apply_master_hardware_config,
    load_user_settings,
    read_master_hardware_config,
    save_user_settings,
)

__all__ = [
    "analyze_physical_limits",
    "apply_master_hardware_config",
    "compute_aruco_keepout_zones",
    "compute_projector_fov_polygon",
    "load_active_projector_geometry",
    "load_user_settings",
    "read_master_hardware_config",
    "save_user_settings",
]
