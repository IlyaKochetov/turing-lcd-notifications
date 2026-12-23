# SPDX-License-Identifier: GPL-3.0-or-later
"""Native tabbed editor. Configuration storage is private; all options are exposed here."""
from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import ttk, colorchooser, filedialog, messagebox
from PIL import Image, ImageTk
from render import ICON_STYLES, TILES, render
from sources import APPS, AppState, CalendarState, Meeting, NotificationState
from dashboard import validate_config

def split_values(text):
    return list(dict.fromkeys(v.strip() for v in re.split(r"[;\n]+",text) if v.strip()))


class SettingsWindow:
    def __init__(self,parent,cfg,rows,on_save,iconfile=None):
        self.base=copy.deepcopy(cfg)
        self.on_save=on_save
        self.bindings={}
        self.rows=rows
        self.w=tk.Toplevel(parent)
        self.w.title("Turing Dashboard · Settings")
        self.w.minsize(910,560)
        if iconfile:
            try:self.w.iconbitmap(str(iconfile))
            except tk.TclError:pass
        main=ttk.Frame(self.w,padding=12);main.pack(fill="both",expand=True)
        main.columnconfigure(0,weight=1);main.columnconfigure(1,weight=0)
        main.rowconfigure(0,weight=1)
        self.tabs=ttk.Notebook(main);self.tabs.grid(row=0,column=0,sticky="nsew",padx=(0,12))
        preview=ttk.Frame(main);preview.grid(row=0,column=1,sticky="n")
        ttk.Label(preview,text="Live layout preview",font=("Segoe UI",13,"bold")).pack(anchor="w",pady=(4,6))
        self.photo_label=ttk.Label(preview);self.photo_label.pack()
        self.demo_stage=tk.StringVar(value="Red · 12 min")
        ttk.Label(preview,text="Meeting example",padding=(0,8,0,2)).pack(anchor="w")
        ttk.Combobox(preview,textvariable=self.demo_stage,values=("Normal · 45 min","Orange · 25 min","Red · 12 min","Critical · 42 sec"),state="readonly",width=24).pack(anchor="w")
        ttk.Label(preview,text="Sample counts only; settings do not expose private message content.",wraplength=390).pack(anchor="w",pady=(10,0))
        bottom=ttk.Frame(main);bottom.grid(row=1,column=0,columnspan=2,sticky="ew",pady=(10,0))
        ttk.Label(bottom,text="Settings are stored locally.").pack(side="left")
        ttk.Button(bottom,text="Cancel",command=self.w.destroy).pack(side="right")
        ttk.Button(bottom,text="Save settings",command=self.save).pack(side="right",padx=8)
        self._display_tab()
        self._outlook_tab()
        self._messengers_tab()
        self._tiles_tab()
        self._calendar_tab()
        self.demo_stage.trace_add("write",self._schedule_preview)
        self.preview_pending=False
        self._refresh_preview()
        self.w.protocol("WM_DELETE_WINDOW",self.w.destroy)

    def exists(self):return self.w.winfo_exists()
    def lift(self):self.w.lift();self.w.focus_force()

    def tab(self,title):
        tab=ttk.Frame(self.tabs,padding=10)
        self.tabs.add(tab,text=title)
        tab.columnconfigure(1,weight=1)
        return tab

    def value(self,path,kind=None):
        cur=self.base
        for p in path:cur=cur[p]
        if kind=="list": val="; ".join(cur);kind="list"
        elif kind is None:kind=type(cur);val=cur
        else:val=cur
        v=tk.BooleanVar(value=val) if kind is bool else tk.StringVar(value=str(val))
        self.bindings[tuple(path)]=(v,kind)
        if path[0]=="appearance":v.trace_add("write",self._schedule_preview)
        return v

    def field(self,container,row,label,path,options=None,kind=None,width=18):
        ttk.Label(container,text=label).grid(row=row,column=0,sticky="w",pady=3,padx=(0,10))
        v=self.value(path,kind)
        widget=ttk.Combobox(container,textvariable=v,values=options,state="readonly",width=width) if options else ttk.Entry(container,textvariable=v,width=width)
        widget.grid(row=row,column=1,sticky="ew",pady=3)
        return v

    def check(self,container,row,label,path):
        v=self.value(path,bool)
        ttk.Checkbutton(container,text=label,variable=v).grid(row=row,column=0,columnspan=2,sticky="w",pady=3)
        return v

    def color(self,container,row,label,path):
        ttk.Label(container,text=label).grid(row=row,column=0,sticky="w",pady=3,padx=(0,10))
        v=self.value(path,str)
        inner=ttk.Frame(container);inner.grid(row=row,column=1,sticky="ew",pady=3)
        ttk.Entry(inner,textvariable=v,width=11).pack(side="left",fill="x",expand=True)
        def pick():
            try:c=colorchooser.askcolor(v.get(),parent=self.w)[1]
            except tk.TclError:c=colorchooser.askcolor(parent=self.w)[1]
            if c:v.set(c.upper())
        ttk.Button(inner,text="Choose",command=pick).pack(side="left",padx=(4,0))

    def _display_tab(self):
        t=self.tab("LCD")
        self.check(t,0,"Enable physical LCD",("lcd","enabled"))
        self.field(t,1,"Hardware revision",("lcd","revision"),("A","B","C","D"))
        self.field(t,2,"COM port",("lcd","com_port"))
        self.field(t,3,"Orientation",("lcd","orientation"),("LANDSCAPE","REVERSE_LANDSCAPE"))
        self.field(t,4,"Brightness (0–50%)",("lcd","brightness"),kind=int)
        self.check(t,5,"Reset display on startup",("lcd","reset_on_start"))
        ttk.Label(t,text="Use AUTO for the USB display or enter its COM port, e.g. COM5.",wraplength=330).grid(row=6,column=0,columnspan=2,sticky="w",pady=(10,0))

    def _outlook_tab(self):
        t=self.tab("Outlook")
        self.check(t,0,"Enable Outlook calendar and Inbox",("outlook","enabled"))
        self.check(t,1,"Show meeting subject",("outlook","show_subject"))
        for row,label,key in [(2,"Calendar lookahead (hours)","lookahead_hours"),(3,"Calendar refresh (sec)","refresh_seconds"),
            (4,"Inbox refresh (sec)","inbox_refresh_seconds"),(5,"Orange warning (min)","warning_minutes"),
            (6,"Red warning (min)","red_minutes"),(7,"Critical warning (min)","critical_minutes")]:
            self.field(t,row,label,("outlook",key),kind=int)

    def _messengers_tab(self):
        t=self.tab("Messengers")
        self.field(t,0,"Poll every (seconds)",("notifications","poll_seconds"),kind=float)
        self.field(t,1,"eXpress website hostname",("notifications","express_host"))
        self.check(t,2,"Show notification titles (may include message text)",("notifications","show_notification_titles"))
        self.check(t,3,"Show unmapped browser indicator",("notifications","show_unmapped_browser"))

        mapping=ttk.LabelFrame(t,text="Source mapping · separate entries with semicolons",padding=7)
        mapping.grid(row=4,column=0,columnspan=2,sticky="ew",pady=(6,5))
        mapping.columnconfigure(1,weight=1)
        for i,app in enumerate(APPS):
            self.field(mapping,i*2,f"{app} app names",("notifications","app_names",app),kind="list",width=22)
            self.field(mapping,i*2+1,f"{app} app IDs",("notifications","app_ids",app),kind="list",width=22)

        live=ttk.LabelFrame(t,text="Observed Windows notifications",padding=6)
        live.grid(row=5,column=0,columnspan=2,sticky="nsew");t.rowconfigure(5,weight=1)
        live.columnconfigure(0,weight=1)
        cols=("count","name","id")
        table=ttk.Treeview(live,columns=cols,show="headings",height=4,selectmode="browse")
        for field,title,width in (("count","#",35),("name","Name",115),("id","Application ID",190)):
            table.heading(field,text=title);table.column(field,width=width,stretch=field!="count")
        table.grid(row=0,column=0,columnspan=2,sticky="nsew")
        sb=ttk.Scrollbar(live,orient="horizontal",command=table.xview);table.configure(xscrollcommand=sb.set);sb.grid(row=1,column=0,columnspan=2,sticky="ew")
        for source,name,aid,count in self.rows:
            table.insert("", "end",values=(count,name,aid))
        target=tk.StringVar(value="MAX")
        ttk.Combobox(live,textvariable=target,values=APPS,state="readonly",width=12).grid(row=2,column=0,sticky="w",pady=(5,0))
        def assign():
            selection=table.selection()
            if not selection:
                messagebox.showinfo("Select source","Select a notification source first.",parent=self.w);return
            aid=str(table.item(selection[0],"values")[2]).strip()
            if not aid or aid.casefold() in ("chrome","msedge","microsoftedge","vivaldi","chromium"):
                messagebox.showwarning("Shared identity","This is a generic browser or missing ID. Install a distinct web app or use app-name/hostname matching.",parent=self.w);return
            chosen=target.get()
            for app in APPS:
                v=self.bindings[("notifications","app_ids",app)][0]
                ids=split_values(v.get())
                if aid.casefold() in [k.casefold() for k in ids] and app!=chosen:
                    if not messagebox.askyesno("Move mapping",f"Move the identity from {app} to {chosen}?",parent=self.w):return
                    v.set("; ".join(k for k in ids if k.casefold()!=aid.casefold()))
            v=self.bindings[("notifications","app_ids",chosen)][0]
            vals=split_values(v.get())
            if aid.casefold() not in [k.casefold() for k in vals]:vals.append(aid)
            v.set("; ".join(vals))
        ttk.Button(live,text="Map selected ID",command=assign).grid(row=2,column=1,sticky="e",pady=(5,0))

    def _tiles_tab(self):
        t=self.tab("Tiles")
        ttk.Label(t,text="Configure each tile. Disable a tile to distribute space among the remaining tiles.",wraplength=360).pack(anchor="w",pady=(0,7))
        n=ttk.Notebook(t);n.pack(fill="both",expand=True)
        for app in TILES:
            tile=ttk.Frame(n,padding=8);n.add(tile,text=app)
            tile.columnconfigure(1,weight=1)
            p=("appearance","tiles",app)
            self.check(tile,0,"Enable this tile",p+("enabled",))
            self.field(tile,1,"Label",p+("label",))
            style=self.field(tile,2,"Icon",p+("icon",),ICON_STYLES)
            ttk.Label(tile,text="Custom image").grid(row=3,column=0,sticky="w")
            file_var=self.value(p+("icon_file",),str)
            inner=ttk.Frame(tile);inner.grid(row=3,column=1,sticky="ew",pady=3)
            ttk.Entry(inner,textvariable=file_var,width=10).pack(side="left",fill="x",expand=True)
            def browse(v=file_var,sv=style):
                filename=filedialog.askopenfilename(parent=self.w,title="Choose local icon",filetypes=[("Images","*.png *.ico *.jpg *.jpeg *.webp *.bmp"),("All files","*.*")])
                if filename:v.set(filename);sv.set("Custom")
            ttk.Button(inner,text="Browse…",command=browse).pack(side="left",padx=(4,0))
            self.color(tile,4,"Accent color",p+("accent",))
            self.check(tile,5,"Show icon",p+("show_icon",))
            self.check(tile,6,"Show label",p+("show_label",))
            self.check(tile,7,"Show status text",p+("show_status",))
            self.field(tile,8,"Active status text",p+("active_text",))
            self.field(tile,9,"Empty status text",p+("empty_text",))
            self.field(tile,10,"Label font size",p+("label_size",),kind=int)
            self.field(tile,11,"Count font size",p+("count_size",),kind=int)
            self.field(tile,12,"Status font size",p+("status_size",),kind=int)

    def _calendar_tab(self):
        t=self.tab("Meeting style")
        p=("appearance","calendar")
        self.field(t,0,"Normal heading",p+("header",))
        self.field(t,1,"Critical heading",p+("critical_header",))
        self.field(t,2,"No meetings text",p+("empty_text",))
        self.color(t,3,"Normal countdown",p+("normal_color",))
        self.color(t,4,"Orange warning",p+("warning_color",))
        self.color(t,5,"Red warning",p+("red_color",))
        self.color(t,6,"Critical panel",p+("critical_background",))

    def collect(self):
        cfg=copy.deepcopy(self.base)
        for path,(v,kind) in self.bindings.items():
            dest=cfg
            for key in path[:-1]:dest=dest[key]
            value=v.get()
            dest[path[-1]]=split_values(value) if kind=="list" else kind(value)
        validate_config(cfg)
        return cfg

    def _schedule_preview(self,*_):
        if not hasattr(self,"preview_pending") or self.preview_pending:return
        self.preview_pending=True
        self.w.after(100,self._refresh_preview)

    def _refresh_preview(self):
        self.preview_pending=False
        try:
            cfg=self.collect()
            now=datetime(2026,1,1,14,48)
            # Relative to currently configured thresholds rather than fixed colors.
            config=cfg["outlook"];selection=self.demo_stage.get().split(" · ")[0]
            minutes={"Normal":config["warning_minutes"]+15,"Orange":(config["warning_minutes"]+config["red_minutes"])/2,
                     "Red":(config["red_minutes"]+config["critical_minutes"])/2,"Critical":config["critical_minutes"]*.7}[selection]
            c=CalendarState("connected",(Meeting(now+timedelta(minutes=minutes),"Project review"),),12,"connected")
            ns=NotificationState("connected",{"Telegram":AppState(3),"MAX":AppState(1),"eXpress":AppState(0)})
            frame=render(now,c,ns,cfg)
            self.photo=ImageTk.PhotoImage(frame)
            self.photo_label.configure(image=self.photo)
        except (ValueError,TypeError,KeyError,tk.TclError):
            # Leave last valid sample visible while the user is typing.
            pass

    def save(self):
        try:
            cfg=self.collect()
            for app,tile in cfg["appearance"]["tiles"].items():
                if tile["icon"]=="Custom":
                    if not tile["icon_file"] or not Path(tile["icon_file"]).is_file():
                        raise ValueError(f"{app}: choose an existing custom icon image.")
                    with Image.open(tile["icon_file"]) as image:
                        image.verify()
            self.on_save(cfg)
        except Exception as exc:
            messagebox.showerror("Invalid setting",str(exc),parent=self.w);return
        self.w.destroy()
