# SPDX-License-Identifier: GPL-3.0-or-later
"""Read Windows UI Automation unread badges without browser extensions.
Only matching folder/list containers and badge accessibility names are read.
All potentially blocking cross-process COM work occurs on a dedicated thread.
"""
from __future__ import annotations
import copy
import re
import threading
import time
from dataclasses import dataclass
from sources import AppState, NotificationState
from win_helpers import error_id

@dataclass(frozen=True)
class Count:
    value: int
    capped: bool = False

    @property
    def display(self):
        return f'{self.value}+' if self.capped else ''


class CounterUnavailable(RuntimeError):
    pass


def class_has(value, token):
    return bool(token) and token in (value or '').split()


def badge_count(name):
    """Only a single unambiguous numeric token in a known badge is accepted."""
    matches=re.findall(r'(?<!\d)(\d{1,6})(\+?)(?!\d)',name or '')
    if len(matches)!=1:raise CounterUnavailable('badge not readable')
    count,plus=matches[0]
    return Count(int(count),bool(plus))


def sum_badges(badges, rule):
    total=0;capped=False
    for cls,name in badges:
        if not class_has(cls,rule['badge_class']):continue
        if rule['exclude_muted'] and class_has(cls,rule['mute_class']):continue
        count=badge_count(name)
        total+=count.value;capped=capped or count.capped
    return Count(total,capped)


UNREAD_WORD=re.compile(r'unread|\u043d\u0435\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u043d\u043d',re.IGNORECASE)


def folder_count(badges,button_names,rule):
    """A specific known folder, never sums overlapping folders or chat badges.
    Count absence means zero only once the folder and its button are found.
    """
    badges=[name for cls,name in badges if class_has(cls,rule['badge_class'])]
    if len(badges)>1:raise CounterUnavailable('multiple folder badges')
    if badges:return badge_count(badges[0])
    # The folder must have a recognizable button, otherwise the UI is incomplete.
    if not button_names:raise CounterUnavailable('folder button not available')
    folder=rule['folder']
    related=[n for n in button_names if folder.casefold() in n.casefold()]
    if not related:raise CounterUnavailable('folder button not available')
    for name in related:
        rest=re.sub(re.escape(folder),'',name,flags=re.IGNORECASE)
        if UNREAD_WORD.search(rest) and re.search(r'\d',rest) and badge_count(rest).value>0:
            # A positive accessible label but missing badge is not a confirmed zero.
            raise CounterUnavailable('folder badge missing')
    return Count(0)


def tab_count(name,label):
    """Strictly match the selected tab's label and a single optional badge.
    No numeric text from sibling tabs, chat rows or context menu is considered.
    A recognized label without a badge represents zero, not a missing tab.
    """
    name=(name or '').strip();label=label.strip()
    if name.casefold()==label.casefold():return Count(0)
    pattern=re.escape(label)+r"\s*(?:\((\d{1,6})(\+?)\)|(\d{1,6})(\+?))"
    match=re.fullmatch(pattern,name,flags=re.IGNORECASE)
    if match:
        count=match.group(1) or match.group(3)
        plus=match.group(2) or match.group(4)
        return Count(int(count),bool(plus))
    return None


def select_tab_count(names,label):
    counts=[count for name in names if (count:=tab_count(name,label)) is not None]
    if len(counts)!=1:raise CounterUnavailable('tab not found or unreadable' if not counts else 'multiple matching tabs')
    return counts[0]


def window_process_name(hwnd):
    """Read the executable basename (no process memory or command-line access)."""
    import ctypes
    from ctypes import wintypes
    import win32process
    from pathlib import PureWindowsPath
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)];kernel.QueryFullProcessImageNameW.restype=wintypes.BOOL
    kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
    _,pid=win32process.GetWindowThreadProcessId(hwnd)
    handle=kernel.OpenProcess(0x1000,False,pid) # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:return ''
    try:
        buf=ctypes.create_unicode_buffer(32768);length=wintypes.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(length)):return ''
        return PureWindowsPath(buf.value).stem.casefold()
    finally:kernel.CloseHandle(handle)


def configured_sources(config):
    return [m for m in config.get('messengers',[]) if m.get('counter',{}).get('mode','windows')!='windows']


def merge_accessibility(state,config,values):
    apps=dict(state.apps)
    for source in configured_sources(config):
        key=source['id']
        apps[key]=values.get(key,AppState(0,status='waiting for app'))
    return NotificationState(state.status,apps,state.unknown_browser)


class WindowsUIA:
    def __init__(self):
        import comtypes.client
        # Generated at build time for the portable executable. Source launches can generate it on demand.
        try:from comtypes.gen import UIAutomationClient as lib
        except ImportError:lib=comtypes.client.GetModule('UIAutomationCore.dll')
        self.lib=lib
        self.automation=comtypes.client.CreateObject(lib.CUIAutomation._reg_clsid_,interface=lib.IUIAutomation)
        self.walker=self.automation.RawViewWalker
        self.true=self.automation.CreateTrueCondition()

    def condition(self,prop,value):
        return self.automation.CreatePropertyCondition(prop,value)

    def elements(self,root,kind=None):
        cond=self.true if kind is None else self.condition(self.lib.UIA_ControlTypePropertyId,kind)
        found=root.FindAll(self.lib.TreeScope_Descendants,cond)
        return (found.GetElement(i) for i in range(found.Length))

    @staticmethod
    def app_id(hwnd):
        try:
            from win32com.propsys import propsys, pscon
            store=propsys.SHGetPropertyStoreForWindow(hwnd,propsys.IID_IPropertyStore)
            value=store.GetValue(pscon.PKEY_AppUserModel_ID)
            return str(value.GetValue() or '')
        except Exception:return ''

    def windows(self,source):
        import win32gui
        rule=source['counter']
        wanted={x.casefold() for x in source['app_ids']}
        known=[];titles=[]
        def visit(hwnd,_):
            try:
                if not win32gui.IsWindowVisible(hwnd):return True
                if rule['window_class'] and win32gui.GetClassName(hwnd).casefold()!=rule['window_class'].casefold():return True
                if rule.get('window_process') and window_process_name(hwnd)!=rule['window_process'].casefold().removesuffix('.exe'):return True
                title=win32gui.GetWindowText(hwnd)
                if not title:return True
                if wanted and self.app_id(hwnd).casefold() in wanted:known.append(hwnd)
                elif rule['window_title'] and rule['window_title'].casefold() in title.casefold():titles.append(hwnd)
            except Exception:pass
            return True
        win32gui.EnumWindows(visit,None)
        return known or titles

    def has_scope(self,element,token):
        current=element
        for _ in range(12):
            if not current:return False
            if class_has(current.CurrentClassName,token):return True
            current=self.walker.GetParentElement(current)
        return False

    def folder(self,root,rule):
        lib=self.lib
        # Search exactly for the configured list-item name, not chat-message text.
        cond=self.automation.CreateAndCondition(self.condition(lib.UIA_ControlTypePropertyId,lib.UIA_ListItemControlTypeId),
              self.condition(lib.UIA_NamePropertyId,rule['folder']))
        found=root.FindAll(lib.TreeScope_Descendants,cond)
        matches=[found.GetElement(i) for i in range(found.Length)]
        matches=[element for element in matches if self.has_scope(element,rule['scope_class'])]
        if len(matches)!=1:raise CounterUnavailable('folder not found' if not matches else 'multiple matching folders')
        folder=matches[0]
        badges=[]
        for element in self.elements(folder,lib.UIA_GroupControlTypeId):
            cls=element.CurrentClassName
            if class_has(cls,rule['badge_class']):badges.append((cls,element.CurrentName))
        buttons=[el.CurrentName for el in self.elements(folder,lib.UIA_ButtonControlTypeId)]
        return folder_count(badges,buttons,rule)

    def tab(self,root,rule):
        names=[]
        for element in self.elements(root,self.lib.UIA_ButtonControlTypeId):
            if not class_has(element.CurrentClassName,rule['badge_class']):continue
            if not self.has_scope(element,rule['scope_class']):continue
            names.append(element.CurrentName)
        return select_tab_count(names,rule['folder'])

    def messages(self,root,rule):
        groups=list(self.elements(root,self.lib.UIA_GroupControlTypeId))
        scopes=[el for el in groups if class_has(el.CurrentClassName,rule['scope_class'])]
        if len(scopes)!=1:raise CounterUnavailable('chat list not found' if not scopes else 'multiple chat lists')
        badges=[]
        for el in self.elements(scopes[0],self.lib.UIA_GroupControlTypeId):
            cls=el.CurrentClassName
            if class_has(cls,rule['badge_class']):badges.append((cls,el.CurrentName))
        return sum_badges(badges,rule)

    def read(self,source):
        hwnds=self.windows(source)
        if not hwnds:raise CounterUnavailable('window not found')
        candidates=[];reason='counter not found'
        for hwnd in hwnds:
            try:
                root=self.automation.ElementFromHandle(hwnd)
                cond=self.condition(self.lib.UIA_ControlTypePropertyId,self.lib.UIA_DocumentControlTypeId)
                doc=root.FindFirst(self.lib.TreeScope_Descendants,cond)
                # Native messengers may expose the controls without a web Document.
                root=doc if doc else root
                mode=source['counter']['mode']
                reader={'uia_folder':self.folder,'uia_tab':self.tab,'uia_messages':self.messages}[mode]
                value=reader(root,source['counter'])
                candidates.append(value)
            except CounterUnavailable as exc:reason=str(exc)
            except Exception as exc:reason=error_id(exc)
        if not candidates:raise CounterUnavailable(reason)
        if len(candidates)>1:raise CounterUnavailable('multiple matching windows')
        return candidates[0]


@dataclass(frozen=True)
class Sample:
    state: AppState
    time: float


class UIAWorker:
    """One read-only background COM reader; fresh samples only, never stale toasts."""
    def __init__(self,cfg,backend=WindowsUIA,clock=time.monotonic):
        self.cfg=copy.deepcopy(cfg);self.backend=backend;self.clock=clock
        self.lock=threading.Lock();self.stop=threading.Event();self.wake=threading.Event()
        self.version=0;self.samples={};self.thread=None;self.import_error=None

    def configure(self,cfg):
        with self.lock:
            if cfg==self.cfg:return
            self.cfg=copy.deepcopy(cfg);self.version+=1;self.samples={}
        self.wake.set()

    def start(self):
        # Import comtypes on the application thread before starting the MTA worker.
        # It initializes COM on first import. The actual UIA object lives only in the worker.
        try:import comtypes
        except Exception as exc:self.import_error=error_id(exc)
        self.thread=threading.Thread(target=self._run,daemon=True,name='Accessibility-reader')
        self.thread.start()

    def states(self):
        with self.lock:
            if self.import_error:return {m["id"]:AppState(0,status="error: "+self.import_error) for m in configured_sources(self.cfg)}
            cutoff=self.clock()-max(15.,float(self.cfg['poll_seconds'])*3)
            return {key:sample.state for key,sample in self.samples.items() if sample.time>=cutoff}

    def _run(self):
        if self.import_error:
            print('Accessibility:',self.import_error,flush=True)
            return
        import comtypes
        initialized=False;reader=None
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED);initialized=True
            while not self.stop.is_set():
                with self.lock:cfg=copy.deepcopy(self.cfg);version=self.version
                sources=configured_sources(cfg)
                if sources:
                    if reader is None:
                        try:reader=self.backend()
                        except Exception as exc:
                            reason='error: '+error_id(exc)
                            for source in sources:self._publish(source,version,AppState(0,status=reason))
                    if reader is not None:
                        for source in sources:
                            if self.stop.is_set():break
                            try:
                                result=reader.read(source);state=AppState(result.value,status='connected',counter_text=result.display)
                            except CounterUnavailable as exc:state=AppState(0,status=str(exc))
                            except Exception as exc:state=AppState(0,status='error: '+error_id(exc))
                            self._publish(source,version,state)
                self.wake.wait(max(2.,float(cfg['poll_seconds'])));self.wake.clear()
        except Exception as exc:
            print('Accessibility worker:',error_id(exc),flush=True)
        finally:
            reader=None
            if initialized:comtypes.CoUninitialize()

    def _publish(self,source,version,state):
        with self.lock:
            if version!=self.version:return
            prev=self.samples.get(source['id']);self.samples[source['id']]=Sample(state,self.clock())
        if prev is None or prev.state!=state:
            print(f"Accessibility {source['name']}: {state.status}"+(f" ({state.counter_text or state.count})" if state.status=='connected' else ''),flush=True)

    def close(self):
        self.stop.set();self.wake.set()
        if self.thread:self.thread.join(timeout=2)
