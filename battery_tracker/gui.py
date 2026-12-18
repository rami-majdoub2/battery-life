"""Dashboard window: battery percentage over time, drawn with tkinter.

Threading model: all Tk objects live on a single long-lived UI thread that
owns one hidden tk.Tk root for the whole process. A Tcl interpreter must only
be used and torn down on the thread that created it — if one is left for
Python's cyclic GC, the collection can run on any thread and Tcl aborts the
process ("Tcl_AsyncDelete: async handler deleted by the wrong thread").
Closing the dashboard therefore only hides the window and frees the widgets
here on the UI thread; reopening rebuilds them on the same root.
"""
from __future__ import annotations

import bisect
import gc
import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone

import tkinter as tk
from tkinter import font as tkfont

from .theme import palette

log = logging.getLogger(__name__)

# (key, label, span); span None means everything ever recorded.
# The first entry is the range the dashboard opens with.
RANGES = [
    ("12h", "12 h", timedelta(hours=12)),
    ("24h", "24 h", timedelta(hours=24)),
    ("3d", "3 days", timedelta(days=3)),
    ("7d", "7 days", timedelta(days=7)),
    ("30d", "30 days", timedelta(days=30)),
    ("all", "All", None),
]
# The line is broken where samples are further apart than this (tracker not running)
GAP_SECONDS = 15 * 60
# Candidate spacing between x-axis labels, in seconds
TICK_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 3 * 3600, 6 * 3600, 12 * 3600,
              86400, 2 * 86400, 7 * 86400, 14 * 86400, 30 * 86400, 90 * 86400, 365 * 86400]
REFRESH_SECONDS = 30

FONT = ("Segoe UI", 10)
SMALL = ("Segoe UI", 9)
# Shown under the chart until the user drags a range on it
SELECTION_HINT = "Drag on the chart to measure a range"

_lock = threading.Lock()
_root: tk.Tk | None = None            # hidden window owned by the UI thread
_current: "Dashboard | None" = None   # the open dashboard, if any
_tracker = None                       # tracker to open on the next pending open
_ui_thread: threading.Thread | None = None
_ui_failed = threading.Event()        # the window could not be created
_open_pending = threading.Event()
_quit_pending = threading.Event()


def open_dashboard(tracker) -> None:
    """Show the dashboard, or bring the existing one to the front.

    Safe to call from any thread (tray menu, single-instance guard); the work
    happens on the UI thread. Returns once the window is up (or after a short
    timeout if it could not be created).
    """
    global _tracker
    with _lock:
        if _current is not None:
            _current.request_lift()
            return
        _tracker = tracker
        _open_pending.set()
        _ensure_ui_thread_locked()

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with _lock:
            if _current is not None or _ui_failed.is_set():
                return
        time.sleep(0.02)


def close_dashboard(timeout: float = 5.0) -> bool:
    """Hide the dashboard window; the tray and the UI thread keep running."""
    with _lock:
        dashboard = _current
    if dashboard is None:
        return True
    dashboard.request_close()
    del dashboard
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with _lock:
            if _current is None:
                return True
        time.sleep(0.02)
    return False


def shutdown(timeout: float = 5.0) -> None:
    """Quit the UI thread, freeing Tcl on the thread that owns it.

    Called on app exit so no interpreter is left behind for interpreter
    finalization to collect from the wrong thread.
    """
    with _lock:
        thread = _ui_thread
        dashboard = _current
    if thread is None or not thread.is_alive():
        return
    if dashboard is not None:
        dashboard.request_close()
        del dashboard
    _quit_pending.set()
    if thread is not threading.current_thread():
        thread.join(timeout)


def _ensure_ui_thread_locked() -> None:
    global _ui_thread
    if _ui_thread is not None and _ui_thread.is_alive():
        return
    _ui_failed.clear()
    _quit_pending.clear()
    _ui_thread = threading.Thread(target=_ui_main, name="dashboard", daemon=True)
    _ui_thread.start()


def _on_wm_delete() -> None:
    with _lock:
        dashboard = _current
    if dashboard is not None:
        dashboard._close()


def _ui_main() -> None:
    """The Tk thread: owns the interpreter for the whole process lifetime."""
    global _root, _ui_thread, _tracker
    root = None
    watch = None
    try:
        try:
            root = tk.Tk()
        except Exception:
            log.exception("Could not create the dashboard window")
            _ui_failed.set()
            return
        root.withdraw()
        root.report_callback_exception = _log_tk_error
        root.protocol("WM_DELETE_WINDOW", _on_wm_delete)
        with _lock:
            _root = root

        def watch():
            global _current
            with _lock:
                open_wanted = _current is None and _open_pending.is_set()
                quit_wanted = _quit_pending.is_set() and not _open_pending.is_set()
                tracker = _tracker
            if open_wanted:
                _open_pending.clear()
                try:
                    dashboard = Dashboard(tracker)
                    dashboard.show()
                except Exception:
                    log.exception("Could not create the dashboard window")
                    _ui_failed.set()
                else:
                    with _lock:
                        _current = dashboard
            elif quit_wanted and _current is None:
                root.quit()
                return
            root.after(120, watch)

        root.after(120, watch)
        root.mainloop()
    finally:
        with _lock:
            dashboard = _current
        if dashboard is not None:   # quitting with the window still open
            dashboard._close()
        dashboard = None
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
        with _lock:
            if _root is root:
                _root = None
            _ui_thread = None
            _tracker = None
        # Finalize the Tcl interpreter and any cyclic wrappers on this thread
        # before it exits, so cross-thread GC never touches them.
        watch = None
        root = None
        gc.collect()


def _log_tk_error(exc_type, exc_value, traceback):
    log.error("Dashboard error", exc_info=(exc_type, exc_value, traceback))


def _require_root() -> tk.Tk:
    with _lock:
        root = _root
    if root is None:
        raise RuntimeError("The dashboard UI thread is not running")
    return root


def _fmt_duration(seconds: int) -> str:
    hours, minutes = divmod(int(seconds) // 60, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes} min"


def _fmt_rate(rate: float) -> str:
    """Two decimals without trailing zeros: 40/48 -> "0.83", 120/57 -> "2.1"."""
    return f"{rate:.2f}".rstrip("0").rstrip(".")


def _selection_text(points: list, ta: float, tb: float) -> str | None:
    """Summary for the samples inside [ta, tb]: duration · change · rate ·
    how long a 60-point charge (net charging) or discharge (net discharging)
    would take at that rate. ``None`` when fewer than two samples fall inside."""
    inside = [p for p in points if ta <= p[0] <= tb]
    if len(inside) < 2:
        return None
    first, last = inside[0], inside[-1]
    minutes = (last[0] - first[0]) / 60
    change = last[1] - first[1]
    text = f"{_fmt_duration(minutes * 60)} · {change:+d}%"
    if change == 0:
        return f"{text} · flat"
    rate = minutes / abs(change)  # minutes per percentage point
    text += f" · {_fmt_rate(rate)} min/%"
    direction = "to full" if change > 0 else "to empty"
    return f"{text} · {_fmt_duration(rate * 3600)} {direction}"


def _status_text(record) -> str:
    if not record.ac_online:
        text = "On battery"
    elif record.charging:
        text = "Plugged in, charging"
    elif record.percent >= 100:
        text = "Plugged in, fully charged"
    else:
        text = "Plugged in"
    left = record.time_left
    if left and 0 < left < 24 * 3600:
        text += f"  ·  about {_fmt_duration(left)} {'to full' if record.ac_online else 'left'}"
    return text


def _tick_format(step: int, span: float) -> str:
    if step >= 86400:
        return "%d %b %y" if span > 400 * 86400 else "%d %b"
    return "%a %H:%M" if span > 1.5 * 86400 else "%H:%M"


def _first_tick(t0: float, step: int) -> float:
    """The first label time at or after ``t0``: local midnight for day steps,
    otherwise a whole multiple of the step."""
    if step >= 86400:
        local = datetime.fromtimestamp(t0).astimezone()
        tick = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    else:
        tick = math.floor(t0 / step) * step
    while tick < t0:
        tick += step
    return tick


def _downsample(points: list, t0: float, t1: float, buckets: int) -> list:
    """Average points into at most ``buckets`` time buckets so wide ranges stay cheap to draw."""
    if len(points) <= buckets:
        return points
    span = t1 - t0
    sums: dict[int, list] = {}
    for ts, pct, online in points:
        index = min(int((ts - t0) / span * buckets), buckets - 1)
        entry = sums.setdefault(index, [0.0, 0, 0, 0.0])  # Σpct, n, plugged-in n, Σts
        entry[0] += pct
        entry[1] += 1
        entry[2] += online
        entry[3] += ts
    return [
        (e[3] / e[1], e[0] / e[1], e[2] * 2 >= e[1])
        for _, e in sorted(sums.items())
    ]


class Dashboard:
    def __init__(self, tracker):
        self.tracker = tracker
        self.db = tracker.db
        self.pal = palette()
        self.span = RANGES[0][2]
        self._points: list = []      # (timestamp, percent, ac_online) in the selected range
        self._ts_list: list = []
        self._alerts: list = []
        self._geom = None            # (t0, t1, x0, x1, y0, y1) of the last draw
        self._selection = None       # (t_start, t_end) of the drag-selected range
        self._selecting = False      # a drag is in progress
        self._anchor_x = 0           # where the drag started, in canvas pixels
        self._lift = threading.Event()
        self._dirty = threading.Event()
        self._close_requested = threading.Event()
        self._closed = False
        self._poll_id: str | None = None
        self._last_refresh = 0.0

        self.root = _require_root()
        scale = self.root.tk.call("tk", "scaling") / (96 / 72)  # 1.0 at 100% DPI
        # Sized in logical units, but never so large it fills a scaled screen.
        width = min(int(980 * scale), int(self.root.winfo_screenwidth() * 0.85))
        height = min(int(640 * scale), int(self.root.winfo_screenheight() * 0.8))
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(int(700 * scale), width), min(int(480 * scale), height))
        self.root.title("Battery Tracker")
        # Everything is built inside one frame so closing can destroy it all
        # at once while the root itself lives on.
        self._frame = tk.Frame(self.root, bg=self.pal["bg"])
        self._frame.pack(fill="both", expand=True)
        self._build()
        tracker.subscribe(self._on_check)

    # -- lifecycle ---------------------------------------------------------------

    def show(self):
        """Map the window; runs on the UI thread right after construction."""
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._refresh()
        self._poll()

    def request_lift(self):
        self._lift.set()

    def request_close(self):
        self._close_requested.set()

    def _close(self):
        """Hide the window and free every widget here on the UI thread."""
        global _current
        if self._closed:
            return
        self._closed = True
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except tk.TclError:
                pass
        self.tracker.unsubscribe(self._on_check)
        # Delete the named Tk font on this thread before tearing down widgets.
        self._tip_font = None
        try:
            self._frame.destroy()
            self.root.withdraw()
        except tk.TclError:
            pass
        # Drop every reference here so the widget wrappers are reclaimed by
        # refcounting on this thread and are never left for cyclic GC to
        # collect from another thread.
        self.root = None
        self._frame = None
        self.canvas = None
        self.percent_label = None
        self.status_label = None
        self.detail_label = None
        self.selection_label = None
        self.alerts_frame = None
        self.footer_label = None
        self._range_buttons = {}
        with _lock:
            if _current is self:
                _current = None

    def _on_check(self, reading, alert):
        self._dirty.set()

    def _poll(self):
        if self._closed:
            return
        if self._close_requested.is_set():
            self._close()
            return
        if self._lift.is_set():
            self._lift.clear()
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        if self._dirty.is_set() or time.time() - self._last_refresh > REFRESH_SECONDS:
            self._dirty.clear()
            self._refresh()
        self._poll_id = self.root.after(150, self._poll)

    # -- layout ------------------------------------------------------------------

    def _build(self):
        pal, frame = self.pal, self._frame
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        head = tk.Frame(frame, bg=pal["panel"], highlightthickness=0)
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        head.columnconfigure(1, weight=1)
        self.percent_label = tk.Label(head, text="--", font=("Segoe UI", 36, "bold"),
                                      bg=pal["panel"], fg=pal["muted"])
        self.percent_label.grid(row=0, column=0, rowspan=2, padx=(20, 18), pady=14, sticky="w")
        self.status_label = tk.Label(head, text="Waiting for the first sample", font=("Segoe UI", 13),
                                     bg=pal["panel"], fg=pal["fg"], anchor="w")
        self.status_label.grid(row=0, column=1, padx=(0, 20), pady=(12, 0), sticky="ew")
        self.detail_label = tk.Label(head, text="", font=SMALL, bg=pal["panel"],
                                     fg=pal["muted"], anchor="w")
        self.detail_label.grid(row=1, column=1, padx=(0, 20), pady=(2, 12), sticky="ew")

        bar = tk.Frame(frame, bg=pal["bg"])
        bar.grid(row=1, column=0, sticky="ew", padx=16)
        tk.Label(bar, text="Show", bg=pal["bg"], fg=pal["muted"], font=SMALL).pack(side="left", padx=(0, 6))
        self._range_buttons = {}
        for key, label, _ in RANGES:
            button = tk.Button(
                bar, text=label, command=lambda k=key: self.select_range(k),
                relief="flat", bd=0, padx=10, pady=2, font=FONT, cursor="hand2",
            )
            button.pack(side="left", padx=(0, 4))
            self._range_buttons[key] = button
        self._active_range = RANGES[0][0]
        self.span = RANGES[0][2]
        self._style_range_buttons()

        self.canvas = tk.Canvas(frame, bg=pal["panel"], highlightthickness=0, bd=0)
        self.canvas.grid(row=2, column=0, sticky="nsew", padx=16, pady=8)
        self.canvas.bind("<Configure>", lambda _e: self._draw())
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda _e: self._clear_tip())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self._tip_font = tkfont.Font(font=SMALL)

        self.selection_label = tk.Label(frame, text=SELECTION_HINT, font=SMALL,
                                        bg=pal["bg"], fg=pal["muted"], anchor="w")
        self.selection_label.grid(row=3, column=0, sticky="ew", padx=16)

        self.alerts_frame = tk.Frame(frame, bg=pal["bg"])
        self.alerts_frame.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 4))

        minutes = self.tracker.interval // 60
        self.footer_label = tk.Label(
            frame, font=SMALL, bg=pal["bg"], fg=pal["muted"], anchor="w",
            text=f"SQLite database: {self.db.path}   ·   checks every {minutes} min"
                 f"   ·   alerts below {self.tracker.low}% and above {self.tracker.high}%",
        )
        self.footer_label.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 12))

    def select_range(self, key: str) -> None:
        """Switch the chart to one of the RANGES keys."""
        self._active_range = key
        self.span = next(span for k, _, span in RANGES if k == key)
        self._style_range_buttons()
        self._set_selection(None)  # the old range may not exist in the new window
        self._refresh()

    def _style_range_buttons(self):
        pal = self.pal
        for k, button in self._range_buttons.items():
            on = k == self._active_range
            bg, fg = (pal["fg"], pal["bg"]) if on else (pal["panel"], pal["fg"])
            button.config(bg=bg, fg=fg, activebackground=bg, activeforeground=fg)

    # -- data --------------------------------------------------------------------

    def _refresh(self):
        self._last_refresh = time.time()
        now = datetime.now(timezone.utc)
        start = None if self.span is None else now - self.span
        records = self.db.readings_since(start)
        self._points = [(r.taken_at.timestamp(), r.percent, r.ac_online) for r in records]
        self._ts_list = [p[0] for p in self._points]
        self._alerts = self.db.alerts_since(start)
        self._update_header(now)
        self._update_alerts()
        self._update_selection_label()  # new samples may change the selection stats
        self._draw()

    def _update_header(self, now):
        pal = self.pal
        latest = self.db.latest_reading()
        count = self.db.count_readings()
        if latest is None:
            self.percent_label.config(text="--", fg=pal["muted"])
            self.status_label.config(text="Waiting for the first sample")
            self.detail_label.config(text=f"{count:,} samples recorded")
            return

        if latest.percent < self.tracker.low:
            color = pal["low_line"]
        elif latest.percent > self.tracker.high:
            color = pal["high_line"]
        else:
            color = pal["plugged"]
        self.percent_label.config(text=f"{latest.percent}%", fg=color)
        self.status_label.config(text=_status_text(latest))

        detail = f"Last sample {latest.taken_at.astimezone():%H:%M:%S}"
        if self.tracker.next_check_at is not None:
            detail += f"   ·   next check {datetime.fromtimestamp(self.tracker.next_check_at):%H:%M}"
        detail += f"   ·   {count:,} samples recorded"
        self.detail_label.config(text=detail)

    def _update_alerts(self):
        pal = self.pal
        for widget in self.alerts_frame.winfo_children():
            widget.destroy()
        tk.Label(self.alerts_frame, text="Recent alerts", bg=pal["bg"], fg=pal["muted"],
                 font=SMALL).pack(side="left", padx=(0, 12))
        alerts = self.db.recent_alerts(5)
        if not alerts:
            tk.Label(self.alerts_frame, text="none yet", bg=pal["bg"], fg=pal["muted"],
                     font=FONT).pack(side="left")
            return
        for alert in alerts:
            color = pal["low_line"] if alert.kind == "low" else pal["high_line"]
            tk.Label(
                self.alerts_frame, bg=pal["panel"], fg=color, font=FONT, padx=10, pady=3,
                text=f"{alert.sent_at.astimezone():%d %b %H:%M}   {alert.kind} · {alert.percent}%",
            ).pack(side="left", padx=(0, 6))

    # -- chart -------------------------------------------------------------------

    def _draw(self):
        canvas, pal = self.canvas, self.pal
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 120 or height < 80:
            return
        x0, x1, y0, y1 = 52, width - 18, 30, height - 34
        now = datetime.now(timezone.utc).timestamp()

        if self.span is not None:
            t0, t1 = now - self.span.total_seconds(), now
        elif self._points:
            first, last = self._points[0][0], self._points[-1][0]
            margin = max(last - first, 3600) * 0.04
            t0, t1 = first - margin, max(last, min(now, last + 3600)) + margin
        else:
            t0, t1 = now - 3600, now
        self._geom = (t0, t1, x0, x1, y0, y1)

        def xp(t):
            return x0 + (t - t0) / (t1 - t0) * (x1 - x0)

        def yp(pct):
            return y1 - pct / 100 * (y1 - y0)

        low, high = self.tracker.low, self.tracker.high
        canvas.create_rectangle(x0, yp(high), x1, y0, fill=pal["high_band"], outline="")
        canvas.create_rectangle(x0, y1, x1, yp(low), fill=pal["low_band"], outline="")

        for pct in range(0, 101, 25):
            y = yp(pct)
            canvas.create_line(x0, y, x1, y, fill=pal["grid"])
            canvas.create_text(x0 - 8, y, text=f"{pct}%", fill=pal["muted"], font=SMALL, anchor="e")

        for pct, color, anchor, dy in ((high, pal["high_line"], "se", -3),
                                       (low, pal["low_line"], "ne", 3)):
            canvas.create_line(x0, yp(pct), x1, yp(pct), fill=color, dash=(4, 4))
            canvas.create_text(x1 - 4, yp(pct) + dy, text=f"{pct}% limit", fill=color,
                               font=SMALL, anchor=anchor)

        span = t1 - t0
        step = next((s for s in TICK_STEPS if span / s <= 8), TICK_STEPS[-1])
        fmt = _tick_format(step, span)
        tick = _first_tick(t0, step)
        while tick <= t1:
            x = xp(tick)
            label = datetime.fromtimestamp(tick).astimezone().strftime(fmt)
            canvas.create_line(x, y1, x, y1 + 4, fill=pal["axis"])
            canvas.create_text(x, y1 + 7, text=label, fill=pal["muted"], font=SMALL, anchor="n")
            tick += step

        canvas.create_rectangle(x0, y0, x1, y1, outline=pal["grid"])

        points = _downsample(self._points, t0, t1, max(10, int(x1 - x0)))
        if not points:
            canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="No readings in this range",
                               fill=pal["muted"], font=FONT)
        else:
            run = [points[0]]
            for prev, cur in zip(points, points[1:]):
                gap = cur[0] - prev[0] > GAP_SECONDS
                if gap or cur[2] != prev[2]:
                    self._draw_run(run, xp, yp)
                    # A colour change joins on the previous point; a gap does not join.
                    run = [] if gap else [prev]
                run.append(cur)
            self._draw_run(run, xp, yp)

        for alert in self._alerts:
            ts = alert.sent_at.timestamp()
            if t0 <= ts <= t1:
                x, y = xp(ts), yp(alert.percent)
                color = pal["low_line"] if alert.kind == "low" else pal["high_line"]
                canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill=color, outline=pal["panel"], width=2)

        self._draw_selection()

    def _draw_run(self, run, xp, yp):
        canvas = self.canvas
        color = self.pal["plugged"] if run[0][2] else self.pal["on_battery"]
        if len(run) == 1:
            x, y = xp(run[0][0]), yp(run[0][1])
            canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline="")
            return
        coords = [c for ts, pct, _ in run for c in (xp(ts), yp(pct))]
        canvas.create_line(*coords, fill=color, width=2, joinstyle="round", capstyle="round")

    # -- hover tooltip -----------------------------------------------------------

    def _on_motion(self, event):
        if self._selecting or not self._points or self._geom is None:
            return
        self._clear_tip()
        t0, t1, x0, x1, y0, y1 = self._geom
        t_at_cursor = t0 + (event.x - x0) / (x1 - x0) * (t1 - t0)
        i = bisect.bisect_left(self._ts_list, t_at_cursor)
        candidates = [j for j in (i - 1, i) if 0 <= j < len(self._ts_list)]
        if not candidates:
            return
        index = min(candidates, key=lambda j: abs(self._ts_list[j] - t_at_cursor))
        x = x0 + (self._ts_list[index] - t0) / (t1 - t0) * (x1 - x0)
        if abs(x - event.x) <= 12:
            self._show_tip(index, x)

    def _show_tip(self, index, x):
        canvas, pal = self.canvas, self.pal
        plot_top, plot_bottom = self._geom[4], self._geom[5]
        ts, pct, online = self._points[index]
        y = plot_bottom - pct / 100 * (plot_bottom - plot_top)

        lines = (
            f"{pct}%  ·  {'plugged in' if online else 'on battery'}",
            datetime.fromtimestamp(ts).astimezone().strftime("%a %d %b %Y, %H:%M"),
        )
        line_h = self._tip_font.metrics("linespace")
        w = max(self._tip_font.measure(line) for line in lines) + 16
        h = line_h * len(lines) + 10

        canvas.create_line(x, plot_top, x, plot_bottom, fill=pal["axis"], dash=(2, 4), tags="tip")
        canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=pal["fg"], outline=pal["panel"],
                           width=2, tags="tip")

        tx = x + 14 if x + 14 + w < canvas.winfo_width() else x - 14 - w
        ty = min(max(y - h - 14, plot_top), plot_bottom - h)
        canvas.create_rectangle(tx, ty, tx + w, ty + h, fill=pal["tip_bg"], outline="", tags="tip")
        for n, line in enumerate(lines):
            canvas.create_text(tx + 8, ty + 5 + n * line_h, text=line, fill=pal["tip_fg"],
                               font=SMALL, anchor="nw", tags="tip")

    def _clear_tip(self):
        self.canvas.delete("tip")

    # -- range selection ----------------------------------------------------------

    def _on_press(self, event):
        if self._geom is None:
            return
        self._selecting = True
        self._anchor_x = min(max(event.x, self._geom[2]), self._geom[3])
        self._clear_tip()
        self.selection_label.config(text=SELECTION_HINT, fg=self.pal["muted"])

    def _on_drag(self, event):
        if not self._selecting or self._geom is None:
            return
        x = min(max(event.x, self._geom[2]), self._geom[3])
        ta, tb = sorted((self._time_at(self._anchor_x), self._time_at(x)))
        self._draw_selection_band(self._anchor_x, x)
        text = _selection_text(self._points, ta, tb)
        if text is not None:
            self.selection_label.config(text=f"Selected   {text}", fg=self.pal["fg"])
        else:
            self.selection_label.config(text=SELECTION_HINT, fg=self.pal["muted"])

    def _on_release(self, event):
        if not self._selecting:
            return
        self._selecting = False
        if self._geom is None:
            return
        x = min(max(event.x, self._geom[2]), self._geom[3])
        if abs(x - self._anchor_x) < 4:  # a click, not a drag: clear the selection
            self._set_selection(None)
            return
        self._set_selection(tuple(sorted((self._time_at(self._anchor_x), self._time_at(x)))))

    def _time_at(self, x: float) -> float:
        t0, t1, x0, x1 = self._geom[:4]
        return t0 + (x - x0) / (x1 - x0) * (t1 - t0)

    def _x_at(self, t: float) -> float:
        t0, t1, x0, x1 = self._geom[:4]
        return x0 + (t - t0) / (t1 - t0) * (x1 - x0)

    def _set_selection(self, selection: tuple | None) -> None:
        self._selection = selection
        if selection is None:
            self.canvas.delete("sel")
        else:
            self._draw_selection()
        self._update_selection_label()

    def _draw_selection(self):
        """Redraw the stored selection band from its timestamps (e.g. after a refresh)."""
        if self._selection is None or self._geom is None:
            return
        ta, tb = self._selection
        self._draw_selection_band(self._x_at(ta), self._x_at(tb))

    def _draw_selection_band(self, xa: float, xb: float):
        canvas, pal = self.canvas, self.pal
        canvas.delete("sel")
        if self._geom is None:
            return
        _, _, x0, x1, y0, y1 = self._geom
        xa, xb = max(min(xa, xb), x0), min(max(xa, xb), x1)
        if xb - xa < 1:
            return
        canvas.create_rectangle(xa, y0, xb, y1, fill=pal["axis"], outline="",
                                stipple="gray25", tags="sel")
        canvas.create_line(xa, y0, xa, y1, fill=pal["axis"], tags="sel")
        canvas.create_line(xb, y0, xb, y1, fill=pal["axis"], tags="sel")

    def _update_selection_label(self):
        pal = self.pal
        if self._selection is None:
            self.selection_label.config(text=SELECTION_HINT, fg=pal["muted"])
            return
        ta, tb = self._selection
        text = _selection_text(self._points, ta, tb)
        if text is None:
            self.selection_label.config(text="No samples in the selected range", fg=pal["muted"])
            return
        self.selection_label.config(text=f"Selected   {text}   ·   click to clear", fg=pal["fg"])
