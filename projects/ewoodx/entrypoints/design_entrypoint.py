"""
eWoodX standalone design composer entrypoint (headless CLI / debugging).

Mirrors `sensing_entrypoint_stream.py` and `projector_entrypoint_stream.py` so
the design, nesting, physical-limits, snap, and real-time streaming pipeline
can be started, inspected, and debugged completely independently of the PySide6
desktop UI.

Run from repository root:
    python -m projects.ewoodx.entrypoints.design_entrypoint --mode live --connect-stream
    python -m projects.ewoodx.entrypoints.design_entrypoint --mode simulation --demo --diagnose
    python -m projects.ewoodx.entrypoints.design_entrypoint --design path/to/part.dxf --diagnose
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.ewoodx.config import (
    CONTROLLER_STREAM_PORT,
    STREAM_HOST,
)
from projects.ewoodx.operations.design_composer import (
    EWoodXDesignComposer,
)


class EWoodXDesignEntrypoint:
    """Configure and launch one standalone headless EWoodXDesignComposer."""

    def __init__(
        self,
        input_mode: str | None = None,
        demo: bool = False,
        design_file: Path | None = None,
        board_file: Path | None = None,
        connect_stream: bool = False,
        stream_host: str = STREAM_HOST,
        stream_port: int = CONTROLLER_STREAM_PORT,
        diagnose_only: bool = False,
    ) -> None:
        self.input_mode = input_mode
        self.demo = bool(demo)
        self.design_file = Path(design_file) if design_file else None
        self.board_file = Path(board_file) if board_file else None
        self.connect_stream = bool(connect_stream)
        self.stream_host = stream_host
        self.stream_port = int(stream_port)
        self.diagnose_only = bool(diagnose_only)

    def run(self) -> dict:
        composer = EWoodXDesignComposer(
            input_mode=self.input_mode,
            start_with_demo=self.demo,
        )

        try:
            if self.board_file is not None:
                composer.load_board_json_bytes(
                    self.board_file.read_bytes(),
                    self.board_file.name,
                )

            if self.design_file is not None:
                composer.load_design_bytes(
                    self.design_file.read_bytes(),
                    self.design_file.name,
                )

            if self.connect_stream:
                status = composer.stream_bridge.connect(
                    host=self.stream_host,
                    port=self.stream_port,
                )
                print(f"[eWoodX Design] Stream status: {status}", flush=True)

            snap = composer.get_state_snapshot()
            summary = {
                "input_mode": snap["input_mode"],
                "stream_policy": snap["stream_policy"],
                "board": {
                    "timber_id": snap["board"]["timber_id"],
                    "length_mm": snap["board"]["length_mm"],
                    "width_mm": snap["board"]["width_mm"],
                    "thickness_mm": snap["board"]["thickness_mm"],
                    "angle_deg": snap["board"]["angle_deg"],
                } if snap["board"] else None,
                "design": snap["design"]["filename"] if snap["design"] else None,
                "physical_limits": {
                    "ok": snap["physical_limits"]["ok"],
                    "aruco_occluded_ids": snap["physical_limits"]["aruco_occluded_ids"],
                    "max_parallax_shift_mm": snap["physical_limits"]["max_parallax_shift_mm"],
                    "mm_per_px": snap["physical_limits"]["mm_per_px"],
                    "warnings": [w["code"] for w in snap["physical_limits"]["warnings"]],
                },
                "snap_config": snap["snap_config"],
            }
            print(json.dumps(summary, indent=2), flush=True)

            if self.diagnose_only or not self.connect_stream:
                return summary

            print("[eWoodX Design] Streaming live. Press Ctrl+C to stop.", flush=True)
            while True:
                time.sleep(0.5)

        except KeyboardInterrupt:
            print("[eWoodX Design] Shutdown requested.", flush=True)
            return {}
        finally:
            composer.shutdown()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="eWoodX standalone design composer entrypoint")
    parser.add_argument("--mode", choices=["live", "simulation"], default=None)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--design", type=Path, default=None, help="Optional DXF/PDF/Image path")
    parser.add_argument("--board", type=Path, default=None, help="Optional board measurement JSON path")
    parser.add_argument("--connect-stream", action="store_true", help="Connect to EWoodXStreamHost")
    parser.add_argument("--host", type=str, default=STREAM_HOST)
    parser.add_argument("--port", type=int, default=CONTROLLER_STREAM_PORT)
    parser.add_argument("--diagnose", action="store_true", help="Print diagnostic JSON and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    ep = EWoodXDesignEntrypoint(
        input_mode=args.mode,
        demo=args.demo,
        design_file=args.design,
        board_file=args.board,
        connect_stream=args.connect_stream,
        stream_host=args.host,
        stream_port=args.port,
        diagnose_only=args.diagnose,
    )
    ep.run()


if __name__ == "__main__":
    main()
