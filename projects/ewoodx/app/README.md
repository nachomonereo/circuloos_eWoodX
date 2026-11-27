# `projects.ewoodx.app` — Thin Native PySide6 Desktop Shell

Follows Prottay's strict compartmentalized repository architecture so every layer lives separately, can be debugged independently, and stays reusable for new projects:

```text
framework/design/                            <- Generic project-agnostic CAD/nesting/snap engine (ZERO projects.* imports!)
├── parsers.py                                  DXF 1:1, PDF, Image + vectorize
├── mosaic_engine.py                            Progressive nesting, joint cuts, OBB parts, SE(2) re-anchor
└── snap_engine.py                              Oriented board-frame magnetic snap

projects/ewoodx/config/                      <- Centralized eWoodX configuration
└── design.py                                   ALLOW_SIMULATION_MODE, stream policy, snap & guardrail defaults

projects/ewoodx/operations/                  <- Concrete eWoodX operations (100% headless & independently debuggable)
├── streaming/design_stream_service.py          Real-time EWoodXStreamHost client & payload builder
├── design/
│   ├── physical_limits.py                      1780x1040 ArUco keep-out, 3D ceiling parallax, FOV, mm/px
│   ├── simulation_provider.py                  Isolated fake/simulation boards & sample generators
│   └── settings_store.py                       Operator settings + Prottay config/*.py persistence
└── design_composer.py                          EWoodXDesignComposer (mirrors sensing_composer & projector_composer)

projects/ewoodx/entrypoints/                 <- Standalone CLI / headless entrypoints
└── design_entrypoint.py                        Debug EWoodXDesignComposer headlessly without Qt

projects/ewoodx/app/                         <- Thin native PySide6 Qt6 UI shell ONLY
├── entrypoint.py                               QApplication launcher (offline, zero browser)
├── main_window.py                              Swiss-style operator window + Prottay ProcessManager
├── process_manager.py                          Prottay QProcess lifecycle manager
├── window_embedder.py                          Prottay Win32 HWND embedder
├── i18n.py                                     EN (default), ES, NL UI strings
├── assets/                                     WX logo & icon
├── ui/                                         Pure Qt6 widgets & dialogs (zero domain math)
└── tests/                                      Compartmentalized test suite + Prottay's opencv_viewer
```

## Debugging Each Compartment Independently

- **Generic framework (reusable in new projects):**
  `python -c "from framework.design import parse_design_file, MosaicEngine, compute_board_snap; print('OK')"`
- **Headless eWoodX design composer & physical limits (no Qt):**
  `python -m projects.ewoodx.entrypoints.design_entrypoint --mode simulation --demo --diagnose`
- **Full native desktop app:**
  `python -m projects.ewoodx.app.entrypoint` (or double-click Desktop **`WX`**)
- **Full test suite:**
  `python -m unittest projects.ewoodx.app.tests.test_wx_app -v`
