import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from battery_tracker import gui

ROOT = Path(__file__).resolve().parent.parent


def _run_gui_script(script: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


class SelectionSummaryTests(unittest.TestCase):
    """The stats line shown while a chart range is selected."""

    def test_charging(self):
        points = [(0.0, 40, False), (2400.0, 88, True)]  # 40 -> 88 % in 40 min
        self.assertEqual(
            gui._selection_text(points, -1e9, 1e9),
            "40 min · +48% · 0.83 min/% · 50 min to full",  # rate * 60
        )

    def test_discharging(self):
        points = [(0.0, 97, False), (7200.0, 40, False)]  # 97 -> 40 % in 120 min
        self.assertEqual(
            gui._selection_text(points, -1e9, 1e9),
            "2h 00m · -57% · 2.11 min/% · 2h 06m to empty",  # rate * 60
        )

    def test_flat(self):
        points = [(0.0, 55, True), (600.0, 55, True)]
        self.assertEqual(gui._selection_text(points, -1e9, 1e9), "10 min · +0% · flat")

    def test_fewer_than_two_samples_selects_nothing(self):
        self.assertIsNone(gui._selection_text([], -1e9, 1e9))
        self.assertIsNone(gui._selection_text([(0.0, 50, False)], -1e9, 1e9))


class DashboardLifecycleTests(unittest.TestCase):
    def test_close_gc_and_reopen_does_not_crash(self):
        """Reproducing the hidden -> 30-min GC -> reopen-from-tray Tcl_AsyncDelete crash."""
        proc = _run_gui_script(
            """
            import gc, tempfile, time
            from pathlib import Path
            from battery_tracker.db import Database
            from battery_tracker.tracker import Tracker
            from battery_tracker import gui

            def close_window():
                d = gui._current
                assert d is not None
                # Invoke the real WM_DELETE_WINDOW handler on the Tk thread
                d.root.after(0, lambda r=d.root: r.tk.call(r.protocol("WM_DELETE_WINDOW")))
                del d
                deadline = time.time() + 5
                while time.time() < deadline:
                    cur = gui._current
                    if cur is None or not getattr(cur, "_visible", True):
                        break
                    time.sleep(0.05)
                time.sleep(0.2)

            with tempfile.TemporaryDirectory() as td:
                db = Database(Path(td) / "test.db")
                tracker = Tracker(db, notifier=None, interval=300)

                # Open, close/hide, simulate gen-2 GC on another thread, reopen from tray
                for _ in range(3):
                    gui.open_dashboard(tracker)
                    time.sleep(0.2)
                    assert gui._current is not None
                    close_window()
                    gc.collect()

                # Final reopen and clean shutdown
                gui.open_dashboard(tracker)
                time.sleep(0.2)
                gui.shutdown()
                gc.collect()
                db.close()
            """
        )
        self.assertEqual(
            proc.returncode, 0,
            f"Dashboard process crashed (rc={proc.returncode})\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )

    def test_reopen_after_hide_refreshes_and_restores_window(self):
        """Reopening a hidden dashboard restores visibility and reflects new samples."""
        proc = _run_gui_script(
            """
            import gc, tempfile, time
            from datetime import datetime, timezone
            from pathlib import Path
            from battery_tracker.battery import Reading
            from battery_tracker.db import Database
            from battery_tracker.tracker import Tracker
            from battery_tracker import gui

            with tempfile.TemporaryDirectory() as td:
                db = Database(Path(td) / "test.db")
                try:
                    db.add_reading(Reading(72, False, False, 3600, datetime.now(timezone.utc)))
                    tracker = Tracker(db, notifier=None, interval=300)

                    gui.open_dashboard(tracker)
                    time.sleep(0.25)

                    # Hide via WM_DELETE_WINDOW
                    d = gui._current
                    assert d is not None
                    d.root.after(0, lambda r=d.root: r.tk.call(r.protocol("WM_DELETE_WINDOW")))
                    del d
                    deadline = time.time() + 5
                    while time.time() < deadline:
                        cur = gui._current
                        if cur is None or not getattr(cur, "_visible", True):
                            break
                        time.sleep(0.05)

                    # Record a new reading while hidden and force cross-thread GC
                    db.add_reading(Reading(41, False, False, 1800, datetime.now(timezone.utc)))
                    gc.collect()

                    # Reopen from tray
                    gui.open_dashboard(tracker)
                    deadline = time.time() + 5
                    result = {}
                    while time.time() < deadline:
                        cur = gui._current
                        if cur is not None and getattr(cur, "_visible", True):
                            done = []
                            def inspect_ui(c=cur):
                                result["state"] = c.root.state()
                                result["percent"] = c.percent_label.cget("text")
                                done.append(True)
                            cur.root.after(0, inspect_ui)
                            t0 = time.time()
                            while not done and time.time() - t0 < 2:
                                time.sleep(0.02)
                            if result.get("state") == "normal" and result.get("percent") == "41%":
                                break
                        time.sleep(0.05)

                    assert result.get("state") == "normal", f"unexpected state: {result}"
                    assert result.get("percent") == "41%", f"unexpected percent: {result}"

                    gui.shutdown()
                    gc.collect()
                finally:
                    db.close()
            """
        )
        self.assertEqual(
            proc.returncode, 0,
            f"Reopen check failed (rc={proc.returncode})\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )

    def test_shutdown_leaves_no_orphan_tk_objects(self):
        """Shutting down tears down Tk on its own thread so cross-thread GC is safe."""
        proc = _run_gui_script(
            """
            import gc, tempfile, time, tkinter as tk
            from pathlib import Path
            from battery_tracker.db import Database
            from battery_tracker.tracker import Tracker
            from battery_tracker import gui

            with tempfile.TemporaryDirectory() as td:
                db = Database(Path(td) / "test.db")
                try:
                    tracker = Tracker(db, notifier=None, interval=300)

                    for _ in range(2):
                        gui.open_dashboard(tracker)
                        time.sleep(0.2)
                        gui.shutdown()
                        leftovers = [
                            type(o).__name__
                            for o in gc.get_objects()
                            if isinstance(o, (gui.Dashboard, tk.Tk))
                        ]
                        assert not leftovers, f"Leftover Tk objects after shutdown: {leftovers}"
                        gc.collect()
                finally:
                    db.close()
            """
        )
        self.assertEqual(
            proc.returncode, 0,
            f"Shutdown cleanup failed (rc={proc.returncode})\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )


    def test_drag_selection_shows_stats_and_click_clears(self):
        """Dragging on the canvas selects a range, shows its stats, click clears."""
        proc = _run_gui_script(
            """
            import gc, tempfile, time, types
            from datetime import datetime, timedelta, timezone
            from pathlib import Path
            from battery_tracker.battery import Reading
            from battery_tracker.db import Database
            from battery_tracker.tracker import Tracker
            from battery_tracker import gui

            with tempfile.TemporaryDirectory() as td:
                db = Database(Path(td) / "test.db")
                try:
                    # Charging run: 40 -> 84 %, one sample every 5 min over 55 min
                    start = datetime.now(timezone.utc) - timedelta(minutes=55)
                    for n in range(12):
                        taken = start + timedelta(minutes=5 * n)
                        db.add_reading(Reading(40 + 4 * n, True, True, 3600, taken))
                    tracker = Tracker(db, notifier=None, interval=300)

                    gui.open_dashboard(tracker)
                    time.sleep(0.25)
                    d = gui._current
                    assert d is not None

                    result = {}

                    def drive(d=d):
                        d._draw()  # make sure the chart geometry exists
                        t0, t1, x0, x1, y0, y1 = d._geom
                        scale = (x1 - x0) / (t1 - t0)
                        # A couple of pixels beyond the first/last sample so the
                        # float round-trip cannot drop them from the range
                        xa = x0 + (d._points[0][0] - t0) * scale - 2
                        xb = x0 + (d._points[-1][0] - t0) * scale + 2
                        ev = lambda x: types.SimpleNamespace(x=int(round(x)), y=(y0 + y1) // 2)
                        d._on_press(ev(xa))
                        d._on_drag(ev(xb))
                        result["drag_text"] = d.selection_label.cget("text")
                        d._on_release(ev(xb))
                        result["text"] = d.selection_label.cget("text")
                        result["sel"] = d._selection
                        result["band_items"] = len(d.canvas.find_withtag("sel"))
                        # A click without a drag clears the selection
                        d._on_press(ev(xb))
                        d._on_release(ev(xb))
                        result["cleared_text"] = d.selection_label.cget("text")
                        result["sel_after_click"] = d._selection
                        result["band_after_click"] = len(d.canvas.find_withtag("sel"))

                    d.root.after(0, drive)
                    deadline = time.time() + 5
                    while time.time() < deadline and "cleared_text" not in result:
                        time.sleep(0.05)
                    assert "cleared_text" in result, "driver never ran on the UI thread"

                    expected = "Selected   55 min · +44% · 1.25 min/% · 1h 15m to full   ·   click to clear"
                    assert result["text"] == expected, f"unexpected stats: {result['text']!r}"
                    assert result["sel"] is not None
                    assert result["band_items"] > 0, "selection band not drawn"
                    assert result["sel_after_click"] is None
                    assert result["band_after_click"] == 0, "selection band not cleared"
                    assert result["cleared_text"] == gui.SELECTION_HINT, result["cleared_text"]

                    gui.shutdown()
                    gc.collect()
                finally:
                    db.close()
            """
        )
        self.assertEqual(
            proc.returncode, 0,
            f"Drag selection failed (rc={proc.returncode})\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
