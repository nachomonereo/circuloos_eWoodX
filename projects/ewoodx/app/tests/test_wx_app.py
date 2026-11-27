"""
Automated Test Suite for WX — eWoodX Native Offline Desktop Application.

Covers:
  1. CAD/PDF/Image parsers & 1:1 DXF scale lock
  2. Progressive heterogeneous nesting, straight joint cuts, trim offcuts
  3. Assembly parts OBB/AABB cut list & CSV export
  4. Rigid SE(2) moved-board re-scan recovery (<0.25 mm error)
  5. Direct element select / scale / rotate / delete / Ctrl+Z undo
  6. Physical hardware limitations (ArUco keep-out occlusion, 3D ceiling
     parallax at (920, 50, 2300 mm), single-mode aspect ratio, projector FOV)
  7. New Project clean reset
  8. Strict LIVE HARDWARE vs SIMULATION fake-input disconnect
  9. Live end-to-end EWoodXStreamHost real-time streaming + freeze_on_cut
 10. Native PySide6 Qt window, Settings, and Master Settings rendering
"""

from __future__ import annotations

import os
import socket
import time
import unittest

import numpy as np

from framework.design.parsers import parse_design_file, vectorize_raster_contours
from framework.design.mosaic_engine import effective_scale, workspace_to_scaled_design
from projects.ewoodx.operations.design.physical_limits import analyze_physical_limits
from projects.ewoodx.operations.design_composer import EWoodXDesignComposer as WXDesignSession
from projects.ewoodx.operations.design.simulation_provider import (
    generate_sample_blueprint_pdf,
    generate_sample_fitting_dxf,
    generate_sample_sketch_png,
    make_custom_board_measurement,
)
from projects.ewoodx.operations.streaming.sensing_stream_service import SensingStreamService
from projects.ewoodx.operations.streaming.stream_host import EWoodXStreamHost


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestWXNativeApp(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        from projects.ewoodx.config import DESIGN_USER_SETTINGS_PATH
        cls._settings_path = DESIGN_USER_SETTINGS_PATH
        cls._orig_settings_bytes = (
            DESIGN_USER_SETTINGS_PATH.read_bytes()
            if DESIGN_USER_SETTINGS_PATH.is_file()
            else None
        )

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_settings_bytes is None:
            if cls._settings_path.is_file():
                cls._settings_path.unlink(missing_ok=True)
        else:
            cls._settings_path.write_bytes(cls._orig_settings_bytes)

    def test_dxf_pdf_image_parsers_and_scale_lock(self) -> None:
        session = WXDesignSession(input_mode="simulation")

        # DXF 1:1 strictly locked
        raw_dxf = generate_sample_fitting_dxf()
        s_dxf = session.load_design_bytes(raw_dxf, "panel.dxf")
        self.assertTrue(s_dxf["design"]["scale_locked"])
        s_try = session.update_transform(scale=4.0)
        self.assertAlmostEqual(s_try["mosaic"]["effective_scale"], 1.0, places=5)

        # PDF 1:1 or scaled
        raw_pdf = generate_sample_blueprint_pdf()
        s_pdf = session.load_design_bytes(raw_pdf, "plan.pdf")
        self.assertFalse(s_pdf["design"]["scale_locked"])
        self.assertTrue(s_pdf["design"]["needs_scale_prompt"])
        s_pdf5 = session.update_transform(scale=5.0, confirm_scale=True)
        self.assertAlmostEqual(s_pdf5["mosaic"]["effective_scale"], 5.0, places=3)
        self.assertFalse(s_pdf5["design"]["needs_scale_prompt"])

        # Image target width + vectorization
        raw_png = generate_sample_sketch_png()
        s_img = session.load_design_bytes(raw_png, "stencil.png")
        s_scaled = session.update_transform(target_width_mm=900.0)
        self.assertAlmostEqual(s_scaled["mosaic"]["scaled_width_mm"], 900.0, delta=1.5)
        s_vec = session.vectorize_current_raster()
        self.assertGreater(s_vec["design"]["polyline_count"], 2)

    def test_rhino_crlf_ac1021_dxf_and_3dface_mesh_support(self) -> None:
        import io as _io
        import ezdxf as _ezdxf

        # Build an AC1021 (AutoCAD 2007) DXF with Rhino-style entities + Windows CRLF
        doc = _ezdxf.new("R2007")
        doc.header["$INSUNITS"] = 4  # mm
        msp = doc.modelspace()
        # 2D POLYLINE (Rhino default export scheme)
        msp.add_polyline2d([(0, 0), (400, 0), (400, 250), (0, 250)], close=True, dxfattribs={"layer": "RhinoLayer "})
        # SPLINE (Rhino curved export)
        msp.add_spline([(20, 20), (150, 120), (280, 40), (360, 200)], degree=3)
        # CIRCLE + 3DFACE (Rhino mesh/surface fallback)
        msp.add_circle((200, 125), radius=45)
        msp.add_3dface([(50, 50, 0), (110, 50, 0), (110, 100, 0), (50, 100, 0)])

        buf = _io.StringIO()
        doc.write(buf)
        # Convert to Windows CRLF + UTF-8 BOM (exact Rhino export scenario)
        crlf_bytes = b"\xef\xbb\xbf" + buf.getvalue().replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")

        parsed = parse_design_file(crlf_bytes, "rhino_export_2007.dxf")
        self.assertTrue(parsed.scale_locked)
        self.assertEqual(parsed.source_units, "mm")
        self.assertEqual(len(parsed.polylines), 4)
        self.assertAlmostEqual(parsed.base_width_mm, 400.0, delta=0.5)
        self.assertAlmostEqual(parsed.base_height_mm, 250.0, delta=0.5)
        layer_names = {ly["name"] for ly in parsed.layers}
        self.assertIn("RhinoLayer", layer_names)

        # Verify desktop entrypoint imports cleanly (no broken symbols)
        import projects.ewoodx.app.entrypoint as app_ep
        self.assertTrue(callable(app_ep.main))

    def test_progressive_nesting_joint_cuts_and_new_project_reset(self) -> None:
        session = WXDesignSession(input_mode="simulation", start_with_demo=True)
        s1 = session.get_state_snapshot()
        prog1 = s1["mosaic"]["progressive"]
        self.assertEqual(prog1["completed_count"], 1)
        self.assertEqual(len(prog1["joint_cut_lines"]), 1)
        self.assertAlmostEqual(prog1["joint_cut_lines"][0]["length_mm"], 800.0, delta=6.0)
        self.assertGreater(prog1["material_stats"]["utilization_pct"], 85.0)

        # Commit board #2, advance to #3 (1500x560 plank @ 40 mm)
        session.commit_current_board()
        s3 = session.load_simulation_board("board_1500x560_plank")
        self.assertEqual(s3["mosaic"]["progressive"]["completed_count"], 2)
        self.assertGreater(s3["physical_limits"]["max_parallax_shift_mm"], 10.0)

        # New Project resets everything cleanly & blanks projector!
        session.toggle_projection(blanked=False)
        self.assertFalse(session.get_state_snapshot()["projector_display"]["blanked"])
        s_new = session.new_project(keep_current_board=True)
        self.assertIsNone(s_new["design"])
        self.assertEqual(s_new["mosaic"]["progressive"]["completed_count"], 0)
        self.assertTrue(s_new["projector_display"]["blanked"])
        self.assertIsNotNone(s_new["board"])  # Physical board kept on table

    def test_physical_limitations_aruco_parallax_and_single_aspect(self) -> None:
        session = WXDesignSession(input_mode="simulation")
        # 1200x800 centered on 1780x1040 clears all 4 150mm corner ArUco markers
        s_ok = session.get_state_snapshot()
        self.assertEqual(s_ok["physical_limits"]["aruco_occluded_ids"], [])
        self.assertTrue(s_ok["physical_limits"]["ok"])

        # 1700x960 overlaps ALL 4 corner ArUco markers!
        s_hit = session.load_simulation_board("board_aruco_warning")
        phys_hit = s_hit["physical_limits"]
        self.assertEqual(sorted(phys_hit["aruco_occluded_ids"]), [0, 1, 2, 3])
        self.assertFalse(phys_hit["ok"])
        codes = {w["code"] for w in phys_hit["warnings"]}
        self.assertIn("aruco_occluded", codes)
        self.assertIn("high_parallax", codes)  # 40 mm thickness near Y=1000 mm -> ~16.8 mm shift!
        self.assertGreater(phys_hit["max_parallax_shift_mm"], 15.0)

        # Square board in SINGLE segmentation mode triggers aspect ratio < 1.8 warning
        session.update_operator_preferences({"segmentation_mode": "single"})
        s_sq = session.set_simulation_custom_board(length_mm=700.0, width_mm=650.0, thickness_mm=20.0)
        codes_sq = {w["code"] for w in s_sq["physical_limits"]["warnings"]}
        self.assertIn("single_aspect_risk", codes_sq)

    def test_live_mode_strictly_disconnects_simulation_generators(self) -> None:
        session = WXDesignSession(input_mode="simulation")
        self.assertEqual(session.input_mode, "simulation")
        self.assertIsNotNone(session.board_summary)

        # Switch to LIVE HARDWARE -> simulated board detached, fake generators raise PermissionError!
        s_live = session.set_input_mode("live")
        self.assertEqual(s_live["input_mode"], "live")
        if s_live["board"] is not None:
            self.assertFalse(str(s_live["board"].get("source", "")).startswith("SIM"))

        with self.assertRaises(PermissionError):
            session.load_simulation_board("board_1200x800")
        with self.assertRaises(PermissionError):
            session.load_simulation_design("mosaic_large_dxf")
        with self.assertRaises(PermissionError):
            session.set_simulation_custom_board(1000.0, 600.0)

    def test_assembly_parts_rescan_and_element_edit_undo(self) -> None:
        session = WXDesignSession(input_mode="simulation")
        s_asm = session.load_simulation_design("assembly_frame_dxf")
        parts = s_asm["mosaic"]["parts"]
        self.assertEqual(parts["total_count"], 10)
        self.assertEqual(parts["group_count"], 4)
        tilted = [it for it in parts["items"] if not it["is_orthogonal"]]
        self.assertEqual(len(tilted), 2)
        self.assertAlmostEqual(tilted[0]["length_mm"], 620.0, delta=1.5)
        self.assertAlmostEqual(tilted[0]["width_mm"], 65.0, delta=1.5)

        csv_txt = session.build_parts_csv().decode("utf-8-sig")
        self.assertIn("Length_OBB_mm", csv_txt)

        # Element transform, delete, undo x2
        eid = parts["items"][0]["elem_id"]
        orig_count = len(s_asm["mosaic"]["world_design"]["polylines"])
        session.edit_design_element(eid, action="transform", delta_x_mm=30.0, delta_y_mm=-20.0, delta_rotation_deg=25.0, scale_factor=1.2)
        s_del = session.edit_design_element(eid, action="delete")
        self.assertEqual(len(s_del["mosaic"]["world_design"]["polylines"]), orig_count - 1)
        s_u1 = session.undo_design_edit()
        self.assertEqual(len(s_u1["mosaic"]["world_design"]["polylines"]), orig_count)

        # Rigid SE(2) moved-board re-scan accuracy (<0.25 mm error!)
        s_before = session.get_state_snapshot()
        s_sc = effective_scale(session.design, session.transform)
        sw = session.design.base_width_mm * s_sc
        sh = session.design.base_height_mm * s_sc
        before_local = [
            workspace_to_scaled_design(pt[0], pt[1], sw, sh, session.transform)
            for pt in s_before["board"]["contours_mm"][0]
        ]
        res = session.rescan_moved_board(dx_mm=70.0, dy_mm=-30.0, d_angle_deg=5.0, auto_project=True)
        after_local = [
            workspace_to_scaled_design(pt[0], pt[1], sw, sh, session.transform)
            for pt in res["state"]["board"]["contours_mm"][0]
        ]
        for pb, pa in zip(before_local, after_local):
            self.assertLess(float(np.hypot(pa[0] - pb[0], pa[1] - pb[1])), 0.25)

    def test_realtime_stream_host_live_intake_and_freeze_on_cut(self) -> None:
        p_sense, p_proj, p_ctrl = _free_port(), _free_port(), _free_port()
        host = EWoodXStreamHost(
            host="127.0.0.1",
            sensing_port=p_sense,
            projector_port=p_proj,
            controller_port=p_ctrl,
        )
        host.start()
        cam = SensingStreamService(agent_id="test_cam_01", host="127.0.0.1", port=p_sense)
        session = WXDesignSession(input_mode="live")
        session.set_stream_policy("realtime_follow")
        try:
            cam.start()
            conn = session.stream_bridge.connect(host="127.0.0.1", port=p_ctrl)
            self.assertTrue(conn["connected"])

            # Publish real-time measurement frame #1 from Prottay's SensingStreamService
            m1 = make_custom_board_measurement(length_mm=1150.0, width_mm=740.0, thickness_mm=20.0, timber_id="LIVE-01")
            cam.publish_measurement(m1, frame_id=1, valid=True)

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if session.board_summary and session.board_summary.get("timber_id") == "LIVE-01":
                    break
                time.sleep(0.05)

            self.assertIsNotNone(session.board_summary)
            self.assertEqual(session.board_summary["timber_id"], "LIVE-01")

            # Enable Freeze-on-Cut while actively projecting -> new frame must be buffered, NOT overwrite!
            session.set_stream_policy("freeze_on_cut")
            session.toggle_projection(blanked=False)
            m2 = make_custom_board_measurement(length_mm=900.0, width_mm=600.0, thickness_mm=30.0, timber_id="LIVE-02")
            cam.publish_measurement(m2, frame_id=2, valid=True)
            time.sleep(0.25)
            self.assertEqual(session.board_summary["timber_id"], "LIVE-01")
            self.assertIsNotNone(session.pending_live_measurement)

            # Pressing Re-Scan explicitly applies the buffered live frame!
            session.rescan_moved_board(auto_project=True)
            self.assertEqual(session.board_summary["timber_id"], "LIVE-02")
        finally:
            session.shutdown()
            cam.stop()
            host.stop()

    def test_board_magnetic_snap_edges_center_margin_angled_and_prior(self) -> None:
        from framework.design.snap_engine import SnapConfig, compute_board_snap, snap_rotation_to_board

        session = WXDesignSession(input_mode="simulation")
        session.load_simulation_board("board_1200x800")
        snap0 = session.load_simulation_design("panel_fit_dxf")
        bb = snap0["board"]["bounds"]
        corners = snap0["mosaic"]["design_corners"]

        # 1. Snap to board Left + Bottom edge with 10 mm inner margin
        cfg = SnapConfig(enabled=True, snap_edges=True, snap_center=True, threshold_mm=20.0, margin_mm=10.0)
        d_min_x = min(c[0] for c in corners)
        d_min_y = min(c[1] for c in corners)
        # Drag within 9 mm of the (min_x + 10, min_y + 10) inset corner
        raw_dx = (bb["min_x"] + 10.0 - d_min_x) + 7.5
        raw_dy = (bb["min_y"] + 10.0 - d_min_y) - 6.0
        res = compute_board_snap(
            raw_dx, raw_dy, corners, snap0["board"]["contours_mm"],
            (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]), cfg,
        )
        self.assertTrue(res["snapped"])
        self.assertTrue(res["snapped_u"])
        self.assertTrue(res["snapped_v"])
        self.assertAlmostEqual(d_min_x + res["dx_mm"], bb["min_x"] + 10.0, delta=0.1)
        self.assertAlmostEqual(d_min_y + res["dy_mm"], bb["min_y"] + 10.0, delta=0.1)
        self.assertEqual(len(res["guides"]), 2)

        # 2. Snap to board centerlines
        d_cx = 0.5 * (min(c[0] for c in corners) + max(c[0] for c in corners))
        d_cy = 0.5 * (min(c[1] for c in corners) + max(c[1] for c in corners))
        res_c = compute_board_snap(
            (bb["center_x"] - d_cx) + 5.0,
            (bb["center_y"] - d_cy) - 4.0,
            corners, snap0["board"]["contours_mm"],
            (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]),
            SnapConfig(enabled=True, snap_edges=False, snap_center=True, threshold_mm=18.0),
        )
        self.assertEqual(res_c["summary"], "SNAP · BOARD CENTER")
        self.assertAlmostEqual(d_cx + res_c["dx_mm"], bb["center_x"], delta=0.1)
        self.assertAlmostEqual(d_cy + res_c["dy_mm"], bb["center_y"], delta=0.1)

        # 3. Angle snap to rotated board (+5.5 deg -> +95.5 deg)
        snapped_ang, did_snap = snap_rotation_to_board(94.0, 5.5, cfg)
        self.assertTrue(did_snap)
        self.assertAlmostEqual(snapped_ang, 95.5, delta=0.05)

        # 4. Disabled snap passes raw dx/dy untouched
        res_off = compute_board_snap(
            raw_dx, raw_dy, corners, snap0["board"]["contours_mm"],
            (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]),
            SnapConfig(enabled=False),
        )
        self.assertFalse(res_off["snapped"])
        self.assertAlmostEqual(res_off["dx_mm"], raw_dx, places=3)

    def test_native_qt_window_and_dialogs_instantiate_offline(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from projects.ewoodx.app.main_window import EWoodXMainWindow
        from projects.ewoodx.app.ui import MasterSettingsDialog, OperatorSettingsDialog

        app = QApplication.instance() or QApplication([])
        win = EWoodXMainWindow(input_mode="simulation", start_with_demo=True, lang="en")
        win.resize(1360, 840)
        win.show()
        app.processEvents()
        pm = win.grab()
        self.assertGreater(pm.width(), 1000)
        self.assertGreater(pm.height(), 700)

        dlg_set = OperatorSettingsDialog(win.session, lang="en", parent=win)
        dlg_set.show()
        app.processEvents()
        self.assertGreater(dlg_set.grab().width(), 400)
        dlg_set.close()

        dlg_master = MasterSettingsDialog(win.session, win.process_manager, [], lang="en", parent=win)
        dlg_master.show()
        app.processEvents()
        self.assertGreater(dlg_master.grab().width(), 700)
        dlg_master.close()
        win.close()


if __name__ == "__main__":
    unittest.main()
