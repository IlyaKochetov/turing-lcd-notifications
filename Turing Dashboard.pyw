# SPDX-License-Identifier: GPL-3.0-or-later
"""Transparent, interactive source launcher. Never install packages silently."""
from __future__ import annotations
import ctypes
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from queue import Queue

ROOT=Path(__file__).resolve().parent
VENV=ROOT/".venv"
PY=VENV/"Scripts"/"python.exe"
PYW=VENV/"Scripts"/"pythonw.exe"
NO_WINDOW=getattr(subprocess,"CREATE_NO_WINDOW",0)
REQUIREMENTS=[line.strip() for line in (ROOT/"requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]

PROBE=r"""
import json,sys
from importlib.metadata import version,PackageNotFoundError
try:
    from packaging.requirements import Requirement
except ImportError:
    from pip._vendor.packaging.requirements import Requirement
result=[]
for raw in sys.argv[1:]:
    req=Requirement(raw)
    if req.marker and not req.marker.evaluate():continue
    try:v=version(req.name)
    except PackageNotFoundError:v=None
    ok=v is not None and (not req.specifier or req.specifier.contains(v,prereleases=True))
    result.append(dict(requirement=raw,name=req.name,current=v,ok=ok))
print(json.dumps(result))
"""


def probe():
    if not PY.exists() or not PYW.exists():
        return [dict(requirement=r,current=None,ok=False) for r in REQUIREMENTS]
    run=subprocess.run([str(PY),"-c",PROBE,*REQUIREMENTS],cwd=ROOT,capture_output=True,text=True,timeout=20,creationflags=NO_WINDOW)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or "Unable to inspect installed dependencies.")
    return json.loads(run.stdout)


def launch():
    subprocess.Popen([str(PYW),str(ROOT/"tray_app.py")],cwd=ROOT,creationflags=NO_WINDOW)


def main():
    if sys.version_info<(3,11):
        ctypes.windll.user32.MessageBoxW(None,"Install Python 3.11 or newer first.","Turing Dashboard",0x10);return
    try:
        initial=probe()
        if initial and all(row["ok"] for row in initial):
            launch();return
        problem=""
    except Exception as exc:
        initial=[dict(requirement=r,current=None,ok=False) for r in REQUIREMENTS]
        problem=str(exc)
    import tkinter as tk
    from tkinter import ttk,messagebox
    win=tk.Tk();win.title("Turing Dashboard · Dependency setup");win.geometry("690x500");win.minsize(580,420)
    try:win.iconbitmap(str(ROOT/"dashboard.ico"))
    except tk.TclError:pass
    top=ttk.Frame(win,padding=14);top.pack(fill="both",expand=True)
    ttk.Label(top,text="Install missing dependencies",font=("Segoe UI",15,"bold")).pack(anchor="w")
    ttk.Label(top,text="Packages are installed in this app's private .venv from PyPI. Nothing is downloaded until you click Install.",wraplength=630).pack(anchor="w",pady=(5,8))
    tbl=ttk.Treeview(top,columns=("requirement","installed","action"),show="headings",height=7)
    for c,label,width in [("requirement","Requirement",275),("installed","Installed",130),("action","Action",130)]:
        tbl.heading(c,text=label);tbl.column(c,width=width)
    tbl.pack(fill="x")
    def fill(rows):
        tbl.delete(*tbl.get_children())
        for row in rows:
            tbl.insert("","end",values=(row["requirement"],row.get("current") or "Not installed","Keep" if row["ok"] else "Install / upgrade"))
    fill(initial)
    status=ttk.Label(top,text=problem or ("Environment will be created." if not PY.exists() else "Ready to install the listed missing requirements."),wraplength=630)
    status.pack(anchor="w",pady=(8,5))
    log=tk.Text(top,height=9,wrap="word",font=("Consolas",10),state="disabled")
    log.pack(fill="both",expand=True)
    toolbar=ttk.Frame(top);toolbar.pack(fill="x",pady=(9,0))
    events=Queue()
    working=False
    def append(line):
        log.configure(state="normal");log.insert("end",line+"\n");log.see("end");log.configure(state="disabled")
    def work(rows):
        try:
            with open(ROOT/"setup.log","w",encoding="utf-8") as logfile:
                def run(cmd):
                    msg="> "+subprocess.list2cmdline(cmd)
                    events.put(("line",msg));logfile.write(msg+"\n");logfile.flush()
                    proc=subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace",creationflags=NO_WINDOW)
                    for line in proc.stdout:
                        line=line.rstrip()
                        events.put(("line",line));logfile.write(line+"\n");logfile.flush()
                    if proc.wait()!=0:
                        raise RuntimeError("Command failed; see installation output.")
                if not PY.exists() or not PYW.exists():
                    interpreter=Path(sys.executable).with_name("python.exe")
                    if not interpreter.exists():interpreter=Path(sys.executable)
                    run([str(interpreter),"-m","venv",str(VENV)])
                rows=probe()
                events.put(("rows",rows))
                missing=[row["requirement"] for row in rows if not row["ok"]]
                if missing:
                    run([str(PY),"-m","pip","install","--disable-pip-version-check","--progress-bar","off",*missing])
                final=probe();events.put(("rows",final))
                if not all(row["ok"] for row in final):raise RuntimeError("Some requirements are still missing.")
                events.put(("done",None))
        except Exception as exc:
            events.put(("error",str(exc)))
    def install():
        nonlocal working
        if working:return
        working=True;install_btn.config(state="disabled");close_btn.config(state="disabled")
        status.config(text="Installing packages; pip output below.");threading.Thread(target=work,args=(initial,),daemon=True).start()
    def close():
        if working:
            messagebox.showinfo("Installation running","Wait for the current pip command to finish; it will display its output here.",parent=win)
        else:win.destroy()
    def tick():
        nonlocal working
        while not events.empty():
            kind,value=events.get()
            if kind=="line":append(value)
            elif kind=="rows":fill(value)
            elif kind=="error":
                working=False;status.configure(text="Installation failed: "+value);install_btn.configure(state="normal",text="Retry");close_btn.configure(state="normal")
            elif kind=="done":
                working=False;status.configure(text="All requirements satisfied. Starting dashboard…");win.after(300,lambda:(win.destroy(),launch()));return
        if win.winfo_exists():win.after(120,tick)
    ttk.Button(toolbar,text="Open setup log",command=lambda:os.startfile(str(ROOT/"setup.log")) if (ROOT/"setup.log").exists() else None).pack(side="left")
    close_btn=ttk.Button(toolbar,text="Cancel",command=close);close_btn.pack(side="right")
    install_btn=ttk.Button(toolbar,text="Install and launch",command=install);install_btn.pack(side="right",padx=(0,8))
    win.protocol("WM_DELETE_WINDOW",close)
    win.after(120,tick);win.mainloop()

if __name__=="__main__":main()
