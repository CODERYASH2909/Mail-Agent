"""Scan-window computation (port of state.gs).

The watermark is the *start* of the last successful run, so e-mail that arrived while a run was in
progress is picked up by the next one, and a failed run loses nothing.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from app.domain import ScanWindow
from app.utils import fmt_dt


def compute_scan_window(last_run_epoch: Optional[int], run_epoch: int, hours_back: int, max_lookback_hours: int,
                        tz: ZoneInfo) -> ScanWindow:
    floor = run_epoch - max_lookback_hours * 3600
    last = last_run_epoch
    if last is not None and (last <= 0 or last > run_epoch + 3600):
        last = None  # a stamp in the future means a clock mishap: ignore it
    since = last if last is not None else run_epoch - hours_back * 3600
    capped = since < floor
    if capped:
        since = floor
    hours = max(1, round((run_epoch - since) / 3600))
    from_last = last is not None and not capped
    label = (f"since the last briefing ({fmt_dt(datetime.fromtimestamp(since, tz))})" if from_last
             else f"the last {hours} hours")
    return ScanWindow(since_epoch=since, hours=hours, label=label, from_last_run=from_last, capped=capped)


def fixed_window(run_epoch: int, hours: int) -> ScanWindow:
    return ScanWindow(since_epoch=run_epoch - hours * 3600, hours=hours, label=f"the last {hours} hours")
