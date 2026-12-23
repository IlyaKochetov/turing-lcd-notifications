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
from render import ICON_STYLES, render
from sources import AppState, CalendarState, Meeting, NotificationState
from dashboard import validate_config
from config_model import new_messenger, new_tile, INBOX_SOURCE, MAX_ENABLED_TILES, GENERIC_BROWSER_IDS, messenger_names, COUNTER_MODES, counter_defaults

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
        self.demo_stage=tk.StringVar(value="Red")
        ttk.Label(preview,text="Meeting example",padding=(0,8,0,2)).pack(anchor="w")
        ttk.Combobox(preview,textvariable=self.demo_stage,values=("Normal","Orange","Red","Critical","Tomorrow"),state="readonly",width=24).pack(anchor="w")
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
        if path[0] in ("appearance","outlook"):v.trace_add("write",self._schedule_preview)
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
            (4,"Inbox refresh (sec)","inbox_refresh_seconds")]:
            self.field(t,row,label,("outlook",key),kind=int)

    def _list_selected(self, tree, items):
        selected=tree.selection()
        return next((item for item in items if selected and item['id']==selected[0]),None)

    def _list_refresh(self, tree, items, values, selected=None):
        selected=selected or (tree.selection()[0] if tree.selection() else None)
        tree.delete(*tree.get_children())
        for item in items:tree.insert('', 'end', iid=item['id'], values=values(item))
        if selected and tree.exists(selected):tree.selection_set(selected);tree.see(selected)

    def _refresh_lists(self, selected_m=None, selected_t=None):
        names=messenger_names(self.base)
        if hasattr(self,'messenger_tree'):
            self._list_refresh(self.messenger_tree,self.base['notifications']['messengers'],
                lambda m:(m['name'], {'windows':'Windows','uia_folder':'Folder','uia_messages':'Chat list','uia_tab':'Unread tab'}[m['counter']['mode']],len(m['app_ids'])),selected_m)
        if hasattr(self,'tile_tree'):
            self._list_refresh(self.tile_tree,self.base['appearance']['tiles'],
                lambda t:('Yes' if t['enabled'] else 'No',t['label'],names.get(t['source'],'Outlook Inbox')),selected_t)
        self._schedule_preview()

    def _dialog(self,title):
        w=tk.Toplevel(self.w);w.title(title);w.transient(self.w);w.grab_set()
        frame=ttk.Frame(w,padding=12);frame.pack(fill='both',expand=True);frame.columnconfigure(1,weight=1)
        return w,frame

    def _entry(self,frame,row,label,value,options=None,kind=str,width=34):
        v=tk.BooleanVar(value=value) if kind is bool else tk.StringVar(value=str(value))
        if kind is bool:
            ttk.Checkbutton(frame,text=label,variable=v).grid(row=row,column=0,columnspan=2,sticky='w',pady=3)
        else:
            ttk.Label(frame,text=label).grid(row=row,column=0,sticky='w',padx=(0,12),pady=3)
            widget=ttk.Combobox(frame,textvariable=v,values=options,state='readonly',width=width) if options is not None else ttk.Entry(frame,textvariable=v,width=width)
            widget.grid(row=row,column=1,sticky='ew',pady=3)
        return v

    def _dialog_buttons(self,w,frame,row,save):
        buttons=ttk.Frame(frame);buttons.grid(row=row,column=0,columnspan=2,sticky='ew',pady=(10,0))
        ttk.Button(buttons,text='Cancel',command=w.destroy).pack(side='right')
        ttk.Button(buttons,text='Apply',command=save).pack(side='right',padx=6)

    def _edit_messenger(self, original=None):
        item=copy.deepcopy(original or new_messenger())
        w,f=self._dialog('Edit messenger' if original else 'Add messenger')
        name=self._entry(f,0,'Name',item['name'])
        fields={}
        for row,key,label in [(1,'app_names','Windows app names'),(2,'app_ids','Windows application IDs'),(3,'hosts','Website hostnames'),(4,'id_contains','Native ID contains (optional)')]:
            fields[key]=self._entry(f,row,label,'; '.join(item[key]))
        ttk.Label(f,text='Separate entries with semicolons. A shared browser ID cannot identify a website.',wraplength=430).grid(row=5,column=0,columnspan=2,sticky='w',pady=6)
        counter=item['counter'];mode=self._entry(f,6,'Counter source',COUNTER_MODES[counter['mode']],tuple(COUNTER_MODES.values()))
        uia=ttk.LabelFrame(f,text='Read accessibility counters',padding=7);uia.grid(row=7,column=0,columnspan=2,sticky='ew',pady=5);uia.columnconfigure(1,weight=1)
        uivars={}
        for row,key,label in [(0,'window_title','Window title contains'),(1,'window_class','Window class (optional)'),(2,'window_process','Process name (optional)'),(3,'folder','Exact folder / tab name'),(4,'scope_class','Container class token'),(5,'badge_class','Badge / tab class token'),(6,'mute_class','Muted badge class token')]:
            uivars[key]=self._entry(uia,row,label,counter[key])
        uivars['exclude_muted']=self._entry(uia,7,'Exclude muted badges (chat-list mode only)',counter['exclude_muted'],kind=bool)
        ttk.Label(uia,text='Folder and tab modes read a single badge. Chat-list mode counts only loaded rows. Keep the messenger window open and accessible.',wraplength=420).grid(row=8,column=0,columnspan=2,sticky='w',pady=4)
        def mode_changed(*_):
            if mode.get()==COUNTER_MODES['windows']:uia.grid_remove()
            else:uia.grid()
        mode.trace_add('write',mode_changed);mode_changed()
        def save():
            item['name']=name.get().strip()
            for k,v in fields.items():item[k]=split_values(v.get())
            previous_mode=item['counter']['mode'];new_mode=next(k for k,v in COUNTER_MODES.items() if v==mode.get())
            item['counter']['mode']=new_mode
            for k,v in uivars.items():item['counter'][k]=v.get()
            lst=self.base['notifications']['messengers'];previous=copy.deepcopy(lst)
            if original:lst[lst.index(original)]=item
            else:lst.append(item)
            previous_tiles=copy.deepcopy(self.base['appearance']['tiles'])
            if new_mode!=previous_mode:
                for tile in self.base['appearance']['tiles']:
                    if tile['source']!=item['id']:continue
                    if tile['active_text'] in ('Active alerts','Unread chats','Loaded unread','Unread'):
                        tile['active_text']={'windows':'Active alerts','uia_folder':'Unread chats','uia_messages':'Loaded unread','uia_tab':'Unread'}[new_mode]
                    if tile['empty_text'] in ('No alerts','No unread'):tile['empty_text']='No alerts' if new_mode=='windows' else 'No unread'
            try:self.collect()
            except Exception as exc:
                self.base['notifications']['messengers']=previous
                self.base['appearance']['tiles']=previous_tiles
                messagebox.showerror('Invalid messenger',str(exc),parent=w);return
            w.destroy();self._refresh_lists(selected_m=item['id'])
        self._dialog_buttons(w,f,8,save)

    def _messengers_tab(self):
        t=self.tab('Messengers')
        self.field(t,0,'Poll every (seconds)',('notifications','poll_seconds'),kind=float)
        self.check(t,1,'Show notification titles (may include message text)',('notifications','show_notification_titles'))
        self.check(t,2,'Show unmapped browser indicator',('notifications','show_unmapped_browser'))
        mapping=ttk.LabelFrame(t,text='Configured messengers',padding=6)
        mapping.grid(row=3,column=0,columnspan=2,sticky='nsew',pady=5);mapping.columnconfigure(0,weight=1)
        self.messenger_tree=ttk.Treeview(mapping,columns=('name','mode','ids'),show='headings',height=4,selectmode='browse')
        for key,label,width in [('name','Name',135),('mode','Counter',100),('ids','App IDs',65)]:
            self.messenger_tree.heading(key,text=label);self.messenger_tree.column(key,width=width)
        self.messenger_tree.grid(row=0,column=0,sticky='nsew')
        def selected():return self._list_selected(self.messenger_tree,self.base['notifications']['messengers'])
        def edit():
            if selected():self._edit_messenger(selected())
        def remove():
            item=selected()
            if not item:return
            affected=[x for x in self.base['appearance']['tiles'] if x['source']==item['id']]
            msg=f"Remove {item['name']}?"+(f" This also removes {len(affected)} associated tile(s)." if affected else '')
            if messagebox.askyesno('Remove messenger',msg,parent=self.w):
                self.base['notifications']['messengers'].remove(item)
                self.base['appearance']['tiles']=[x for x in self.base['appearance']['tiles'] if x['source']!=item['id']]
                self._refresh_lists()
        buttons=ttk.Frame(mapping);buttons.grid(row=1,column=0,sticky='w',pady=(5,0))
        for label,action in [('Add',self._edit_messenger),('Edit',edit),('Remove',remove)]:ttk.Button(buttons,text=label,command=action).pack(side='left',padx=(0,4))
        self.messenger_tree.bind('<Double-1>',lambda e:edit())
        live=ttk.LabelFrame(t,text='Observed Windows notifications',padding=6)
        live.grid(row=4,column=0,columnspan=2,sticky='nsew');t.rowconfigure(4,weight=1);live.columnconfigure(0,weight=1);live.rowconfigure(0,weight=1)
        table=ttk.Treeview(live,columns=('count','name','id'),show='headings',height=4,selectmode='browse')
        for field,title,width in [('count','#',35),('name','Name',115),('id','Application ID',200)]:
            table.heading(field,text=title);table.column(field,width=width,stretch=field!='count')
        table.grid(row=0,column=0,sticky='nsew')
        sb=ttk.Scrollbar(live,orient='horizontal',command=table.xview);table.configure(xscrollcommand=sb.set);sb.grid(row=1,column=0,sticky='ew')
        for source,name,aid,count in self.rows:table.insert('','end',values=(count,name,aid))
        def assign():
            target=selected();selection=table.selection()
            if not target or not selection:
                messagebox.showinfo('Select source','Select a configured messenger above and an observed Windows notification below.',parent=self.w);return
            aid=str(table.item(selection[0],'values')[2]).strip()
            if not aid or aid.casefold() in GENERIC_BROWSER_IDS:
                messagebox.showwarning('Shared identity','This is a generic browser or missing ID. Install a distinct web app or use hostname matching.',parent=self.w);return
            for m in self.base['notifications']['messengers']:
                if m is not target and aid.casefold() in [x.casefold() for x in m['app_ids']]:
                    if not messagebox.askyesno('Move mapping',f"Move the identity from {m['name']} to {target['name']}?",parent=self.w):return
                    m['app_ids']=[x for x in m['app_ids'] if x.casefold()!=aid.casefold()]
            if aid.casefold() not in [x.casefold() for x in target['app_ids']]:target['app_ids'].append(aid)
            self._refresh_lists(selected_m=target['id'])
        ttk.Button(live,text='Map selected ID to selected messenger',command=assign).grid(row=2,column=0,sticky='w',pady=(5,0))
        self._refresh_lists()

    def _edit_tile(self,original=None):
        names=messenger_names(self.base);names[INBOX_SOURCE]='Outlook Inbox'
        sources={f'{name} ({"Inbox" if key==INBOX_SOURCE else "notifications"})':key for key,name in names.items()}
        if not original:
            used={t['source'] for t in self.base['appearance']['tiles']}
            default=next((k for k in names if k not in used),INBOX_SOURCE)
            item=new_tile(default,names[default] if default!=INBOX_SOURCE else 'Inbox')
            if sum(t['enabled'] for t in self.base['appearance']['tiles'])>=MAX_ENABLED_TILES:item['enabled']=False
        else:item=copy.deepcopy(original)
        w,f=self._dialog('Edit tile' if original else 'Add tile')
        source=self._entry(f,0,'Source',next(k for k,v in sources.items() if v==item['source']),tuple(sources),width=30)
        values={}
        values['enabled']=self._entry(f,1,'Enable tile',item['enabled'],kind=bool)
        values['label']=self._entry(f,2,'Label',item['label'])
        values['icon']=self._entry(f,3,'Icon',item['icon'],ICON_STYLES)
        values['icon_file']=self._entry(f,4,'Custom image',item['icon_file'],width=25)
        def browse():
            filename=filedialog.askopenfilename(parent=w,title='Choose local icon',filetypes=[('Images','*.png *.ico *.jpg *.jpeg *.webp *.bmp'),('All files','*.*')])
            if filename:values['icon_file'].set(filename);values['icon'].set('Custom')
        ttk.Button(f,text='Browse…',command=browse).grid(row=5,column=1,sticky='e')
        values['accent']=self._entry(f,6,'Accent color',item['accent'])
        def color():
            try:c=colorchooser.askcolor(values['accent'].get(),parent=w)[1]
            except tk.TclError:c=colorchooser.askcolor(parent=w)[1]
            if c:values['accent'].set(c.upper())
        ttk.Button(f,text='Choose color',command=color).grid(row=7,column=1,sticky='e')
        for row,key,label in [(8,'show_icon','Show icon'),(9,'show_label','Show label'),(10,'show_status','Show status text')]:values[key]=self._entry(f,row,label,item[key],kind=bool)
        for row,key,label in [(11,'active_text','Active text'),(12,'empty_text','Empty text'),(13,'label_size','Label font size'),(14,'count_size','Count font size'),(15,'status_size','Status font size')]:values[key]=self._entry(f,row,label,item[key])
        def save():
            try:
                item['source']=sources[source.get()]
                for key,var in values.items():item[key]=int(var.get()) if key.endswith('_size') else var.get()
                if item['icon']=='Custom':
                    with Image.open(item['icon_file']) as image:image.verify()
                lst=self.base['appearance']['tiles'];previous=copy.deepcopy(lst)
                if original:lst[lst.index(original)]=item
                else:lst.append(item)
                try:self.collect()
                except Exception:
                    self.base['appearance']['tiles']=previous;raise
            except Exception as exc:
                messagebox.showerror('Invalid tile',str(exc),parent=w);return
            w.destroy();self._refresh_lists(selected_t=item['id'])
        self._dialog_buttons(w,f,16,save)

    def _tiles_tab(self):
        t=self.tab('Tiles')
        ttk.Label(t,text='Add, edit, remove or reorder tiles. Up to four enabled tiles fit the LCD.',wraplength=360).pack(anchor='w',pady=(0,7))
        self.tile_tree=ttk.Treeview(t,columns=('enabled','label','source'),show='headings',height=9,selectmode='browse')
        for key,label,width in [('enabled','On',40),('label','Label',125),('source','Source',140)]:
            self.tile_tree.heading(key,text=label);self.tile_tree.column(key,width=width,stretch=key!='enabled')
        self.tile_tree.pack(fill='both',expand=True)
        def selected():return self._list_selected(self.tile_tree,self.base['appearance']['tiles'])
        def edit():
            if selected():self._edit_tile(selected())
        def remove():
            item=selected()
            if item and messagebox.askyesno('Remove tile',f"Remove {item['label']}?",parent=self.w):
                self.base['appearance']['tiles'].remove(item);self._refresh_lists()
        def move(delta):
            item=selected();lst=self.base['appearance']['tiles']
            if item:
                i=lst.index(item);j=i+delta
                if 0<=j<len(lst):lst[i],lst[j]=lst[j],lst[i];self._refresh_lists(selected_t=item['id'])
        buttons=ttk.Frame(t);buttons.pack(fill='x',pady=6)
        for label,action in [('Add',self._edit_tile),('Edit',edit),('Remove',remove),('Up',lambda:move(-1)),('Down',lambda:move(1))]:ttk.Button(buttons,text=label,command=action,width=7).pack(side='left',padx=(0,3))
        self.tile_tree.bind('<Double-1>',lambda e:edit());self._refresh_lists()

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
        self.color(t,7,"Tomorrow and later",p+("future_day_color",))
        for row,label,key in [(8,"Orange threshold (min)","warning_minutes"),(9,"Red threshold (min)","red_minutes"),(10,"Critical threshold (min)","critical_minutes")]:
            self.field(t,row,label,("outlook",key),kind=int)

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
                     "Red":(config["red_minutes"]+config["critical_minutes"])/2,"Critical":config["critical_minutes"]*.7,"Tomorrow":24*60}[selection]
            c=CalendarState("connected",(Meeting(now+timedelta(minutes=minutes),"Project review"),),12,"connected")
            ns=NotificationState("connected",{m["id"]:AppState((3,1,0,2)[i%4]) for i,m in enumerate(cfg["notifications"]["messengers"])})
            frame=render(now,c,ns,cfg)
            self.photo=ImageTk.PhotoImage(frame)
            self.photo_label.configure(image=self.photo)
        except (ValueError,TypeError,KeyError,tk.TclError):
            # Leave last valid sample visible while the user is typing.
            pass

    def save(self):
        try:
            cfg=self.collect()
            for tile in cfg["appearance"]["tiles"]:
                app=tile["label"]
                if tile["icon"]=="Custom":
                    if not tile["icon_file"] or not Path(tile["icon_file"]).is_file():
                        raise ValueError(f"{app}: choose an existing custom icon image.")
                    with Image.open(tile["icon_file"]) as image:
                        image.verify()
            self.on_save(cfg)
        except Exception as exc:
            messagebox.showerror("Invalid setting",str(exc),parent=self.w);return
        self.w.destroy()
