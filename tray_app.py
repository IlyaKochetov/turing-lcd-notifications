# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Windows tray dashboard. Normal launches use pythonw, with no console."""
from __future__ import annotations

import asyncio
import copy
import ctypes
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageDraw, ImageTk
import pystray

from dashboard import ROOT, RESOURCE_ROOT, read_config, save_config
from settings_app import SettingsWindow
from lcd_worker import LCDWorker
from render import render, render_stopped
from sources import CalendarWorker, Listener, identity_rows, summarize, unavailable
from win_helpers import error_id
from uia_reader import UIAWorker, merge_accessibility

CONFIG=ROOT/"settings.json"
LOG=ROOT/"dashboard.log"
ICONFILE=RESOURCE_ROOT/"dashboard.ico"


def make_icon(active=False):
    im=Image.new("RGBA",(64,64),(0,0,0,0))
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((2,2,61,61),radius=13,fill="#162333")
    d.rounded_rectangle((10,13,53,45),radius=5,outline="#8DBDFF",width=4)
    d.line((27,46,27,51,36,51,36,46),fill="#8DBDFF",width=3)
    d.line((20,53,43,53),fill="#8DBDFF",width=3)
    d.line((19,25,28,25,32,31,37,22,44,22),fill="#54D9AC",width=3)
    d.ellipse((45,6,60,21),fill="#FFAA51" if active else "#54D9AC",outline="#162333",width=2)
    return im


def shortcut(path: Path, hidden=False):
    import win32com.client
    path.parent.mkdir(parents=True,exist_ok=True)
    shell=win32com.client.Dispatch("WScript.Shell")
    link=shell.CreateShortcut(str(path))
    target=Path(sys.executable)
    if target.name.lower()=="python.exe" and target.with_name("pythonw.exe").exists():
        target=target.with_name("pythonw.exe")
    link.TargetPath=str(target)
    link.Arguments=("--hidden" if hidden else "") if getattr(sys,"frozen",False) else '"'+str(ROOT/"tray_app.py")+'"'+(" --hidden" if hidden else "")
    link.WorkingDirectory=str(ROOT)
    link.IconLocation=str(ICONFILE)
    link.Description="Turing LCD notifications and calendar"
    link.Save()


def start_menu_path():
    return Path(os.environ["APPDATA"])/"Microsoft/Windows/Start Menu/Programs/Turing Dashboard.lnk"


def startup_path():
    return Path(os.environ["APPDATA"])/"Microsoft/Windows/Start Menu/Programs/Startup/Turing Dashboard.lnk"


class TrayApplication:
    def __init__(self,cfg,hidden=False):
        self.cfg=cfg
        self.actions=queue.Queue()
        self.stopping=False
        self.restart=False
        self.state=unavailable("starting")
        self.rows=[]
        self.last_frame=None
        self.root=tk.Tk()
        self.root.title("Turing Dashboard")
        self.root.resizable(False,False)
        if ICONFILE.exists():
            try: self.root.iconbitmap(str(ICONFILE))
            except tk.TclError: pass
        self.root.protocol("WM_DELETE_WINDOW",self.root.withdraw)
        frame=ttk.Frame(self.root,padding=10)
        frame.pack(fill="both",expand=True)
        self.image_label=tk.Label(frame,borderwidth=0,highlightthickness=0,background="#101720",width=480,height=320)
        self.image_label.pack()
        self.status=ttk.Label(frame,text="Connecting to Outlook and Windows notifications…",wraplength=480)
        self.status.pack(fill="x",pady=(8,5))
        toolbar=ttk.Frame(frame)
        toolbar.pack(fill="x")
        ttk.Button(toolbar,text="Settings",command=lambda:self.actions.put("settings")).pack(side="left")
        ttk.Button(toolbar,text="Sources",command=lambda:self.actions.put("sources")).pack(side="left",padx=5)
        ttk.Button(toolbar,text="Reconnect LCD",command=lambda:self.actions.put("reconnect")).pack(side="left")
        ttk.Button(toolbar,text="Hide to tray",command=self.root.withdraw).pack(side="right")
        if hidden:
            self.root.withdraw()

        self.worker=CalendarWorker(cfg["outlook"])
        self.lcd=LCDWorker(cfg["lcd"])
        self.listener=Listener()
        self.uia=UIAWorker(cfg["notifications"])
        self.icon_active=False
        self.tooltip=""
        self.identity_window=None
        self.identity_text=None
        self.tray=pystray.Icon("turing_dashboard",make_icon(), "Turing Dashboard", menu=self._menu())
        self.tray_thread=threading.Thread(target=self.tray.run,daemon=True,name="Windows-tray")
        self.tray_thread.start()

    def _menu(self):
        def action(name):
            return lambda icon,item:self.actions.put(name)
        return pystray.Menu(
            pystray.MenuItem("Show dashboard",action("show"),default=True),
            pystray.MenuItem("Settings…",action("settings")),
            pystray.MenuItem("Notification sources…",action("sources")),
            pystray.MenuItem("Reconnect LCD",action("reconnect")),
            pystray.MenuItem("Start with Windows",action("autostart"),checked=lambda item:startup_path().exists()),
            pystray.MenuItem("Open log",action("log")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Restart",action("restart")),
            pystray.MenuItem("Exit",action("exit"))
        )

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _identity_body(self):
        self.show()
        if self.identity_window is not None and self.identity_window.winfo_exists():
            self.identity_window.lift()
            self._refresh_identity()
            return
        w=tk.Toplevel(self.root)
        self.identity_window=w
        w.title("Windows notification sources")
        w.geometry("740x350")
        ttk.Label(w,text="Active notification sources — metadata only",padding=10).pack(anchor="w")
        self.identity_text=tk.Text(w,wrap="word",height=12)
        self.identity_text.pack(fill="both",expand=True,padx=10,pady=(0,8))
        buttons=ttk.Frame(w,padding=(10,0,10,10));buttons.pack(fill="x")
        ttk.Button(buttons,text="Refresh",command=self._refresh_identity).pack(side="left")
        def copy_text():
            w.clipboard_clear()
            w.clipboard_append(self.identity_text.get("1.0","end-1c"))
        ttk.Button(buttons,text="Copy report",command=copy_text).pack(side="left",padx=6)
        self._refresh_identity()

    def _refresh_identity(self):
        if self.identity_text is None or not self.identity_text.winfo_exists():
            return
        lines=[f"Windows notifications: {self.state.status}"]
        states=self.uia.states()
        for source in self.cfg['notifications']['messengers']:
            if source['counter']['mode']!='windows':
                state=states.get(source['id'])
                status=state.status if state else 'waiting for app'
                value=f" | {state.counter_text or state.count}" if state and state.status=='connected' else ''
                lines.append(f"Accessibility: {source['name']} | {status}{value}")
        lines.append('Windows toast history (independent of accessibility counts):')
        for source,name,aid,count in self.rows:
            lines.append(f"{count:3} | {source} | {name or '(unknown)'} | {aid or '(unknown)'}")
        self.identity_text.config(state="normal")
        self.identity_text.delete("1.0","end")
        self.identity_text.insert("1.0","\n".join(lines))
        self.identity_text.config(state="disabled")

    def settings(self):
        self.show()
        if getattr(self,"settings_window",None) and self.settings_window.exists():
            self.settings_window.lift()
            return
        def apply(cfg):
            old=self.cfg
            save_config(cfg)
            self.cfg=cfg
            self.uia.configure(cfg["notifications"])
            # The renderer and notification loop read the new configuration on
            # each iteration. Only connection/Outlook worker settings need restart.
            worker_keys=('enabled','lookahead_hours','refresh_seconds','inbox_refresh_seconds','show_subject')
            if old["lcd"]!=cfg["lcd"] or any(old["outlook"][k]!=cfg["outlook"][k] for k in worker_keys):
                if messagebox.askyesno("Settings saved","Restart to apply LCD / Outlook settings now?",parent=self.root):
                    self.actions.put("restart")
        self.settings_window=SettingsWindow(self.root,read_config(CONFIG),self.rows,apply,ICONFILE)

    async def notifications(self):
        while not self.stopping:
            try:
                toasts=await self.listener.snapshot()
                new=summarize(toasts,self.cfg["notifications"])
                self.rows=identity_rows(toasts,self.cfg["notifications"])
            except Exception as exc:
                new=unavailable("error: "+error_id(exc))
                if isinstance(exc,AttributeError):
                    print("Missing WinRT attribute:",getattr(exc,"name","?"),flush=True)
                self.rows=[]
            if self.state.status!=new.status:
                print("Notifications:",new.status,flush=True)
            self.state=new
            await asyncio.sleep(self.cfg["notifications"]["poll_seconds"] if new.status=="connected" else 10)

    def actions_pending(self):
        while True:
            try: action=self.actions.get_nowait()
            except queue.Empty: return
            try:
                if action=="show": self.show()
                elif action=="settings": self.settings()
                elif action=="sources": self._identity_body()
                elif action=="reconnect": self.lcd.reconnect()
                elif action=="log": os.startfile(str(LOG))
                elif action=="autostart":
                    p=startup_path()
                    if p.exists(): p.unlink()
                    else: shortcut(p,hidden=True)
                    self.tray.update_menu()
                elif action in ("restart","exit"):
                    self.restart=action=="restart"
                    self.stopping=True
                    return
            except Exception as exc:
                messagebox.showerror("Turing Dashboard",str(exc),parent=self.root)

    async def run(self):
        self.worker.start()
        self.lcd.start()
        self.uia.start()
        task=asyncio.create_task(self.notifications())
        try:
            while not self.stopping:
                self.actions_pending()
                if self.stopping: break
                cal=self.worker.get(); now=datetime.now()
                live=merge_accessibility(self.state,self.cfg["notifications"],self.uia.states())
                frame=render(now,cal,live,self.cfg)
                self.lcd.submit(frame)
                # The desktop preview only paints while visible; hidden tray operation
                # does not need to transfer a new desktop PhotoImage.
                if self.root.state()!="withdrawn":
                    self.photo=ImageTk.PhotoImage(frame)
                    self.image_label.configure(image=self.photo,width=480,height=320)
                    unread="–" if cal.inbox_unread is None else str(cal.inbox_unread)
                    self.status.configure(text=f"LCD: {self.lcd.get_status()}  |  Outlook: {cal.status}  |  Inbox: {unread}  |  Notifications: {self.state.status}")
                total=sum(x.count for x in live.apps.values() if x.status=="connected")
                active=bool(total or cal.inbox_unread)
                tooltip=f"Turing Dashboard | {total} items | Inbox {cal.inbox_unread if cal.inbox_unread is not None else '–'}"
                if active!=self.icon_active:
                    self.tray.icon=make_icon(active);self.icon_active=active
                if tooltip!=self.tooltip:
                    self.tray.title=tooltip;self.tooltip=tooltip
                try: self.root.update()
                except tk.TclError: self.stopping=True
                await asyncio.sleep(.2)
        finally:
            self.stopping=True
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            self.worker.close()
            self.uia.close()
            self.lcd.close(render_stopped(datetime.now()))
            try:self.tray.stop()
            except Exception:pass
            try:self.root.destroy()
            except tk.TclError:pass


def package_self_test(report):
    """Test portable executable imports without accessing real Outlook or LCD hardware."""
    import importlib
    import json
    import traceback
    sys.path.insert(0,str(RESOURCE_ROOT/'vendor'))
    modules=['library.lcd.lcd_comm','library.lcd.lcd_comm_rev_a','library.lcd.lcd_comm_rev_b',
             'library.lcd.lcd_comm_rev_c','library.lcd.lcd_comm_rev_d','library.lcd.serialize',
             'serial.tools.list_ports','numpy','pythoncom','pywintypes','win32timezone',
             'win32com.client','win32com.client.dynamic','win32com.propsys.propsys','win32process','comtypes','winrt.runtime',
             'winrt.windows.ui.notifications.management','winrt.windows.ui.notifications',
             'winrt.windows.applicationmodel','winrt.windows.foundation.collections']
    results={}
    for module in modules:
        try:importlib.import_module(module);results[module]='PASS'
        except Exception:results[module]=traceback.format_exc()
    try:
        import pythoncom
        import win32com.client
        import pywintypes
        pythoncom.CoInitialize()
        try:
            dictionary=win32com.client.Dispatch('Scripting.Dictionary')
            dictionary.Add('date',pywintypes.Time(datetime.now()))
            dictionary.Item('date')
            results['COM date roundtrip']='PASS'
        finally:pythoncom.CoUninitialize()
    except Exception:results['COM date roundtrip']=traceback.format_exc()
    try:
        cfg=read_config(ROOT/'__self_test_nonexistent__.json')
        results['default config']='PASS'
    except Exception:results['default config']=traceback.format_exc()
    try:
        from uia_reader import WindowsUIA
        reader=WindowsUIA()
        desktop=reader.automation.GetRootElement()
        assert desktop
        reader.condition(reader.lib.UIA_NamePropertyId,'Turing self-test')
        results['Windows UI Automation']='PASS'
        desktop=None;reader=None
    except Exception:results['Windows UI Automation']=traceback.format_exc()
    root=None
    try:
        root=tk.Tk();root.withdraw()
        settings=SettingsWindow(root,cfg,[],lambda _:None,ICONFILE)
        settings.w.withdraw();root.update_idletasks()
        from uia_reader import window_process_name
        assert window_process_name(root.winfo_id())
        assert len(settings.messenger_tree.get_children())==len(cfg['notifications']['messengers'])
        assert len(settings.tile_tree.get_children())==len(cfg['appearance']['tiles'])
        settings.collect();settings.w.destroy()
        results['Settings UI']='PASS'
    except Exception:results['Settings UI']=traceback.format_exc()
    finally:
        if root is not None:root.destroy()
    Path(report).write_text(json.dumps(results,indent=2),encoding='utf-8')
    return 0 if all(value=='PASS' for value in results.values()) else 1


def main():
    if '--self-test' in sys.argv:
        index=sys.argv.index('--self-test');return package_self_test(sys.argv[index+1])
    if sys.platform!="win32":
        raise RuntimeError("The tray application requires Windows.")
    os.chdir(ROOT)
    # When running with pythonw stdout/stderr are absent. Keep local metadata log.
    if LOG.exists() and LOG.stat().st_size>500_000:
        LOG.unlink()
    logfile=open(LOG,"a",encoding="utf-8",buffering=1)
    sys.stdout=logfile
    sys.stderr=logfile
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p]
    kernel.CreateMutexW.restype=ctypes.c_void_p
    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
    mutex=kernel.CreateMutexW(None,False,"Local\\TuringDashboardTray")
    if not mutex: raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error()==183:
        kernel.CloseHandle(mutex)
        ctypes.windll.user32.MessageBoxW(None,"Turing Dashboard is already running. Use its notification-area icon.","Turing Dashboard",0)
        return 0
    restart=False
    try:
        cfg=read_config(CONFIG)
        if not CONFIG.exists():
            save_config(cfg)
        # A normal Start menu entry; startup is opt-in in the tray.
        try:
            shortcut(start_menu_path())
        except Exception as exc:
            print("Start menu shortcut:",error_id(exc),flush=True)
        print(f"\nTuring Dashboard started {datetime.now():%Y-%m-%d %H:%M:%S}",flush=True)
        app=TrayApplication(cfg,hidden="--hidden" in sys.argv)
        asyncio.run(app.run())
        restart=app.restart
    except Exception as exc:
        print("Fatal:",repr(exc),flush=True)
        ctypes.windll.user32.MessageBoxW(None,f"{type(exc).__name__}: {exc}\nSee dashboard.log.","Turing Dashboard",0x10)
        return 1
    finally:
        kernel.CloseHandle(mutex)
        logfile.close()
    if restart:
        subprocess.Popen([sys.executable] if getattr(sys,"frozen",False) else [sys.executable,str(ROOT/"tray_app.py")],cwd=ROOT,creationflags=subprocess.CREATE_NO_WINDOW)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
