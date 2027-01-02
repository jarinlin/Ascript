"""Named mutex helpers so StreamWatch processes stay single-instance."""
import atexit
import ctypes
import os

ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
_HANDLES = []
_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


def acquire(name):
    if os.name != "nt":
        return True
    handle = _KERNEL32.CreateMutexW(None, True, name)
    err = ctypes.get_last_error()
    if not handle:
        return False
    if err == ERROR_ALREADY_EXISTS:
        _KERNEL32.CloseHandle(handle)
        return False
    _HANDLES.append(handle)

    def _release():
        try:
            _KERNEL32.ReleaseMutex(handle)
            _KERNEL32.CloseHandle(handle)
        except Exception:
            pass

    atexit.register(_release)
    return True


def is_held(name):
    if os.name != "nt":
        return False
    handle = _KERNEL32.OpenMutexW(SYNCHRONIZE, False, name)
    if handle:
        _KERNEL32.CloseHandle(handle)
        return True
    return False
