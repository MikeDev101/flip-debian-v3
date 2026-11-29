"""Pure existing keyscript parser and nominal preview-deadline admission (host only)."""
import argparse
import json
import re
import sys

INITIAL_MS=1000
MARGIN_MS=250
MAX_ITEMS=512
INT_MAX=2147483647

def key_items(keys):
    """The key script as (code, value, wait_ms), value -1 for a press-and-release, as platform.c parses it."""
    items = []
    for item in filter(None, keys.split(",")):
        found = re.fullmatch(r"(\d+)(?:=(\d+))?(?::(\d+))?", item)
        if not found:
            raise ValueError("bad key script item %r" % item)
        items.append((int(found.group(1)), int(found.group(2)) if found.group(2) else -1, int(found.group(3) or 200)))
    return items


def capture_items(keys):
    if not isinstance(keys,str): raise ValueError('key script must be text')
    # Platform gives empty interior tokens a timed no-op; do not silently skip them in admission.
    if keys and any(not token for token in keys.rstrip(',').split(',')):
        raise ValueError('empty interior key item')
    if keys.endswith(',,'): raise ValueError('empty interior key item')
    items=key_items(keys)
    if len(items)>MAX_ITEMS: raise ValueError('more than512 key items')
    for code,value,wait in items:
        if not 0<=code<=INT_MAX or value not in (-1,0,1,2) or not 0<=wait<=INT_MAX:
            raise ValueError('key/value/wait outside platform bounds')
    return items

def last_input_ms(keys):
    items=capture_items(keys)
    return INITIAL_MS+sum(wait for _,_,wait in items[:-1]) if items else None

def capture_budget(keys,seconds,margin_ms=MARGIN_MS):
    if isinstance(seconds,bool) or not isinstance(seconds,int) or not 1<=seconds<=INT_MAX//1000:
        raise ValueError('seconds must be a positive platform-safe integer')
    if isinstance(margin_ms,bool) or not isinstance(margin_ms,int) or margin_ms<0:
        raise ValueError('render margin must be a nonnegative integer')
    items=capture_items(keys);last=last_input_ms(keys)
    minimum=((last if last is not None else 0)+margin_ms+999)//1000
    minimum=max(1,minimum)
    return dict(input_count=len(items),last_input_ms=last,margin_ms=margin_ms,
                minimum_seconds=minimum,requested_seconds=seconds,admitted=seconds>=minimum)

def main():
    parser=argparse.ArgumentParser(description='Strict nominal capture schedule admission; never extends a budget')
    parser.add_argument('--capture',nargs=3,metavar=('NAME','KEYS','SECONDS'),required=True)
    args=parser.parse_args();name,keys,seconds=args.capture
    try:
        if not re.fullmatch(r'[1-9][0-9]*',seconds): raise ValueError('seconds must be a positive integer')
        result=dict(name=name,**capture_budget(keys,int(seconds)))
    except ValueError as error:
        print(json.dumps(dict(name=name,admitted=False,error=str(error)),sort_keys=True));return 2
    print(json.dumps(result,sort_keys=True));return 0 if result['admitted'] else 2
if __name__=='__main__':raise SystemExit(main())
