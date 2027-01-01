#!/usr/bin/env python3
"""Synthetic-only inputs for UI previews; never reads device data."""
from pathlib import Path
import shutil
import hashlib
import sys
import os
import time
from PIL import Image, ImageDraw, ImageOps

root=Path(sys.argv[1]).resolve(); repo=Path(__file__).resolve().parents[1]
mock=root/'mock';shutil.copytree(repo/'build/gui/mock',mock)
files=root/'files';files.mkdir();(root/'mounts').touch();(root/'events').touch()
names=['Alex Rivera','Morgan Chen','Casey Patel','Jamie Taylor','Robin Ellis','Sam Brooks','Drew Parker','Jordan Lee']
lines=['FLIPCONTACTS 1','N 9']
for i,name in enumerate(names):lines.append(f'C {i+1}\t{int(i==0)}\t{name}\t\t\tm:+15550100{100+i:03d}')
(root/'contacts').write_text('\n'.join(lines)+'\n')
cards=[]
for i in range(120):
    name=names[i] if i<len(names) else f'Example contact {i+1:03d}'
    cards.append(f'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:{name}\r\nTEL;TYPE=CELL:+15550100{100+i:03d}\r\nEND:VCARD\r\n')
(files/'Android-contacts.vcf').write_text(''.join(cards),newline='')
(files/'Notes.txt').write_text('Saturday\n\nMarket at 10\nLunch at noon\n')
(files/'Sample.bin').write_bytes(b'\0synthetic unknown format')
(files/'Voice_note_2026-11-16_10.24.00.m4a').write_bytes(b'\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00')   # sorts last
picture=Image.new('RGBA',(640,640),'#1d2430'); draw=ImageDraw.Draw(picture)
draw.ellipse((160,70,480,390),fill='#88b4ff');draw.polygon([(0,640),(250,290),(475,640)],fill='#3e597c')
draw.polygon([(240,640),(500,340),(640,640)],fill='#aeb6c2');picture.save(root/'sample.png')
(root/'image.bgra').write_bytes(picture.tobytes('raw','BGRA'))
shutil.copy(root/'sample.png',files/'Photo.png')
camera=ImageOps.fit(picture,(240,320));(root/'camera.bgra').write_bytes(camera.tobytes('raw','BGRA'))
camera_photo=root/'Photo_20261116_152400Z_000000001.jpg';camera.convert('RGB').save(camera_photo)
gallery=Image.new('RGBA',(640,640),'black');gallery.paste(camera.resize((480,640)),(80,0));(root/'camera-view.bgra').write_bytes(gallery.tobytes('raw','BGRA'))
(root/'voice.m4a').write_bytes(b'\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00')
def put(name,value): (mock/name).write_text(value)
with (mock/'flip-settings-info').open('a') as stream:
    stream.write('storage_used\t2.4 GB\nstorage_total\t6.0 GB\napn_default\tinternet\napn_ims\tims\napn_mms\tmms\n')

# Hotspot (Settings > Network > Hotspot): synthetic flip-hotspot status variants and the Network page while it is on.
hotspot=(mock/'flip-hotspot.status').read_text()
put('hotspot.off',hotspot)
put('hotspot.on',hotspot.replace('state\toff','state\ton').replace('devices\t0\n','devices\t2\ndevice\t02:00:00:00:00:01\t192.168.43.12\tLaptop\ndevice\t02:00:00:00:00:02\t192.168.43.13\t\n'))
put('hotspot.on-empty',hotspot.replace('state\toff','state\ton'))
put('hotspot.open',hotspot.replace('security\twpa2','security\topen').replace('password\tFw7kQ2pz','password\t'))
put('hotspot.refused',hotspot.replace('reason\t-','reason\tno-data'))
put('hotspot.no-internet',hotspot.replace('reason\t-','reason\tno-internet'))
put('hotspot.idle',hotspot.replace('reason\t-','reason\tidle'))
# Message tones (Settings > Notifications > Message tone): the stock notification names, synthetic silent audio.
import wave as _wave
_tones = root / 'tones' / 'notifications'; _tones.mkdir(parents=True, exist_ok=True)
for _name in ('Arcade', 'Bells', 'Code', 'Complete', 'Echoed', 'Gemi', 'Guitar', 'Microtri', 'Paint', 'Pop', 'Popup',
              'Success', 'Wrinkle'):
    with _wave.open(str(_tones / (_name + '.wav')), 'wb') as _w:
        _w.setnchannels(1); _w.setsampwidth(2); _w.setframerate(48000); _w.writeframes(b'\0\0' * 4800)
info=(mock/'flip-settings-info').read_text()
put('settings-info.hotspot-on',info.replace('wifi_ssid\tHomeNet','wifi_ssid\t').replace('wifi_enabled\t1','wifi_enabled\t0').replace('hotspot_on\t0','hotspot_on\t1'))
# the kinds as the backend's scan names them: a pass-phrase network joined, one new, an open one, one saved, and
# one this phone cannot join (WPA3 only)
put('flip-wifi.scan','-42\t486f6d654e6574\tpsk\tsaved\tconnected\tHomeNet\n-58\t43616665204775657374\tpsk\tnew\t-\tCafe Guest\n-71\t5061726b2046726565\topen\tnew\t-\tPark Free\n-80\t5361766564204e6574\tpsk-sae\tsaved\t-\tSaved Net\n-84\t4c61622057504133\tsae\tnew\t-\tLab WPA3\n')
mid='1'*32;thread='a'*64;second='2'*32;third='3'*32
# field 2 is the thread's last arrival: Delete thread removes up to it (flip-message delete-thread)
put('flip-message.threads-ui',f'{thread}\t{mid}\tUnread\t10:24 AM\t+15550100100\tPhoto from our walk\n')
put('flip-message.delete-thread','DELETED\n');put('flip-message.read-all','0\n')
put('flip-message.thread-ui',f'{second}\toutgoing\tDelivered\t10:20 AM\t+15550100100\tSee you at the park.\n{mid}\tincoming\tRead\t10:24 AM\t+15550100100\tPhoto from our walk\n')
if os.environ.get('FLIPUI_TEXT_THREAD')!='1':
    with (mock/'flip-message.thread-ui').open('a') as stream:stream.write(f'{mid}\tpart\timage/png\tPhoto.png\t{root}/sample.png\t\n')
put('flip-message.show-ui',f'{mid}\tincoming\tRead\tNov 16, 10:24 AM\t+15550100100\tPhoto from our walk\n{mid}\tmeta\tmms\t2\t0\t\n')
put('flip-message.parts-ui',f'0\timage/png\t1024\tPhoto.png\t{root}/sample.png\t\n1\taudio/mp4\t2048\tVoice note 2026-11-16 10.24.00.m4a\t{root}/voice.m4a\t\n')
put('flip-message.draft-ui',f'new\t+15550100100\tSee you soon.\t\t\t\nattachment\t{root}/sample.png\t\t\t\t\n')
put('flip-message.notifications-ui',f'{thread}\t{mid}\t1\t10:24 AM\t+15550100100\tPhoto from our walk\t{int(time.mktime(time.localtime()[:3]+(10,24,0,0,0,-1)))}\n')  # raw: the same 10:24 AM
put('flip-message.notifications-dismiss','')
put('flip-message.unread-count','1\n');put('flip-call-log.count','1\n')
put('flip-call-log.list-ui',f'{mid}\tincoming\tMissed\t10:18 AM\t+15550100100\t\n{second}\toutgoing\tAnswered\tYesterday\t+15550100101\t125\n{third}\tincoming\tReceived\tNov 16\t+15550100199\t\n')
put('flip-call-log.missed-ui',f'{mid}\tincoming\tMissed\t10:18 AM\t+15550100100\t\n')
put('flip-call-log.missed-newest',f'1\t{mid}\t{int(time.mktime(time.localtime()[:3]+(10,18,0,0,0,-1)))}\t+15550100100\n')  # the same call, raw start
put('flip-contacts.preview','120 cards: 112 new, 8 already saved\n')
put('flip-media.prepare',f'image/png\t{root}/image.bgra\t\t0\t\t\n')
put('flip-media.record',f'{root}/voice.m4a\taudio/mp4\t0\tVoice note\t\t8000\n')
put('flip-media.prepare.Voice_note_2026-11-16_10.24.00.m4a',f'audio/mp4\t\t{root}/voice.wav\t12000\t\t\n')   # Files: a voice note
put('flip-media.prepare-audio',f'audio/mp4\t\t{root}/voice.wav\t12000\t\t\n')
put('flip-audio-native','OK\n')
put('flip-alert.snapshot-ui','0\n')
warning='3'*64
row=f'{warning}\tcmas_alert_extreme\tExtreme alert\tNov 16, 10:24 AM\t1\tTest warning. Heavy rain is expected this afternoon. Avoid flooded roads and move to higher ground.\\n\\nThis is a synthetic preview.\n'
put('flip-alert.show-ui',row)
put('flip-alert.list-ui',row)
put('flip-alert.snapshot-demo','1\n'+row)
put('flip-alert.read','')
put('flip-alert.read-all','')
put('flip-alert.apply','')
put('flip-media.list.roots',f'{files}\tdirectory\t0\tPhone storage\t\t\n')
put('flip-media.list.files',f'{root}/sample.png\timage/png\t1024\tPhoto.png\t\t\n')

# Distinct synthetic photos for a real thumbnail grid and keypad/paging tests.
photos=root/'gallery';photos.mkdir();token='9'*32
template=root/'thumb-template'/token;template.mkdir(parents=True)
(root/'cache').mkdir();records=[];thumbs=[]
palettes=[('#1d2430','#88b4ff','#3e597c','#aeb6c2'),('#f4d6aa','#e99067','#b87766','#714f69'),
          ('#d8e8de','#f1cf83','#759981','#375f65'),('#c7deee','#ffe3a2','#5b8ca8','#39546b')]
for i in range(60):
    if not i:photo=camera.copy().convert('RGB')
    else:
        sky,sun,back,front=palettes[i%len(palettes)];photo=Image.new('RGB',(240,320),sky);art=ImageDraw.Draw(photo)
        art.ellipse((45+i%4*12,30,135+i%4*12,120),fill=sun)
        art.polygon([(0,320),(50+i%5*20,115),(240,320)],fill=back)
        art.polygon([(60,320),(200-i%3*15,180),(240,320)],fill=front)
    name=f'Photo_202611{16-i//9:02d}_1524{59-i%60:02d}Z_{i+1:09d}.jpg'
    path=photos/name;photo.save(path)
    key=hashlib.sha256(str(path).encode()).hexdigest()[:32];basename=f'thumb-{key}.bgra'
    (template/basename).write_bytes(ImageOps.fit(photo,(70,70)).convert('RGBA').tobytes('raw','BGRA'))
    records.append(f'{path}\timage/jpeg\t{path.stat().st_size}\t{name}\t\t\n')
    thumbs.append(f'{path}\t{root}/cache/{token}/{basename}\t0\t\t\t\n')
for i,record in enumerate(records):
    path=Path(record.split('\t')[0]);decoded=root/f'gallery-view-{i}.bgra'
    with Image.open(path) as photo:
        fitted=ImageOps.contain(photo.convert('RGBA'),(640,640));canvas=Image.new('RGBA',(640,640),'black')
        canvas.paste(fitted,((640-fitted.width)//2,(640-fitted.height)//2));decoded.write_bytes(canvas.tobytes('raw','BGRA'))
    put(f'flip-media.prepare.{path.name}',f'image/jpeg\t{decoded}\t\t0\t\t\n')
    previous=records[i-1].split('\t')[0] if i else '';following=records[i+1].split('\t')[0] if i+1<len(records) else ''
    put(f'flip-media.neighbors.{path.name}',f'{path}\tneighbors\t{i+1}\t{len(records)}\t{previous}\t{following}\n')
put('flip-media.neighbors.Photo.png',f'{files}/Photo.png\tneighbors\t1\t1\t\t\n')
put('flip-media.gallery-demo','\tmeta\t0\t0\t12\t\n'+''.join(records[:12]))
put('flip-media.list.gallery',(mock/'flip-media.gallery-demo').read_text())
put('flip-media.gallery-page-0','\tmeta\t1\t0\t60\t\n'+''.join(records[:48]))
put('flip-media.paths','\tmeta\t0\t0\t60\t\n'+''.join(records))          # Select all: every photo of the folder
put('flip-media.gallery-page-48','\tmeta\t0\t48\t60\t\n'+''.join(records[48:]))
put('flip-media.thumbnails',''.join(thumbs))
# Favourites: three of the photos, newest first; flip-media's list of them (FLIP_MEDIA_ROOT/.favourites).
favourites=[records[1],records[4],records[7]]
put('flip-media.favourites',f'\tmeta\t0\t0\t{len(favourites)}\t\n'+''.join(favourites))
(root/'media').mkdir(mode=0o700)
(root/'media'/'.favourites').write_text(''.join(os.path.realpath(r.split('\t')[0])+'\n' for r in favourites))
shutil.copytree(template,root/'cache'/token)

# The shared inline-photo component uses the same bounded thumbnail worker at140px.
inline_name='thumb-'+('8'*32)+'.bgra'
inline_thumb=ImageOps.fit(picture,(140,140)).convert('RGBA').tobytes('raw','BGRA')
(template/inline_name).write_bytes(inline_thumb);(root/'cache'/token/inline_name).write_bytes(inline_thumb)
with (mock/'flip-media.thumbnails').open('a') as stream:stream.write(f'{root}/sample.png\t{root}/cache/{token}/{inline_name}\t0\t\t\t\n')
# Files shows a photo in its row (40 px), from the same worker and cache.
row_name='thumb-'+('9'*32)+'.bgra'
row_thumb=ImageOps.fit(picture,(40,40)).convert('RGBA').tobytes('raw','BGRA')
(template/row_name).write_bytes(row_thumb);(root/'cache'/token/row_name).write_bytes(row_thumb)
with (mock/'flip-media.thumbnails').open('a') as stream:stream.write(f'{files}/Photo.png\t{root}/cache/{token}/{row_name}\t0\t\t\t\n')

# The E-Label's two pictograms (FLIP_REGULATORY): synthetic stand-ins drawn here, a triangle and a crossed box, never
# stock's pictures (only the phone's own build extracts those: tools/extract-regulatory.py). Black on clear, as stock's.
marks=root/'regulatory';marks.mkdir()
for name in ('audio_warning','trash_can'):
    mark=Image.new('RGBA',(48,48),(0,0,0,0));art=ImageDraw.Draw(mark);ink=(0,0,0,255)
    if name=='audio_warning':art.polygon([(24,3),(45,43),(3,43)],outline=ink,width=3);art.ellipse((19,23,29,33),fill=ink)
    else:art.rectangle((13,9,35,39),outline=ink,width=3);art.line((5,5,43,43),fill=ink,width=3);art.line((43,5,5,43),fill=ink,width=3)
    (marks/f'{name}.bgra').write_bytes(mark.tobytes('raw','BGRA'))

# Legal info (FLIP_LEGAL_DOCS, Debian's /usr/share/doc form): this system's own entry and package-like entries with
# synthetic copyright texts (no authors, no addresses), enough of them for a second page of rows (40 a page); and a
# tree whose only entry is made unreadable by the capture that needs it (a file of mode 0 here would stop every
# suite that copies these fixtures). Never the build's own NOTICE or Debian's real files: those name people.
legal=root/'legal';packages=('adduser apt base-files base-passwd bash bluez bsdutils busybox ca-certificates coreutils dash dbus '
 'debconf debianutils diffutils dpkg e2fsprogs findutils gcc-14-base grep gzip hostapd hostname init-system-helpers iproute2 '
 'iw kmod less libc6 libvterm0 locales login lvgl mount nano ncurses-base openssh-client passwd perl-base procps python3 sed '
 'sysvinit-core tar tzdata util-linux wpasupplicant zlib1g').split()
def licence(directory,name,text):
    (directory/name).mkdir(parents=True);(directory/name/'copyright').write_text(text)
licence(legal,'flipian','Flipian (Debian for Flip Phones) on the Vortex V3\n\nCopyright (c) 2026 the flipian authors\n\nThis program is '
        'free software: you can redistribute it and/or modify it under the terms of the GNU General Public License, version 3.\n\nMaterial from others keeps its own licence. This file lists it.\n\n\n1. Third-party material\n'
        '-----------------------\n\nexample/library/\n    Example library 1.0, under the example licence below.\n')
for name in packages:
    licence(legal,name,f'Format: machine-readable copyright, version 1.0\nUpstream-Name: {name}\n\nFiles: *\n'
            f'Copyright: 2026 the {name} authors\nLicense: GPL-2+\n\nLicense: GPL-2+\n This program is free software; you can '
            'redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free '
            'Software Foundation; either version 2 of the License, or (at your option) any later version.\n .\n On Debian '
            'systems, the complete text of the GNU General Public License version 2 can be found in '
            '/usr/share/common-licenses/GPL-2.\n')
(legal/'README').write_text('not a package\n');(legal/'no-copyright').mkdir()          # neither is listed
licence(root/'legal-unreadable','flipian','synthetic\n')
