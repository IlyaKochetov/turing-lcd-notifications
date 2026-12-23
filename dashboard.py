# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Turing LCD calendar + Windows notification dashboard."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from PIL import ImageChops

from sources import (APPS, AppState, CalendarState, CalendarWorker, Listener, Meeting,
                     NotificationState, identify_current, summarize, unavailable)
from win_helpers import error_id
from render import REGIONS, SIZE, render

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
RESOURCE_ROOT = Path(getattr(sys,"_MEIPASS",ROOT))


def deep_merge(base, override):
    result = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def read_config(path: Path):
    defaults = json.loads((RESOURCE_ROOT/"settings.defaults.json").read_text(encoding="utf-8-sig"))
    existing = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    cfg = deep_merge(defaults, existing)
    # v1 default was 2s; migrate only that old default to the new 1s poll.
    if "schema_version" not in existing and cfg["notifications"]["poll_seconds"] == 2:
        cfg["notifications"]["poll_seconds"] = 1
    cfg["schema_version"] = 3
    validate_config(cfg)
    return cfg


def validate_config(cfg):
    lcd = cfg["lcd"]
    if lcd["revision"] not in ("A","B","C","D"):
        raise ValueError("lcd.revision must be A, B, C or D")
    if lcd["orientation"] not in ("LANDSCAPE","REVERSE_LANDSCAPE"):
        raise ValueError("lcd.orientation must be LANDSCAPE or REVERSE_LANDSCAPE")
    if not 0 <= int(lcd["brightness"]) <= 50:
        raise ValueError("lcd.brightness must be 0..50")
    if float(cfg["notifications"]["poll_seconds"]) < .5:
        raise ValueError("notifications.poll_seconds must be at least 0.5")
    oc = cfg["outlook"]
    if int(oc["refresh_seconds"]) < 10 or int(oc["inbox_refresh_seconds"]) < 1:
        raise ValueError("Calendar refresh must be >=10s and Inbox refresh >=1s")
    if not 1 <= int(oc["lookahead_hours"]) <= 168:
        raise ValueError("outlook.lookahead_hours must be 1..168")
    if not 0 < oc["critical_minutes"] <= oc["red_minutes"] <= oc["warning_minutes"]:
        raise ValueError("Meeting thresholds must be positive, in order (critical, red, warning).")
    host = cfg["notifications"]["express_host"].strip().casefold()
    host = host.removeprefix("https://").removeprefix("http://").split("/")[0].split(":")[0]
    cfg["notifications"]["express_host"] = host
    from PIL import ImageColor
    from render import ICON_STYLES, TILES
    ncfg=cfg["notifications"]
    for field in ("app_names","app_ids"):
        for app in ("Telegram","MAX","eXpress"):
            values=ncfg[field].get(app,[])
            if not isinstance(values,list) or not all(isinstance(v,str) for v in values):
                raise ValueError(f"{field}.{app} must contain text entries")
            ncfg[field][app]=list(dict.fromkeys(v.strip() for v in values if v.strip()))
    # Generic Chrome is shared by unrelated sites; prohibit accidental attribution.
    assigned={}
    for app,values in ncfg["app_ids"].items():
        for value in values:
            key=value.casefold()
            if key in ("chrome","msedge","microsoftedge","vivaldi","chromium"):
                raise ValueError("Do not map a shared generic browser ID. Select a distinct web-app AUMID.")
            if key in assigned and assigned[key]!=app:
                raise ValueError("A notification identity cannot be assigned to two messengers.")
            assigned[key]=app
    for app in TILES:
        tile=cfg["appearance"]["tiles"][app]
        if tile["icon"] not in ICON_STYLES:
            raise ValueError(f"Unknown icon style for {app}")
        ImageColor.getrgb(tile["accent"])
        for key,lo,hi in (("label_size",10,20),("count_size",20,46),("status_size",10,15)):
            if not lo<=int(tile[key])<=hi:
                raise ValueError(f"{app}: {key} must be {lo}..{hi}")
    for key in ("normal_color","warning_color","red_color","critical_background"):
        ImageColor.getrgb(cfg["appearance"]["calendar"][key])


def save_config(cfg, path=ROOT/"settings.json"):
    validate_config(cfg)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    temp.replace(path)


def list_ports():
    from serial.tools.list_ports import comports
    ports = list(comports())
    if not ports:
        print("No serial COM ports found.")
    for p in ports:
        vidpid = f"{p.vid:04X}:{p.pid:04X}" if p.vid is not None and p.pid is not None else "unknown"
        print(f"{p.device}: {p.description} | USB VID:PID {vidpid}")
    return ports


class LCD:
    def __init__(self, cfg):
        import importlib
        import serial
        from serial.tools.list_ports import comports
        sys.path.insert(0,str(RESOURCE_ROOT / "vendor"))
        from library.lcd.lcd_comm import Orientation
        revision=cfg["revision"]
        cls=getattr(importlib.import_module("library.lcd.lcd_comm_rev_" + revision.lower()), "LcdCommRev" + revision)
        port=cfg["com_port"]
        if port == "AUTO" and not cls.auto_detect_com_port():
            print("No matching LCD for revision", revision)
            list_ports()
            raise RuntimeError("Set lcd.com_port / lcd.revision in settings.json; check USB and hardware revision.")
        if port != "AUTO" and not any(p.device.casefold()==port.casefold() for p in comports()):
            list_ports()
            raise RuntimeError("Configured COM port not found.")
        # Upstream's openSerial exits the entire process on failure. Override it
        # without modifying vendored source, so our app can show a clear error.
        class Controller(cls):
            def openSerial(self):
                for _ in range(3):
                    selected = self.auto_detect_com_port() if self.com_port=="AUTO" else self.com_port
                    if selected:
                        try:
                            self.lcd_serial=serial.Serial(selected,115200,timeout=1,rtscts=True,write_timeout=5)
                            return
                        except serial.SerialException:
                            pass
                    time.sleep(1)
                raise RuntimeError("Cannot open LCD serial port. Close vendor software and check settings.json.")
        self.device = Controller(com_port=port, display_width=320, display_height=480)
        try:
            if cfg["reset_on_start"]:
                self.device.Reset()
            self.device.InitializeComm()
            self.device.ScreenOn()
            self.device.SetBrightness(int(cfg["brightness"]))
            self.device.SetOrientation(getattr(Orientation,cfg["orientation"]))
            if (self.device.get_width(),self.device.get_height()) != SIZE:
                raise RuntimeError("Detected LCD dimensions are not 480x320 landscape.")
        except Exception:
            self.device.closeSerial()
            raise
        self.last = None
        print("LCD initialized: revision",revision,"|",self.device.get_width(),"x",self.device.get_height())

    def show(self, frame):
        if self.last is None:
            self.device.DisplayPILImage(frame)
        else:
            for region in REGIONS:
                current=frame.crop(region)
                previous=self.last.crop(region)
                bbox=ImageChops.difference(current,previous).getbbox()
                if bbox:
                    self.device.DisplayPILImage(current.crop(bbox),
                        x=region[0]+bbox[0], y=region[1]+bbox[1])
        self.last=frame.copy()

    def close(self):
        self.device.closeSerial()


class Preview:
    def __init__(self):
        import tkinter as tk
        from PIL import ImageTk
        self.tk = tk
        self.ImageTk = ImageTk
        self.root=tk.Tk()
        self.root.title("Turing LCD preview")
        self.root.resizable(False,False)
        self.label=tk.Label(self.root,borderwidth=0,highlightthickness=0)
        self.label.pack()
        self.closed=False
        self.root.protocol("WM_DELETE_WINDOW",self.close)

    def show(self, frame):
        if self.closed:
            return
        self.image=self.ImageTk.PhotoImage(frame)
        self.label.configure(image=self.image)
        try:
            self.root.update()
        except self.tk.TclError:
            self.closed=True

    def close(self):
        if not self.closed:
            self.closed=True
            try:
                self.root.destroy()
            except self.tk.TclError:
                pass


async def run(cfg, output):
    worker=CalendarWorker(cfg["outlook"])
    worker.start()
    state=unavailable("starting")
    listener=Listener()

    async def notification_loop():
        nonlocal state
        while True:
            try:
                ts=await listener.snapshot()
                new=summarize(ts,cfg["notifications"])
            except Exception as exc:
                new=unavailable("error: "+error_id(exc))
                if isinstance(exc,AttributeError):
                    print("Missing WinRT attribute:",getattr(exc,"name","?"),flush=True)
            if new.status!=state.status:
                print("Notifications:",new.status,flush=True)
            state=new
            await asyncio.sleep(cfg["notifications"]["poll_seconds"] if new.status=="connected" else 10)

    task=asyncio.create_task(notification_loop())
    try:
        while not getattr(output,"closed",False):
            frame=render(datetime.now(),worker.get(),state,cfg)
            output.show(frame)
            await asyncio.sleep(.25)
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        worker.close()
        output.close()


def demo(path):
    now=datetime(2026,12,23,14,48)
    c=CalendarState("connected",(Meeting(now+timedelta(minutes=12),"Project review"),), 12, "connected")
    n=NotificationState("connected",{"Telegram":AppState(3),"MAX":AppState(1),"eXpress":AppState(0)})
    render(now,c,n).save(path)
    print("Sample (fictional data) rendered:",path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT/"settings.json")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--preview",action="store_true",help="live Windows desktop preview without LCD")
    mode.add_argument("--identify",action="store_true",help="show active notifications' app identities")
    mode.add_argument("--ports",action="store_true",help="list COM ports")
    mode.add_argument("--demo",action="store_true",help="render example PNG with fake data")
    parser.add_argument("--watch",type=int,default=0,help="with --identify, watch for this many seconds")
    parser.add_argument("--demo-file",type=Path,default=ROOT/"demo.png")
    args=parser.parse_args()
    if args.demo:
        demo(args.demo_file)
        return 0
    if args.ports:
        list_ports()
        return 0
    if sys.platform!="win32":
        print("Live dashboard needs Windows. Use --demo to render on other operating systems.")
        return 2
    try:
        cfg=read_config(args.config)
        if args.identify:
            return asyncio.run(identify_current(cfg["notifications"],max(0,args.watch)))
        output=Preview() if args.preview else LCD(cfg["lcd"])
        print("Dashboard running. Ctrl+C to stop.")
        asyncio.run(run(cfg,output))
        return 0
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    except Exception as exc:
        # Setup errors are printed locally; no toast or calendar content is logged.
        print("Error:",type(exc).__name__, str(exc))
        return 1


if __name__=="__main__":
    raise SystemExit(main())
