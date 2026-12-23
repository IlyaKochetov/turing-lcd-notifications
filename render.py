# SPDX-License-Identifier: GPL-3.0-or-later
"""480x320 dashboard with exact update regions and four notification tiles."""
from __future__ import annotations
import math
import os
import json
import sys
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sources import CalendarState, NotificationState
from config_model import INBOX_SOURCE

SIZE=(480,320)
BG="#101720"
PANEL="#1B2634"
FG="#F2F6FB"
MUTED="#9CAEC0"
DIM="#52677D"
GREEN="#3DDBAA"
ORANGE="#FFB04B"
RED="#FF6369"
ACCENTS=("#41C2F3","#A9A1FF","#44D9AA","#73A9FF")
ICON_STYLES=("Telegram","MAX","eXpress","Inbox","Bell","Message","Dot","Custom","None")
# Contiguous regions cover every pixel even when tile widths change.
REGIONS=((0,0,480,63),(0,63,480,170),(0,170,129,291),(129,170,244,291),
         (244,170,359,291),(359,170,480,291),(0,291,480,320))

@lru_cache(maxsize=1)
def appearance_defaults():
    root=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent))
    return json.loads((root/"settings.defaults.json").read_text(encoding="utf-8-sig"))["appearance"]

def appearance(config):
    base=appearance_defaults()
    override=(config or {}).get("appearance",{})
    return {"calendar":{**base["calendar"],**override.get("calendar",{})},
            "tiles":override.get("tiles",base["tiles"])}

def tile_layout(visible):
    n=len(visible)
    if not n:return []
    gap=7; total=452
    return [(app,14+i*(total+gap)//n,14+((i+1)*(total+gap)//n)-gap-1) for i,app in enumerate(visible)]



@lru_cache(maxsize=48)
def font(size,bold=False):
    windows=Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"
    for f in (windows/("segoeuib.ttf" if bold else "segoeui.ttf"),
              windows/("arialbd.ttf" if bold else "arial.ttf"),
              Path("/usr/share/fonts/truetype/dejavu")/("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
              Path("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(str(f),size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def fit(draw,text,f,width):
    text=" ".join(str(text).split())
    if draw.textlength(text,font=f)<=width:
        return text
    while text and draw.textlength(text+"…",font=f)>width:
        text=text[:-1]
    return text.rstrip()+"…"


def txt(d,xy,text,size,color=FG,bold=False,anchor="lt",max_width=None):
    f=font(size,bold)
    s=str(text)
    if max_width:
        s=fit(d,s,f,max_width)
    d.text(xy,s,font=f,fill=color,anchor=anchor)


def icon(d,app,cx,cy,color):
    if app=="Telegram":
        d.polygon([(cx-10,cy-3),(cx+10,cy-10),(cx+6,cy+10),(cx-1,cy+3),(cx-5,cy+7),(cx-3,cy)],fill=color)
        d.line([(cx-3,cy),(cx+7,cy-7)],fill=BG,width=2)
    elif app=="MAX":
        d.rounded_rectangle((cx-9,cy-9,cx+10,cy+8),radius=6,outline=color,width=2)
        d.polygon([(cx-5,cy+5),(cx-9,cy+11),(cx+1,cy+7)],fill=color)
    elif app=="eXpress":
        d.rounded_rectangle((cx-10,cy-8,cx+10,cy+8),radius=4,outline=color,width=2)
        d.line([(cx-5,cy+8),(cx-8,cy+11),(cx+1,cy+8)],fill=color,width=2)
        d.line([(cx-5,cy-2),(cx+5,cy-2)],fill=color,width=2)
        d.line([(cx-5,cy+2),(cx+2,cy+2)],fill=color,width=2)
    elif app=="Inbox":
        d.rounded_rectangle((cx-10,cy-7,cx+10,cy+7),radius=2,outline=color,width=2)
        d.line([(cx-9,cy-6),(cx,cy+1),(cx+9,cy-6)],fill=color,width=2)
    elif app=="Bell":
        d.arc((cx-8,cy-11,cx+8,cy+5),180,360,fill=color,width=2)
        d.line([(cx-8,cy-3),(cx-8,cy+5),(cx-11,cy+8),(cx+11,cy+8),(cx+8,cy+5),(cx+8,cy-3)],fill=color,width=2)
        d.ellipse((cx-2,cy+9,cx+2,cy+12),fill=color)
    elif app=="Message":
        d.rounded_rectangle((cx-10,cy-8,cx+10,cy+7),radius=4,outline=color,width=2)
        d.line([(cx-4,cy+7),(cx-8,cy+11),(cx+2,cy+7)],fill=color,width=2)
    else:
        d.ellipse((cx-5,cy-5,cx+5,cy+5),fill=color)

@lru_cache(maxsize=48)
def custom_icon(path,mtime,active):
    # Load only a small, locally selected image. Never contact a remote URL.
    with Image.open(path) as src:
        src.thumbnail((64,64),Image.Resampling.LANCZOS)
        img=ImageOps.contain(src.convert("RGBA"),(24,24),Image.Resampling.LANCZOS)
    if not active:
        a=img.getchannel("A")
        gray=ImageOps.grayscale(img).point(lambda v: int(v*.55))
        img=Image.merge("RGBA",(gray,gray,gray,a))
    return img

def draw_tile_icon(im,d,tile,cx,cy,colour,active):
    style=tile["icon"]
    if style=="None" or not tile["show_icon"]:return
    if style=="Custom":
        try:
            path=Path(tile["icon_file"])
            img=custom_icon(str(path),path.stat().st_mtime_ns,active)
            im.paste(img,(cx-img.width//2,cy-img.height//2),img)
            return
        except (OSError,ValueError,Image.DecompressionBombError):
            style="Dot"
    icon(d,style,cx,cy,colour)


def meeting_level(seconds,cfg):
    if seconds<=60*cfg["critical_minutes"]:
        return "critical"
    if seconds<=60*cfg["red_minutes"]:
        return "red"
    if seconds<=60*cfg["warning_minutes"]:
        return "orange"
    return "normal"


def countdown_text(seconds,critical):
    sec=max(0,math.ceil(seconds))
    if critical:
        return f"In {sec//60}:{sec%60:02}"
    m=max(1,math.ceil(sec/60))
    if m<60:
        return f"In {m} min"
    if m<1440:
        h,m=divmod(m,60)
        return f"In {h}h {m:02}m"
    days,hours=divmod(m//60,24)
    return f"In {days}d {hours}h"


def render(now,cal:CalendarState,ns:NotificationState,config=None):
    cfg=(config or {}).get("outlook",{"warning_minutes":30,"red_minutes":15,"critical_minutes":1})
    ncfg=(config or {}).get("notifications",{})
    acfg=appearance(config)
    calendar_style=acfg["calendar"]
    im=Image.new("RGB",SIZE,BG)
    d=ImageDraw.Draw(im)
    txt(d,(15,11),now.strftime("%H:%M"),38,bold=True)
    txt(d,(463,17),now.strftime("%a, %d %b").upper(),17,MUTED,anchor="rt")
    d.line((15,58,465,58),fill="#263547",width=1)
    meeting=next((m for m in cal.meetings if m.start>=now),None)
    if cal.status=="connected" and meeting:
        seconds=(meeting.start-now).total_seconds()
        level="future" if meeting.start.date()>now.date() else meeting_level(seconds,cfg)
        critical=level=="critical"
        colour={"normal":calendar_style["normal_color"],"orange":calendar_style["warning_color"],"red":calendar_style["red_color"],"critical":"#FFFFFF","future":calendar_style["future_day_color"]}[level]
        panel=calendar_style["critical_background"] if critical else PANEL
        d.rounded_rectangle((14,66,465,165),radius=12,fill=panel)
        d.rounded_rectangle((14,67,20,164),radius=3,fill="#FF8A97" if critical else colour)
        txt(d,(31,77),calendar_style["critical_header"] if critical else calendar_style["header"],13,"#FFE3E5" if critical else MUTED,True,max_width=420)
        txt(d,(31,98),countdown_text(seconds,critical),36 if critical else 32,colour,True,max_width=280)
        time_text=meeting.start.strftime("%H:%M") if meeting.start.date()==now.date() else meeting.start.strftime("%a %H:%M")
        txt(d,(452,104),time_text,20,FG,True,anchor="rt",max_width=118)
        txt(d,(31,141),meeting.subject or "Calendar appointment",16,FG,max_width=410)
    else:
        d.rounded_rectangle((14,66,465,165),radius=12,fill=PANEL)
        txt(d,(31,80),"OUTLOOK CALENDAR",13,MUTED,True)
        text,colour=(calendar_style["empty_text"],FG) if cal.status=="connected" else (
            ("Calendar disabled",MUTED) if cal.status=="disabled" else (
                ("Connecting…",MUTED) if cal.status=="starting" else ("Calendar unavailable",ORANGE)))
        txt(d,(31,108),text,25,colour,True,max_width=420)

    modes={m["id"]:m.get("counter",{}).get("mode","windows") for m in ncfg.get("messengers",[])}
    visible=[tile for tile in acfg["tiles"] if tile["enabled"]]
    health=[]
    for tile,x,x1 in tile_layout(visible):
        source=tile["source"]
        custom_counter="";unavailable_text="Unavailable"
        if source==INBOX_SOURCE:
            connected=cal.inbox_status=="connected" and cal.inbox_unread is not None
            count=cal.inbox_unread or 0
            title=""
        else:
            state=ns.apps.get(source)
            direct=modes.get(source,'windows')!='windows'
            connected=state is not None and state.status=='connected' and (direct or ns.status=='connected')
            count=state.count if state else 0
            title=state.title if state else ""
            custom_counter=state.counter_text if state else ""
            if direct and not connected:unavailable_text="App unavailable"
        health.append(connected)
        active=connected and count>0
        colour=tile["accent"] if active else DIM
        d.rounded_rectangle((x,176,x1,283),radius=10,fill=PANEL)
        with_icon=tile["show_icon"] and tile["icon"]!="None"
        label_visible=tile["show_label"] and bool(tile["label"])
        start=x+34 if with_icon else x+10
        if with_icon:
            draw_tile_icon(im,d,tile,x+16 if label_visible else (x+x1)//2,195,colour,active)
        if label_visible:
            txt(d,(start,195),tile["label"],int(tile["label_size"]),FG if active else MUTED,True,anchor="lm",max_width=max(4,x1-start-4))
        counter=(custom_counter or ("999+" if count>999 else str(count))) if connected else "—"
        size=int(tile["count_size"])
        txt(d,((x+x1)//2,209),counter,min(size,32) if len(counter)>3 else size,colour,True,anchor="mt",max_width=x1-x-8)
        label=title or (tile["active_text"] if count else tile["empty_text"]) if connected else unavailable_text
        if tile["show_status"]:
            txt(d,((x+x1)//2,260),label,int(tile["status_size"]),MUTED,anchor="mt",max_width=x1-x-8)
    good=cal.status in ("connected","disabled") and cal.inbox_status in ("connected","disabled") and all(health)
    status="Monitoring" if good else ("Connecting" if ns.status=="starting" or cal.status=="starting" else "Check connection")
    d.ellipse((17,302,24,309),fill=GREEN if good else ORANGE)
    txt(d,(31,298),status,13,MUTED)
    if ncfg.get("show_unmapped_browser",False) and ns.unknown_browser:
        txt(d,(463,298),f"{ns.unknown_browser} unmapped browser alerts",13,ORANGE,anchor="rt",max_width=295)
    return im


def render_stopped(now):
    """Clear stale private data when the dashboard exits normally."""
    im=Image.new('RGB',SIZE,BG)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((202,57,278,123),radius=15,outline=DIM,width=3)
    d.line((240,72,240,94),fill=ORANGE,width=5)
    d.arc((221,77,259,113),start=-51,end=231,fill=ORANGE,width=4)
    txt(d,(240,150),'Dashboard stopped',30,MUTED,True,anchor='mt',max_width=450)
    txt(d,(240,200),'Monitoring is off',17,DIM,anchor='mt')
    txt(d,(240,263),now.strftime('Stopped at %H:%M'),14,DIM,anchor='mt')
    return im
