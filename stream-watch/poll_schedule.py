"""24h polling schedule for StreamWatch. Edit the constants below to retune."""
from datetime import datetime

# Peak window wraps midnight: 19:00 inclusive through 01:00 exclusive.
PEAK_START_HOUR = 19
PEAK_START_MINUTE = 0
PEAK_END_HOUR = 1
PEAK_END_MINUTE = 0
PEAK_INTERVAL_SEC = 300
OFFPEAK_INTERVAL_SEC = 900


def _minutes(hour, minute):
    return hour * 60 + minute


def is_peak(now=None):
    now = now or datetime.now()
    minutes = now.hour * 60 + now.minute
    start = _minutes(PEAK_START_HOUR, PEAK_START_MINUTE)
    end = _minutes(PEAK_END_HOUR, PEAK_END_MINUTE)
    if start == end:
        return True
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def current_poll_interval(now=None):
    return PEAK_INTERVAL_SEC if is_peak(now) else OFFPEAK_INTERVAL_SEC


def current_poll_profile(now=None):
    return "peak" if is_peak(now) else "offpeak"


def peak_window_label():
    return f"{PEAK_START_HOUR:02d}:{PEAK_START_MINUTE:02d}-{PEAK_END_HOUR:02d}:{PEAK_END_MINUTE:02d}"


def schedule_status(now=None):
    now = now or datetime.now()
    profile = current_poll_profile(now)
    interval = current_poll_interval(now)
    return {
        "run_mode": "24h",
        "window": "24h",
        "in_window": True,
        "poll_profile": profile,
        "poll_interval_sec": interval,
        "peak_window": peak_window_label(),
        "peak_interval_sec": PEAK_INTERVAL_SEC,
        "offpeak_interval_sec": OFFPEAK_INTERVAL_SEC,
    }
