# eWoodX Design Operations (`projects.ewoodx.operations.design`)

Concrete eWoodX design operations compartmentalized for independent testing and debugging, matching `operations/vision/`, `operations/projection/`, and `operations/synchronization/`.

## Modules

| Module | Responsibility |
|---|---|
| `physical_limits.py` | Evaluates physical eWoodX rig limits: `1780 × 1040 mm` table, 4 corner ArUco keep-out zones, 3D ceiling parallax at `(920, 50, 2300 mm)`, calibrated projector FOV, `mm/px`, and `SingleTimberSegmenter` aspect ratio constraints. |
| `simulation_provider.py` | Completely isolated offline board & sample CAD generator. Never imported or invoked when `input_mode == "live"` or `ALLOW_SIMULATION_MODE = False`. |
| `settings_store.py` | Reads/writes operator preferences and safely patches Prottay's `projects/ewoodx/config/*.py` files for Master Settings. |

Coordinator: [`projects/ewoodx/operations/design_composer.py`](../design_composer.py) (`EWoodXDesignComposer`).
Streaming endpoint: [`projects/ewoodx/operations/streaming/design_stream_service.py`](../streaming/design_stream_service.py) (`DesignStreamService`).
Standalone debug entrypoint: [`projects/ewoodx/entrypoints/design_entrypoint.py`](../../entrypoints/design_entrypoint.py).
