# SPDX-License-Identifier: GPL-3.0-or-later
"""One serial writer, latest frame wins. The Windows notification loop never waits for LCD USB."""
from __future__ import annotations
import threading
import time
from dashboard import LCD
from win_helpers import error_id


class LCDWorker:
    def __init__(self, cfg):
        self.cfg = dict(cfg)
        self.lock=threading.Lock()
        self.wake=threading.Event()
        self.stop_event=threading.Event()
        self.pending=None
        self.shutdown_frame=None
        self.reconnect_requested=False
        self.status="Connecting" if cfg["enabled"] else "Disabled"
        self.thread=threading.Thread(target=self._run,daemon=True,name="LCD-writer")

    def start(self):
        self.thread.start()

    def submit(self, frame):
        with self.lock:
            self.pending=frame
        self.wake.set()

    def reconnect(self):
        with self.lock:
            self.reconnect_requested=True
        self.wake.set()

    def get_status(self):
        with self.lock:
            return self.status

    def _status(self,value):
        with self.lock:
            old=self.status
            self.status=value
        if old!=value:
            print("LCD:",value,flush=True)

    def _run(self):
        lcd=None
        retry=0.0
        try:
            while True:
                self.wake.wait(.25)
                self.wake.clear()
                if self.stop_event.is_set():
                    # No hardware reconnect during shutdown. The worker alone owns USB.
                    if lcd is not None and self.shutdown_frame is not None:
                        try:lcd.show(self.shutdown_frame)
                        except Exception as exc:self._status(f"Shutdown display failed ({error_id(exc)})")
                    break
                with self.lock:
                    frame=self.pending
                    self.pending=None
                    reconnect=self.reconnect_requested
                    self.reconnect_requested=False
                if not self.cfg["enabled"]:
                    self._status("Disabled")
                    continue
                if reconnect:
                    if lcd is not None:
                        try: lcd.close()
                        except Exception: pass
                    lcd=None
                    retry=0.0
                if lcd is None and time.monotonic()>=retry:
                    try:
                        self._status("Connecting")
                        lcd=LCD(self.cfg)
                        self._status("Connected")
                    except Exception as exc:
                        self._status(f"Unavailable ({error_id(exc)})")
                        retry=time.monotonic()+15
                if lcd is not None and frame is not None:
                    try:
                        lcd.show(frame)
                    except Exception as exc:
                        self._status(f"Write failed ({error_id(exc)})")
                        try: lcd.close()
                        except Exception: pass
                        lcd=None
                        retry=time.monotonic()+5
        finally:
            if lcd is not None:
                try: lcd.close()
                except Exception: pass

    def close(self, final_frame=None):
        self.shutdown_frame=final_frame
        self.stop_event.set()
        self.wake.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=20 if final_frame is not None else 3)
            if self.thread.is_alive():print('LCD shutdown timed out; final frame may not be displayed.',flush=True)
