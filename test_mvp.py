# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
import tempfile
import json
import time
import threading
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image, ImageChops
from sources import AppState, CalendarState, Meeting, Toast, identify, summarize, unavailable, read_inbox
from render import render, SIZE, meeting_level, countdown_text, tile_layout, REGIONS, render_stopped
from dashboard import LCD, read_config, validate_config
from lcd_worker import LCDWorker
from settings_app import split_values
from config_model import new_messenger, new_tile, INBOX_SOURCE
from win_helpers import error_id
from uia_reader import badge_count, folder_count, sum_badges, tab_count, select_tab_count, Count, CounterUnavailable, merge_accessibility, UIAWorker, WindowsUIA

def entry(entries, key):
    return next(e for e in entries if e["id"]==key)

class MVPTests(unittest.TestCase):
    def setUp(self):
        self.cfg = read_config(Path(__file__).with_name("does-not-exist.json"))["notifications"]
        for m in self.cfg["messengers"]:m["counter"]["mode"]="windows"
        entry(self.cfg["messengers"],"eXpress")["hosts"] = ["express.example.com"]

    def test_native(self):
        self.assertEqual(identify(Toast("Telegram Desktop","Telegram.TelegramDesktop","1",()),self.cfg),"Telegram")

    def test_web_origins(self):
        self.assertEqual(identify(Toast("Google Chrome","Chrome", "1",("sender","hidden","https://web.max.ru")),self.cfg),"MAX")
        self.assertEqual(identify(Toast("Google Chrome","Chrome", "1",("express.example.com",)),self.cfg),"eXpress")

    def test_unknown_browser(self):
        t = Toast("Google Chrome","Chrome","1",("a message mentioning web.max.ru",))
        self.assertIsNone(identify(t,self.cfg))
        self.assertEqual(summarize([t],self.cfg).unknown_browser,1)

    def test_explicit_and_conflict(self):
        entry(self.cfg["messengers"],"MAX")["app_ids"]=["specific-AUMID"]
        t=Toast("Chrome","specific-AUMID","1",())
        self.assertEqual(identify(t,self.cfg),"MAX")
        entry(self.cfg["messengers"],"eXpress")["app_ids"]=["specific-AUMID"]
        self.assertIsNone(identify(t,self.cfg))

    def test_no_message_text_default(self):
        t=Toast("MAX","Max","1",("Private sender or text","private message"))
        state=summarize([t,t],self.cfg)
        self.assertEqual(state.apps["MAX"],AppState(2))
        self.assertEqual(summarize([],self.cfg).apps["MAX"],AppState(0))
        self.cfg["show_notification_titles"]=True
        self.assertEqual(summarize([t],self.cfg).apps["MAX"].title,"Private sender or text")

    def test_render_and_partial_update(self):
        now=datetime(2026,12,23,14,48)
        cal=CalendarState("connected",(Meeting(now+timedelta(minutes=12),"Длинное русское название встречи " * 8),),12,"connected")
        first=render(now,cal,summarize([],self.cfg))
        second=render(now,cal,summarize([Toast("MAX","MAX","1",())],self.cfg))
        self.assertEqual(first.size,SIZE)
        self.assertIsNotNone(ImageChops.difference(first,second).getbbox())
        lcd=LCD.__new__(LCD)
        lcd.device=Mock()
        lcd.last=None
        lcd.show(first); lcd.show(first); lcd.show(second)
        self.assertEqual(lcd.device.DisplayPILImage.call_count,2)
        args=lcd.device.DisplayPILImage.call_args
        box=ImageChops.difference(first,second).getbbox()
        self.assertEqual(args.kwargs,{"x":box[0],"y":box[1]})
        self.assertEqual(args.args[0].size,(box[2]-box[0],box[3]-box[1]))
        self.assertLess(args.args[0].width,115)
        self.assertLess(args.args[0].height,121)
        # Reconstruct the changed frame with the exact transmitted rectangle.
        copy=first.copy()
        copy.paste(args.args[0], (args.kwargs["x"],args.kwargs["y"]))
        self.assertIsNone(ImageChops.difference(copy,second).getbbox())
        failed=render(now,CalendarState("error"),unavailable("error"))
        self.assertEqual(failed.size,SIZE)

    def test_inbox_reads_default_folder(self):
        ns=Mock()
        ns.GetDefaultFolder.return_value.UnReadItemCount=17
        self.assertEqual(read_inbox(ns),17)
        ns.GetDefaultFolder.assert_called_once_with(6)

    def test_thresholds(self):
        cfg={"warning_minutes":30,"red_minutes":15,"critical_minutes":1}
        self.assertEqual(meeting_level(1801,cfg),"normal")
        self.assertEqual(meeting_level(1800,cfg),"orange")
        self.assertEqual(meeting_level(900,cfg),"red")
        self.assertEqual(meeting_level(60,cfg),"critical")
        self.assertEqual(countdown_text(59,True),"In 0:59")

    def test_upgrade_config(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"settings.json"
            path.write_text(json.dumps({"lcd":{"com_port":"COM9"},"notifications":{"poll_seconds":2,"app_ids":{"MAX":["my-ID"]}}}))
            cfg=read_config(path)
            self.assertEqual(cfg["lcd"]["com_port"],"COM9")
            self.assertEqual(entry(cfg["notifications"]["messengers"],"MAX")["app_ids"],["my-ID"])
            self.assertEqual(cfg["notifications"]["poll_seconds"],1)
            self.assertEqual(cfg["outlook"]["warning_minutes"],30)
            self.assertEqual(cfg["outlook"]["inbox_refresh_seconds"],3)

    def test_inbox_and_meeting_render(self):
        now=datetime(2026,12,23,14,48)
        ns=summarize([],self.cfg)
        normal=render(now,CalendarState("connected",(Meeting(now+timedelta(minutes=31),"Meeting"),),12,"connected"),ns)
        critical=render(now,CalendarState("connected",(Meeting(now+timedelta(seconds=30),"Meeting"),),12,"connected"),ns)
        self.assertNotEqual(normal.getpixel((23,135)),critical.getpixel((23,135)))
        self.assertEqual(critical.getpixel((23,135)),(165,31,48))
        unread0=render(now,CalendarState("connected",(),0,"connected"),ns)
        unread12=render(now,CalendarState("connected",(),12,"connected"),ns)
        box=ImageChops.difference(unread0,unread12).getbbox()
        self.assertGreaterEqual(box[0],359)
        self.assertLessEqual(box[2],467)

    def test_writer_keeps_latest_frame(self):
        began=threading.Event()
        release=threading.Event()
        written=[]
        class FakeLCD:
            def __init__(self,cfg): pass
            def show(self,frame):
                written.append(frame)
                if frame==1:
                    began.set();release.wait(2)
            def close(self): pass
        with patch("lcd_worker.LCD",FakeLCD):
            worker=LCDWorker({"enabled":True})
            worker.start()
            try:
                worker.submit(1)
                self.assertTrue(began.wait(2))
                worker.submit(2)
                worker.submit(3)
                release.set()
                until=time.monotonic()+2
                while len(written)<2 and time.monotonic()<until:
                    time.sleep(.02)
                self.assertEqual(written,[1,3])
            finally:
                release.set();worker.close()

    def test_public_defaults_and_mapping(self):
        cfg=read_config(Path(__file__).with_name("does-not-exist.json"))
        self.assertEqual(entry(cfg["notifications"]["messengers"],"MAX")["app_ids"],[])
        self.assertEqual(cfg["schema_version"],6)
        self.assertEqual(split_values("A; B; A\nC"),["A","B","C"])
        entry(cfg["notifications"]["messengers"],"MAX")["app_ids"]=["Chrome"]
        with self.assertRaises(ValueError):validate_config(cfg)

    def test_appearance_custom_icon_and_two_tiles(self):
        cfg=read_config(Path(__file__).with_name("does-not-exist.json"))
        now=datetime(2026,1,1,14,48)
        cal=CalendarState("connected",(),9,"connected")
        entry(cfg["notifications"]["messengers"],"MAX")["counter"]["mode"]="windows"
        ns=summarize([Toast("MAX","Max","1",())],cfg["notifications"])
        entry(cfg["appearance"]["tiles"],"Telegram")["enabled"]=False
        entry(cfg["appearance"]["tiles"],"eXpress")["enabled"]=False
        entry(cfg["appearance"]["tiles"],"MAX")["label"]="Custom chat"
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"icon.png"
            Image.new("RGBA",(24,24),(255,0,255,255)).save(path)
            tile=entry(cfg["appearance"]["tiles"],"MAX")
            tile["icon"]="Custom";tile["icon_file"]=str(path)
            validate_config(cfg)
            frame=render(now,cal,ns,cfg)
            self.assertEqual(frame.getpixel((30,195)),(255,0,255))
        self.assertEqual(len(tile_layout(["MAX","Inbox"])),2)
        self.assertEqual(frame.size,SIZE)
        for x in range(480):
            self.assertTrue(any(x0<=x<x1 and y0<=200<y1 for x0,y0,x1,y1 in REGIONS))

    def test_custom_source_and_ordered_tiles(self):
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        messenger=new_messenger('Teams')
        messenger['app_ids']=['Custom.Teams'];messenger['hosts']=['https://teams.example.com/']
        cfg['notifications']['messengers']=[messenger]
        inbox=new_tile(INBOX_SOURCE,'Inbox')
        teams=new_tile(messenger['id'],'Teams')
        cfg['appearance']['tiles']=[inbox,teams]
        validate_config(cfg)
        state=summarize([Toast('Teams','Custom.Teams','1',()),Toast('Chrome','Chrome','2',('https://teams.example.com',)),Toast('Telegram','Telegram.TelegramDesktop','3',())],cfg['notifications'])
        self.assertEqual(state.apps,{messenger['id']:AppState(2)})
        now=datetime(2026,1,1,14,48)
        cal=CalendarState('connected',(),7,'connected')
        first=render(now,cal,state,cfg)
        cfg['appearance']['tiles'].reverse()
        second=render(now,cal,state,cfg)
        self.assertIsNotNone(ImageChops.difference(first,second).getbbox())
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json';path.write_text(json.dumps(cfg))
            reread=read_config(path)
            self.assertEqual(reread['appearance']['tiles'],cfg['appearance']['tiles'])
            self.assertEqual(reread['notifications']['messengers'],[messenger])

    def test_legacy_config_migrates_all_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json'
            path.write_text(json.dumps({'schema_version':3,'notifications':{'express_host':'https://express.example.org/','app_ids':{'MAX':['private-id']}},'appearance':{'tiles':{'MAX':{'label':'My chat','enabled':False}}}}))
            cfg=read_config(path)
            self.assertEqual(entry(cfg['notifications']['messengers'],'MAX')['app_ids'],['private-id'])
            self.assertEqual(entry(cfg['notifications']['messengers'],'eXpress')['hosts'],['express.example.org'])
            self.assertEqual(entry(cfg['appearance']['tiles'],'MAX')['label'],'My chat')
            self.assertFalse(entry(cfg['appearance']['tiles'],'MAX')['enabled'])

    def test_empty_lists_stay_empty_and_limit(self):
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        cfg['appearance']['tiles'].append(new_tile(INBOX_SOURCE,'Another'))
        with self.assertRaises(ValueError):validate_config(cfg)
        cfg['appearance']['tiles']=[];cfg['notifications']['messengers']=[]
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json';path.write_text(json.dumps(cfg))
            reread=read_config(path)
            self.assertEqual(reread['appearance']['tiles'],[])
            self.assertEqual(reread['notifications']['messengers'],[])

    def test_missing_module_diagnostics(self):
        self.assertEqual(error_id(ModuleNotFoundError(name='win32timezone')),'ModuleNotFoundError (win32timezone)')

    def test_final_frame_written_on_exit(self):
        written=[];ready=threading.Event()
        class FakeLCD:
            def __init__(self,cfg):pass
            def show(self,frame):written.append(frame);ready.set()
            def close(self):written.append('closed')
        with patch('lcd_worker.LCD',FakeLCD):
            worker=LCDWorker({'enabled':True});worker.start();worker.submit('active')
            self.assertTrue(ready.wait(2))
            worker.close('stopped')
        self.assertEqual(written,['active','stopped','closed'])
        self.assertEqual(render_stopped(datetime.now()).size,SIZE)

    def test_tomorrow_meeting_grey(self):
        now=datetime(2026,1,1,23,55)
        frame=render(now,CalendarState('connected',(Meeting(now+timedelta(minutes=10),'Tomorrow'),),0,'connected'),summarize([],self.cfg))
        self.assertEqual(frame.getpixel((17,100)),(156,174,192))
        self.assertEqual(frame.getpixel((23,135)),(27,38,52))

    def test_uia_folder_one_not_two_or_stale_toasts(self):
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        maxcfg=entry(cfg['notifications']['messengers'],'MAX')
        self.assertEqual(maxcfg['counter']['mode'],'uia_folder')
        rule=maxcfg['counter']
        self.assertEqual(folder_count([('counter svelte-174ybgs','1 unread chat')],['Новые 1 unread chat'],rule),Count(1))
        self.assertEqual(folder_count([],['Новые'],rule),Count(0))
        with self.assertRaises(CounterUnavailable):folder_count([],['Новые 1 unread chat'],rule)
        state=summarize([Toast('MAX','MAX','1',())]*6,cfg['notifications'])
        self.assertNotIn('MAX',state.apps)
        live=merge_accessibility(state,cfg['notifications'],{'MAX':AppState(1)})
        self.assertEqual(live.apps['MAX'].count,1)
        self.assertEqual(merge_accessibility(state,cfg['notifications'],{}).apps['MAX'].status,'waiting for app')
        self.assertEqual(merge_accessibility(unavailable('error'),cfg['notifications'],{'MAX':AppState(0)}).apps['MAX'].status,'connected')

    def test_uia_badge_parser_mute_and_class(self):
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        rule=entry(cfg['notifications']['messengers'],'MAX')['counter']
        self.assertEqual(badge_count('2 новых сообщения'),Count(2))
        self.assertEqual(badge_count('99+ unread chats'),Count(99,True))
        with self.assertRaises(CounterUnavailable):badge_count('2 15')
        self.assertEqual(sum_badges([('counter counter--mute svelte','2 unread'),('counter svelte','3 unread'),('time','18:51')],rule),Count(3))
        rule['exclude_muted']=False
        self.assertEqual(sum_badges([('counter counter--mute svelte','2 unread'),('counter svelte','3 unread')],rule),Count(5))

    def test_accessibility_sample_expiry_and_config_change(self):
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))['notifications']
        source=entry(cfg['messengers'],'MAX');clock=[100.]
        worker=UIAWorker(cfg,clock=lambda:clock[0])
        worker._publish(source,worker.version,AppState(1))
        self.assertEqual(worker.states()['MAX'].count,1)
        clock[0]+=16;self.assertEqual(worker.states(),{})
        worker._publish(source,worker.version,AppState(2))
        cfg['poll_seconds']=3;worker.configure(cfg)
        self.assertEqual(worker.states(),{})
        worker._publish(source,0,AppState(2));self.assertEqual(worker.states(),{})

    def test_express_unread_tab_exact_label(self):
        self.assertEqual(tab_count('Unread 1','Unread'),Count(1))
        self.assertEqual(tab_count('Unread','Unread'),Count(0))
        self.assertEqual(tab_count('Unread (99+)','Unread'),Count(99,True))
        self.assertEqual(tab_count('Unread\n2','Unread'),Count(2))
        self.assertIsNone(tab_count('Mark as unread','Unread'))
        self.assertIsNone(tab_count('Unread 1 2','Unread'))
        self.assertEqual(select_tab_count(['All 42','Unread 1','Unread messages'], 'Unread'),Count(1))
        with self.assertRaises(CounterUnavailable):select_tab_count(['All 42'],'Unread')
        with self.assertRaises(CounterUnavailable):select_tab_count(['Unread 1','Unread 2'],'Unread')

    def test_express_tab_scope_excludes_context_menu_and_messages(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        client=WindowsUIA.__new__(WindowsUIA)
        client.lib=SimpleNamespace(UIA_ButtonControlTypeId=50000)
        client.elements=Mock(return_value=[SimpleNamespace(CurrentClassName='tab',CurrentName='Unread 1',scope=True),
            SimpleNamespace(CurrentClassName='react-contextmenu-item',CurrentName='Unread 9',scope=True),
            SimpleNamespace(CurrentClassName='tab',CurrentName='Unread 42',scope=False),
            SimpleNamespace(CurrentClassName='tab',CurrentName='All 16',scope=True)])
        client.has_scope=lambda element,token:element.scope
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        source=entry(cfg['notifications']['messengers'],'eXpress')
        self.assertEqual(source['counter']['mode'],'uia_tab')
        self.assertEqual(client.tab(object(),source['counter']),Count(1))
        state=summarize([Toast('eXpress','ru.unlimitedtech.express.desktop','1',())],cfg['notifications'])
        self.assertNotIn('eXpress',state.apps)
        self.assertEqual(merge_accessibility(state,cfg['notifications'],{'eXpress':AppState(1)}).apps['eXpress'].count,1)

    def test_v5_express_preset_migration(self):
        from config_model import counter_defaults
        cfg=read_config(Path(__file__).with_name('does-not-exist.json'))
        express=entry(cfg['notifications']['messengers'],'eXpress')
        express['counter']=counter_defaults();express['counter'].pop('window_process')
        express['app_ids']=['custom-express-id']
        cfg['schema_version']=5
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'settings.json';path.write_text(json.dumps(cfg))
            updated=read_config(path)
            result=entry(updated['notifications']['messengers'],'eXpress')
            self.assertEqual(result['counter']['mode'],'uia_tab')
            self.assertEqual(result['counter']['window_process'],'chrome')
            self.assertEqual(result['app_ids'],['custom-express-id'])
            cfg['schema_version']=6
            path.write_text(json.dumps(cfg));self.assertEqual(entry(read_config(path)['notifications']['messengers'],'eXpress')['counter']['mode'],'windows')

    def test_dependency_probe(self):
        import importlib.util
        import importlib.machinery
        import subprocess,sys
        path=Path(__file__).with_name("Turing Dashboard.pyw")
        loader=importlib.machinery.SourceFileLoader("launcher_test",str(path))
        spec=importlib.util.spec_from_loader(loader.name,loader)
        module=importlib.util.module_from_spec(spec);loader.exec_module(module)
        proc=subprocess.run([sys.executable,"-c",module.PROBE,"Pillow>=11","not-a-real-turing-package>=1"],
                            capture_output=True,text=True,check=True)
        result=json.loads(proc.stdout)
        self.assertTrue(result[0]["ok"])
        self.assertFalse(result[1]["ok"])

if __name__=="__main__":
    unittest.main()
