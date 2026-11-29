#!/usr/bin/env python3
"""Extract the stock MediaTek camera provider and its runtime dependencies.

Reads our existing partition images only. Proprietary output stays under the
ignored android-rt directory; no device writes or services are started here.
"""
import os
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[1]
# build/extract-android-rt.sh points these at its stage and at the partitions of the super it extracts from.
RT=Path(os.environ.get('FLIP_ANDROID_RT',ROOT/'build/android-rt'))
VENDOR=Path(os.environ.get('FLIP_STOCK_VENDOR',ROOT/'stock/vendor/vendor.img'))
SYSTEM=Path(os.environ.get('FLIP_STOCK_SYSTEM',ROOT/'stock/system/system.img'))


def command(image, request):
    return subprocess.run(['debugfs','-R',request,str(image)],stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,text=True,check=True).stdout


def dump(image, source, target):
    target.parent.mkdir(parents=True,exist_ok=True)
    command(image,f'dump {source} {target}')
    if target.exists() and target.stat().st_size:return target
    target.unlink(missing_ok=True)
    return None


def extract():
    provider=RT/'vendor/lib/hw/android.hardware.camera.provider@2.6-impl-mediatek.so'
    if not dump(VENDOR,'/lib/hw/'+provider.name,provider):raise RuntimeError('Stock camera provider missing')
    pending=[provider]
    if not dump(SYSTEM,'/system/apex/com.android.tzdata/etc/tz/tzdata',RT/'apex/com.android.tzdata/etc/tz/tzdata'):
        raise RuntimeError('Missing stock bionic time-zone database')
    for source in ('/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek',
                   '/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service',
                   '/lib/hw/vendor.mediatek.hardware.mtkpower@1.1-impl.so',
                   '/lib/hw/android.hardware.graphics.mapper@4.0-impl-mediatek.so',
                   '/lib/hw/gralloc.rogue.so','/lib/hw/gralloc.default.so',
                   '/lib/libmtkperf_client_vendor.so','/lib/libpowerhal.so',
                   '/lib/libpowerhalwrap_vendor.so','/lib/libmpvr.so'):
        found=dump(VENDOR,source,RT/'vendor'/source.lstrip('/'))
        if not found:raise RuntimeError('Missing stock camera allocator: '+source)
        if source.startswith('/bin/'):
            found.chmod(0o755)
        pending.append(found)
    for name in ('powercontable.xml','powerscntbl.xml','power_app_cfg.xml'):
        if not dump(VENDOR,'/etc/'+name,RT/'vendor/etc'/name):raise RuntimeError('Missing stock power table: '+name)
    # MTK's module factories use dlopen rather than ELF NEEDED. Preserve their
    # camera implementations; only the open Camera process will load them.
    listing=command(VENDOR,'ls -p /lib')
    for name in re.findall(r'/((?:lib(?:cam|mtkcam|featureio)[^/]+|[^/]+_tuning)\.so)/',listing):
        found=dump(VENDOR,'/lib/'+name,RT/'vendor/lib'/name)
        if not found:raise RuntimeError('Missing camera module: '+name)
        pending.append(found)
    visited=set()
    while pending:
        library=pending.pop()
        names=re.findall(r'\(NEEDED\).*?\[(.*?)\]',subprocess.check_output(['readelf','-d',str(library)],text=True))
        for name in names:
            if name in visited:continue
            visited.add(name)
            choices=[RT/d/name for d in ('vendor/lib','apex/com.android.vndk.current/lib','system/lib','apex/com.android.runtime/lib/bionic')]
            found=next((p for p in choices if p.is_file() and p.stat().st_size),None)
            if not found:
                for image,source,target in ((VENDOR,'/lib/'+name,RT/'vendor/lib'/name),
                        (SYSTEM,'/system/lib/'+name,RT/'system/lib'/name),
                        (SYSTEM,'/system/apex/com.android.vndk.current/lib/'+name,RT/'apex/com.android.vndk.current/lib'/name),
                        (SYSTEM,'/system/system_ext/lib/'+name,RT/'system/lib'/name),
                        (SYSTEM,'/system/apex/com.android.art.release/lib/'+name,RT/'system/lib'/name)):
                    found=dump(image,source,target)
                    if found:break
            if not found:raise RuntimeError('Missing camera dependency: '+name)
            pending.append(found)
    print(f'Camera provider and {len(visited)} dependencies checked')


if __name__=='__main__':extract()
