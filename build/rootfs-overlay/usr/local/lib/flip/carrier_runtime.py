"""Resolve the stock per-SIM bundle once and publish private runtime inputs."""
from pathlib import Path
import json
import os
import re
import sys
import tempfile

BASE=Path(__file__).resolve().parent
for directory in (BASE/'carrierconfig',BASE/'signal'):
    sys.path.insert(0,str(directory))
if len(BASE.parents)>5:
    repository=BASE.parents[5]
    for directory in (repository/'tools/telephony/carrierconfig',repository/'tools/telephony/signal'):
        if directory.is_dir():sys.path.insert(0,str(directory))
import carrier_config
from signal_conf import render


def resolve(sim,config,database):
    operator=config['operator']
    chosen=next((c for c in database['carriers'] if c['id']==config['carrier_id']),None)
    generic=[c for c in database['carriers'] if any(set(rule)=={'mccmnc_tuple'} and operator in rule['mccmnc_tuple'] for rule in c['rules'])]
    mno=min(generic,key=lambda c:c['id']) if generic else chosen
    identity=carrier_config.identity(dict(sim,mcc=operator[:3],mnc=operator[3:]),chosen,mno)
    return carrier_config.get_config(identity)


def atomic(path,text,mode=0o600):
    """MODE 0o640 for what the RIL's bridge reads (group radio from the setgid /run/flip; docs/platform/privileges.md)."""
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        os.fchmod(fd,mode)
        with os.fdopen(fd,'w') as output:output.write(text)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def write(sim,config,database,directory='/run/flip'):
    directory=Path(directory);directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    try:
        settings=resolve(sim,config,database)
    except (OSError,ValueError,KeyError):
        # An absent optional data bundle must neither block service nor retain
        # the previous SIM's thresholds. Empty input selects native defaults.
        settings={}
    publish_settings(settings,directory)
    atomic(directory/'signal.conf',render(settings),0o640)
    publish_voicemail(settings,config,directory)
    publish_dial_policy(settings,directory)
    alert_channels(config,directory)
    return settings


def publish_settings(settings,directory):
    """The carrier's settings for every program: read by the interface too (flip-ui: Call settings rows, the composer's
    audio entry); stock's public carrier values only, nothing of the SIM's identity. Root's alone, the interface would
    read every key as absent."""
    atomic(Path(directory)/'carrier-config.json',json.dumps(settings,ensure_ascii=False,sort_keys=True)+'\n',0o644)


def publish_voicemail(settings, config, directory):
    path = Path(directory)/'voicemail-config.json'
    keys = ('default_vm_number_string', 'default_vm_number_roaming_string',
            'default_vm_number_roaming_and_ims_unregistered_string',
            'config_telephony_use_own_number_for_voicemail_bool',
            'config_telephony_nocountry_number_for_voicemail_bool', 'dial_string_replace_string_array')
    try:
        identity = config['sim_fingerprint']
        if not re.fullmatch(r'[0-9a-f]{64}', identity):
            raise ValueError('Invalid SIM identity')
        policy = {key:settings[key] for key in keys if key in settings}
        atomic(path,json.dumps(dict(identity=identity, policy=policy))+'\n')
    except (OSError, KeyError, TypeError, ValueError):
        try:path.unlink(missing_ok=True)
        except OSError:pass


DIAL_POLICY_LIMITS=(32,16)   # tools/ux/mmi/dial_policy.h: DIAL_POLICY_TWO_MAX, DIAL_POLICY_FAC_MAX


def dial_policy(settings):
    """The two stock lists the dialer needs, in the format of tools/ux/mmi/dial_policy.h.

    GsmMmiCode compares both with String.equals: a dialled string of at most two
    characters against mmi_two_digit_number_pattern_string_array, and the two- or
    three-digit service code against feature_access_codes_string_array. An entry of
    any other shape can never be equal to what it is compared with, so leaving it
    out changes nothing; repeated entries likewise. A missing or null list is the
    framework default, an empty list. Anything that is not a list of strings, or
    more entries than the reader accepts, raises: no partial policy is published.
    """
    def entries(key,shape,limit):
        values=settings.get(key)
        if values is None:values=[]
        if not isinstance(values,list) or not all(isinstance(value,str) for value in values):
            raise ValueError('carrier dial policy is not a list of strings')
        kept=[value for value in dict.fromkeys(values) if re.fullmatch(shape,value,re.ASCII)]
        if len(kept)>limit:raise ValueError('carrier dial policy has too many entries')
        return kept
    two=entries('mmi_two_digit_number_pattern_string_array',r'[0-9*#+]{1,2}',DIAL_POLICY_LIMITS[0])
    codes=entries('feature_access_codes_string_array',r'[0-9]{2,3}',DIAL_POLICY_LIMITS[1])
    return ''.join(line+'\n' for line in ('flip-dial-policy 1','two %d'%len(two),*two,'fac %d'%len(codes),*codes,'end'))


def publish_dial_policy(settings,directory):
    """Optional: a policy that cannot be published is removed, so the reader reports
    "not known" instead of the previous SIM's rules; registration is never held up."""
    path=Path(directory)/'dial-policy'
    try:
        atomic(path,dial_policy(settings))
    except Exception:
        try:path.unlink(missing_ok=True)
        except OSError:pass


def alert_channels(config,directory):
    """Emergency-alert channel ranges for this network (stock receiver tables), one
    "start end" per line for the native RIL. A missing table leaves no file, and the
    RIL then leaves the modem's channels as they are."""
    path=Path(directory)/'cb-channels'
    try:
        for candidate in (BASE/'cellbroadcast',*( [BASE.parents[5]/'tools/telephony/cellbroadcast'] if len(BASE.parents)>5 else [])):
            if (candidate/'cell_broadcast.py').is_file() and str(candidate) not in sys.path:sys.path.insert(0,str(candidate))
        import cell_broadcast
        import alert_ui
        operator=str(config.get('operator',''))
        ranges=cell_broadcast.enabled_ranges(cell_broadcast.for_network(cell_broadcast.load(),operator[:3],operator[3:]),alert_ui.preferences())
        if not ranges:raise ValueError('no alert channels')
        atomic(path,''.join(f'{start} {end}\n' for start,end in ranges),0o640)
    except Exception:
        path.unlink(missing_ok=True)
