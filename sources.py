# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only Outlook and Windows notification collection."""
from __future__ import annotations

import asyncio
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from win_helpers import clean_metadata, error_id, outlook_date, await_winrt

APPS = ("Telegram", "MAX", "eXpress")


@dataclass(frozen=True)
class Meeting:
    start: datetime
    subject: str


@dataclass(frozen=True)
class CalendarState:
    status: str
    meetings: tuple[Meeting, ...] = ()
    inbox_unread: int | None = None
    inbox_status: str = "starting"


@dataclass(frozen=True)
class Toast:
    app: str
    app_id: str
    created: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class AppState:
    count: int
    title: str = ""


@dataclass(frozen=True)
class NotificationState:
    status: str
    apps: dict[str, AppState]
    unknown_browser: int = 0


def outlook_namespace():
    import win32com.client
    try:
        app = win32com.client.GetActiveObject("Outlook.Application")
    except Exception:
        app = win32com.client.Dispatch("Outlook.Application")
    return app.GetNamespace("MAPI")


def read_inbox(namespace) -> int:
    # olFolderInbox = 6. This is the actual default Inbox unread-item count,
    # independent of toast history and excluding subfolders.
    return int(namespace.GetDefaultFolder(6).UnReadItemCount)


def read_calendar(config: dict, namespace=None) -> tuple[Meeting, ...]:
    if namespace is None:
        namespace = outlook_namespace()
    calendar = namespace.GetDefaultFolder(9)
    now = datetime.now()
    end = now + timedelta(hours=config["lookahead_hours"])
    collection = calendar.Items
    collection.Sort("[Start]")
    collection.IncludeRecurrences = True
    filtered = collection.Restrict(
        f"[Start] >= '{outlook_date(now)}' AND [Start] < '{outlook_date(end + timedelta(minutes=1))}'"
    )
    current = filtered.GetFirst()
    meetings = []
    for _ in range(1000):
        if current is None:
            break
        if int(current.Class) == 26 and not current.AllDayEvent and int(current.MeetingStatus) & 4 == 0:
            start = current.Start.replace(tzinfo=None)
            if now <= start < end:
                subject = str(current.Subject or "") if config["show_subject"] else ""
                meetings.append(Meeting(start, subject))
        current = filtered.GetNext()
    return tuple(sorted(meetings, key=lambda x: x.start))


class CalendarWorker:
    """One Outlook STA, independent polling schedules for inbox and calendar."""
    def __init__(self, config: dict):
        self.config = config
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.state = CalendarState("starting" if config["enabled"] else "disabled",
                                   inbox_status="starting" if config["enabled"] else "disabled")
        self.thread = None

    def start(self):
        if self.config["enabled"]:
            self.thread = threading.Thread(target=self._run, daemon=True, name="Outlook-calendar")
            self.thread.start()

    def get(self):
        with self.lock:
            return self.state

    def _set(self, state: CalendarState):
        with self.lock:
            previous = self.state
            self.state = state
        if previous.status != state.status:
            print("Outlook calendar:", state.status, flush=True)
        if previous.inbox_status != state.inbox_status:
            print("Outlook inbox:", state.inbox_status, flush=True)

    def _run(self):
        import pythoncom
        pythoncom.CoInitialize()
        namespace = None
        calendar_due = inbox_due = 0.0
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now >= calendar_due or now >= inbox_due:
                    old = self.get()
                    try:
                        if namespace is None:
                            namespace = outlook_namespace()
                    except Exception as exc:
                        reason = "error: " + error_id(exc)
                        self._set(CalendarState(reason, inbox_status=reason))
                        calendar_due = inbox_due = now + 5
                        self.stop_event.wait(.2)
                        continue

                    calendar_status, meetings = old.status, old.meetings
                    inbox_status, unread = old.inbox_status, old.inbox_unread
                    failed = False
                    if now >= inbox_due:
                        try:
                            unread = read_inbox(namespace)
                            inbox_status = "connected"
                        except Exception as exc:
                            unread = None
                            inbox_status = "error: " + error_id(exc)
                            failed = True
                        inbox_due = now + self.config["inbox_refresh_seconds"]
                    if now >= calendar_due:
                        try:
                            meetings = read_calendar(self.config, namespace)
                            calendar_status = "connected"
                        except Exception as exc:
                            meetings = ()
                            calendar_status = "error: " + error_id(exc)
                            failed = True
                        calendar_due = now + self.config["refresh_seconds"]
                    self._set(CalendarState(calendar_status, meetings, unread, inbox_status))
                    if failed:
                        # Discard stale COM references and retry after a short delay.
                        namespace = None
                        calendar_due = min(calendar_due, now+5)
                        inbox_due = min(inbox_due, now+5)
                pythoncom.PumpWaitingMessages()
                self.stop_event.wait(.25)
        finally:
            namespace = None
            pythoncom.CoUninitialize()

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)


def browser_identity(t: Toast) -> bool:
    s = (t.app + " " + t.app_id).casefold()
    return any(x in s for x in ("chrome", "chromium", "msedge", "edge", "vivaldi"))


def origin_host(value: str, host: str) -> bool:
    if not host:
        return False
    # Match the entire metadata field (not a domain mentioned inside a message).
    return bool(re.fullmatch(r"(?:https?://)?" + re.escape(host) + r"(?::\d+)?/?",
                             value.strip(), re.IGNORECASE))


def identify(t: Toast, cfg: dict) -> str | None:
    name = t.app.strip().casefold()
    aid = t.app_id.strip().casefold()
    explicit = {app for app in APPS if aid and aid in
                {x.strip().casefold() for x in cfg.get("app_ids", {}).get(app, []) if x.strip()}}
    if len(explicit) == 1:
        return next(iter(explicit))
    if len(explicit) > 1:
        return None  # never assign shared identity arbitrarily

    hosts = {"Telegram": "web.telegram.org", "MAX": "web.max.ru",
             "eXpress": cfg.get("express_host", "")}
    hints = set()
    for app in APPS:
        if name in {x.casefold() for x in cfg.get("app_names", {}).get(app, [])}:
            hints.add(app)
        if any(origin_host(value, hosts[app]) for value in (t.app, t.app_id, *t.lines)):
            hints.add(app)
    # Native application IDs can expose product names even when display name is generic.
    # Do not use a loose 'max' substring in random Chrome-generated IDs.
    if "telegram" in aid:
        hints.add("Telegram")
    if "express" in aid:
        hints.add("eXpress")
    if not browser_identity(t) and re.search(r"(?<![\w])max(?![\w])", aid):
        hints.add("MAX")
    return next(iter(hints)) if len(hints) == 1 else None


def toast_from_winrt(item: Any) -> Toast:
    app = aid = ""
    lines = ()
    try:
        app = clean_metadata(item.app_info.display_info.display_name)
    except Exception:
        pass
    try:
        aid = clean_metadata(item.app_info.app_user_model_id)
    except Exception:
        pass
    try:
        binding = item.notification.visual.get_binding("ToastGeneric")
        if binding:
            lines = tuple(str(t.text or "") for t in binding.get_text_elements())
    except Exception:
        pass
    try:
        created = str(item.creation_time)
    except Exception:
        created = ""
    return Toast(app, aid, created, lines)


def summarize(toasts: list[Toast], cfg: dict) -> NotificationState:
    grouped: dict[str, list[Toast]] = {app: [] for app in APPS}
    unknown_browser = 0
    for t in toasts:
        app = identify(t, cfg)
        if app:
            grouped[app].append(t)
        elif browser_identity(t):
            unknown_browser += 1
    state = {}
    for app, ts in grouped.items():
        title = ""
        if ts and cfg.get("show_notification_titles", False):
            newest = max(ts, key=lambda t: t.created)
            title = clean_metadata(newest.lines[0]) if newest.lines else ""
        state[app] = AppState(len(ts), title)
    return NotificationState("connected", state, unknown_browser)


def unavailable(status: str) -> NotificationState:
    return NotificationState(status, {a: AppState(0) for a in APPS})


class Listener:
    def __init__(self):
        self.listener = None
        self.kind = None
        self.permission_requested = False
        self.apartment_initialized = False

    async def connect(self):
        import pythoncom
        from winrt.runtime import ApartmentType, init_apartment
        from winrt.windows.ui.notifications.management import UserNotificationListener
        from winrt.windows.ui.notifications import NotificationKinds
        if not self.apartment_initialized:
            init_apartment(ApartmentType.SINGLE_THREADED)
            self.apartment_initialized = True
        if self.listener is None:
            try:
                self.listener = UserNotificationListener.current
            except AttributeError:
                self.listener = UserNotificationListener.get_current()
            self.kind = NotificationKinds.TOAST
        status = self.listener.get_access_status()
        if status.name != "ALLOWED" and not self.permission_requested:
            self.permission_requested = True
            print("If Windows asks for notification access, choose Allow.", flush=True)
            status = await await_winrt(self.listener.request_access_async(), seconds=60)
        if status.name != "ALLOWED":
            raise PermissionError("Windows notification access not allowed")

    async def snapshot(self):
        await self.connect()
        items = await await_winrt(self.listener.get_notifications_async(self.kind))
        return [toast_from_winrt(item) for item in items]


def identity_rows(ts: list[Toast], cfg: dict) -> list[tuple[str,str,str,int]]:
    counts = {}
    for t in ts:
        row = (identify(t, cfg) or ("unmapped browser" if browser_identity(t) else "other"),
               t.app, t.app_id)
        counts[row] = counts.get(row, 0) + 1
    return [(*row, amount) for row, amount in sorted(counts.items())]


async def identify_current(cfg: dict, seconds: int = 0):
    """Report only app metadata and recognized origin; no toast title/body."""
    listener = Listener()
    last = None
    deadline = time.monotonic() + seconds
    while True:
        try:
            ts = await listener.snapshot()
        except Exception as exc:
            print("Notification listener:", error_id(exc))
            if isinstance(exc, AttributeError):
                print("Missing attribute:", getattr(exc, "name", "?"))
            return 1
        rows = identity_rows(ts, cfg)
        if rows != last:
            print(f"\n{datetime.now():%H:%M:%S} | {len(ts)} active toasts")
            for source, name, aid, amount in rows:
                print(f"{amount:3} | {source:16} | {name or '(unknown)'} | {aid or '(unknown)'}")
            last = rows
        if time.monotonic() >= deadline:
            return 0
        await asyncio.sleep(2)
