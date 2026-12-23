# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations
import re, ctypes, asyncio, time
from datetime import datetime
from typing import Any

def clean_metadata(value: Any) -> str:
    """Metadata only; prevent unexpected control characters in reports."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))[:220]


def error_id(exc: Exception) -> str:
    # Exceptions can contain private text; report type and numeric codes only.
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        return f"ModuleNotFoundError ({clean_metadata(exc.name)})"
    code = getattr(exc, "hresult", None)
    if code is None:
        code = getattr(exc, "winerror", None)
    if isinstance(code, int):
        return f"{type(exc).__name__} (0x{code & 0xFFFFFFFF:08X})"
    return type(exc).__name__


def outlook_date(dt: datetime) -> str:
    """Convert to Windows regional short date + time without seconds for Jet."""
    from ctypes import wintypes

    class SYSTEMTIME(ctypes.Structure):
        _fields_ = [(name, wintypes.WORD) for name in (
            "wYear", "wMonth", "wDayOfWeek", "wDay", "wHour",
            "wMinute", "wSecond", "wMilliseconds"
        )]

    st = SYSTEMTIME(dt.year, dt.month, (dt.weekday() + 1) % 7,
                    dt.day, dt.hour, dt.minute, 0, 0)
    date = ctypes.create_unicode_buffer(256)
    clock = ctypes.create_unicode_buffer(256)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    date_fn = kernel.GetDateFormatEx
    date_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(SYSTEMTIME),
                        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_int, wintypes.LPCWSTR]
    date_fn.restype = ctypes.c_int
    time_fn = kernel.GetTimeFormatEx
    time_fn.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(SYSTEMTIME),
                        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_int]
    time_fn.restype = ctypes.c_int
    # DATE_SHORTDATE = 1, TIME_NOSECONDS = 2.
    if not date_fn(None, 1, ctypes.byref(st), None, date, len(date), None):
        raise ctypes.WinError(ctypes.get_last_error())
    if not time_fn(None, 2, ctypes.byref(st), None, clock, len(clock)):
        raise ctypes.WinError(ctypes.get_last_error())
    return f"{date.value} {clock.value}".replace("'", "''")


async def await_winrt(operation: Any, seconds: float = 25.0):
    # Pump the STA while WinRT works; request permission on the main thread.
    import pythoncom
    task = asyncio.ensure_future(operation)
    deadline = time.monotonic() + seconds
    try:
        while not task.done():
            pythoncom.PumpWaitingMessages()
            if time.monotonic() >= deadline:
                raise TimeoutError("WinRT operation timed out")
            await asyncio.sleep(0.05)
        return task.result()
    finally:
        if not task.done():
            task.cancel()


