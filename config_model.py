# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordered, user-editable source and tile definitions."""
from __future__ import annotations
import copy
import re
import uuid
from urllib.parse import urlsplit

INBOX_SOURCE = 'outlook_inbox'
MAX_ENABLED_TILES = 4
GENERIC_BROWSER_IDS = {'chrome','msedge','microsoftedge','vivaldi','chromium'}
COUNTER_MODES = {'windows':'Windows notifications', 'uia_folder':'Unread chats in folder',
                 'uia_messages':'Unread messages in loaded chat list', 'uia_tab':'Unread tab counter'}


def counter_defaults():
    return {'mode':'windows','window_title':'','window_class':'','window_process':'','folder':'',
            'scope_class':'','badge_class':'counter','mute_class':'counter--mute','exclude_muted':True}



def new_id():
    return uuid.uuid4().hex


def new_messenger(name='New messenger'):
    return {'id':new_id(),'name':name,'app_names':[],'app_ids':[], 'hosts':[], 'id_contains':[], 'counter':counter_defaults()}


def new_tile(source, label):
    inbox=source==INBOX_SOURCE
    return {'id':new_id(),'source':source,'enabled':True,'label':label,
            'icon':'Inbox' if inbox else 'Message','icon_file':'','accent':'#73A9FF' if inbox else '#41C2F3',
            'show_icon':True,'show_label':True,'show_status':True,'label_size':13,'count_size':37,'status_size':12,
            'active_text':'Unread mail' if inbox else 'Active alerts','empty_text':'No unread' if inbox else 'No alerts'}


def deep_merge(base, override):
    result=copy.deepcopy(base)
    for k,v in override.items():
        if isinstance(v,dict) and isinstance(result.get(k),dict):
            result[k]=deep_merge(result[k],v)
        else:
            result[k]=copy.deepcopy(v)
    return result


def migrate_config(defaults, existing):
    """Legacy dictionaries merge with default definitions; v4 lists replace defaults."""
    existing=copy.deepcopy(existing)
    n=existing.setdefault('notifications',{})
    if 'messengers' not in n:
        m=copy.deepcopy(defaults['notifications']['messengers'])
        for entry in m:
            k=entry['id']
            for field in ('app_names','app_ids'):
                if k in n.get(field,{}):entry[field]=n[field][k]
            if k=='eXpress' and 'express_host' in n:
                entry['hosts']=[n['express_host']] if n['express_host'] else []
        n['messengers']=m
    for k in ('app_names','app_ids','express_host'):n.pop(k,None)
    a=existing.setdefault('appearance',{})
    if isinstance(a.get('tiles'),dict):
        old=a['tiles']
        a['tiles']=[{**tile,**old.get(tile['id'],{})} for tile in defaults['appearance']['tiles']]
    cfg=deep_merge(defaults,existing)
    if 'schema_version' not in existing and cfg['notifications']['poll_seconds']==2:
        cfg['notifications']['poll_seconds']=1
    presets={m['id']:m.get('counter',{}) for m in defaults['notifications']['messengers']}
    for messenger in cfg['notifications']['messengers']:
        previous=messenger.get('counter')
        preset=presets.get(messenger['id'],{})
        # Upgrade an untouched old Windows-alert preset to a newly supported direct counter.
        # An explicitly customized counter, including a deliberate v6 Windows mode, stays unchanged.
        untouched=previous is not None and deep_merge(counter_defaults(),previous)==counter_defaults()
        if previous is None or (existing.get('schema_version',0)<6 and untouched and preset.get('mode','windows')!='windows'):
            previous=preset
        messenger['counter']=deep_merge(counter_defaults(),previous)
        # Default labels reflect the measurement; explicitly customized labels stay intact.
        if messenger['counter']['mode']!='windows':
            for tile in cfg['appearance']['tiles']:
                if tile['source']==messenger['id']:
                    if tile['active_text']=='Active alerts':tile['active_text']={'uia_folder':'Unread chats','uia_tab':'Unread','uia_messages':'Loaded unread'}[messenger['counter']['mode']]
                    if tile['empty_text']=='No alerts':tile['empty_text']='No unread'
    cfg['schema_version']=6
    return cfg


def normalize_host(value):
    value=value.strip().casefold()
    if not value:return ''
    try:
        host=urlsplit(value if '://' in value else '//'+value).hostname
    except ValueError:
        host=None
    if not host or not re.fullmatch(r'[a-z0-9._-]+',host):
        raise ValueError(f'Invalid website hostname: {value}')
    return host


def messenger_names(cfg):
    return {m['id']:m['name'] for m in cfg['notifications']['messengers']}
