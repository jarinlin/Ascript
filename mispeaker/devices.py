from __future__ import annotations

from typing import Any


def device_name(device: dict[str, Any]) -> str:
    for field in ("name", "alias", "deviceName", "model"):
        value = device.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "(unnamed device)"


def device_id(device: dict[str, Any]) -> str | None:
    for field in ("deviceID", "deviceId", "did"):
        value = device.get(field)
        if value is not None and str(value).strip():
            return str(value)
    return None


def pro_devices(devices: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [
        device for device in (devices or [])
        if "pro" in device_name(device).casefold() and device_id(device)
    ]


def select_pro_device(
    devices: list[dict[str, Any]] | None,
    preferred_name: str | None = None,
) -> dict[str, Any]:
    candidates = pro_devices(devices)
    if preferred_name:
        exact = [
            device for device in candidates
            if device_name(device).casefold() == preferred_name.casefold()
        ]
        if len(exact) == 1:
            return exact[0]
        available = ", ".join(device_name(item) for item in candidates) or "none"
        raise RuntimeError(
            f"Configured Pro device was not found. Available Pro devices: {available}. Rerun setup_auth.py."
        )
    if not candidates:
        available = ", ".join(device_name(item) for item in (devices or [])) or "none"
        raise RuntimeError(f"No device with 'Pro' in its name was found. Available devices: {available}")
    if len(candidates) > 1:
        available = ", ".join(device_name(item) for item in candidates)
        raise RuntimeError(f"More than one Pro device was found: {available}. Rerun setup_auth.py and choose one.")
    return candidates[0]
