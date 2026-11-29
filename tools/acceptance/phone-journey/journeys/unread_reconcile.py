#!/usr/bin/env python3
"""Private opt-in real-phone prototype. Import/tests never access phone/network. Lead executes only --run."""
import argparse,hashlib,json,os,pathlib,re,stat,subprocess,sys,tempfile,time
ROOT=next(parent for parent in pathlib.Path(__file__).resolve().parents if (parent/'tools/acceptance/phone-journey/journey.py').is_file())
sys.path.insert(0,str(ROOT/'tools/acceptance/phone-journey'))
import journey as j
from journeys import sms_power_cut as owned
from PIL import Image

PLAN=('Admit main root, idle calls, valid store, canonical unread0, actual Notifications empty and no Receiving rows.',
      'Silence using Phone.silent; send uniquely tagged incoming texts once via existing far-end.',
      'Prove exact body/new ID; compare every baseline message field and reject unrelated new IDs at every boundary.',
      'Dismiss only the exact test ID, not Clear all; actual empty Notifications and cover unread1.',
      'Read and individually Delete the exact owned item through UI; preserve older same-thread rows.',
      'CLI-delete another exact owned ID, reopen Notifications and prove cover0; immediate Home during refresh attempt.',
      'On ambiguity/failure retain data; cleanup only exact owned IDs, restore quiet preferences and open lid.')

def fail(message):raise j.JourneyError(message)
def record(phone,event,**data):
 # New immutable host receipt before each irreversible action; no subscriber number or real body is stored.
 fd,path=tempfile.mkstemp(prefix='unread-'+event+'-',suffix='.json',dir=phone.folder)
 try:
  with os.fdopen(fd,'w') as out:
   json.dump({'event':event,**data},out,sort_keys=True);out.write('\n');out.flush();os.fsync(out.fileno())
  directory=os.open(phone.folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  try:os.fsync(directory)
  finally:os.close(directory)
 except BaseException:raise j.JourneyError('host ownership receipt was not confirmed; no further send/delete admitted') from None
 return path
def unread(phone):
 value=phone.ssh('flip-message unread-count')
 if not re.fullmatch(r'(0|[1-9][0-9]{0,4})\n',value):fail('canonical unread reply was unavailable or malformed')
 return int(value)
def message_snapshot(phone):
 # One SQLite statement is one actual read snapshot. Derive membership, body matches and all fingerprints together.
 rows=owned.rows(phone,'SELECT * FROM messages ORDER BY id')
 return rows,{row[0]:hashlib.sha256(json.dumps(row,ensure_ascii=True,separators=(',',':')).encode()).hexdigest() for row in rows}
def full_rows(phone):
 return message_snapshot(phone)[1]
class Owner:
 @classmethod
 def checkpoint(cls,phone,before,mine):
  owner=cls.__new__(cls);owner.phone=phone;owner.before=before.copy();owner.mine=mine.copy();owner.gone=set();return owner
 def __init__(self,phone):
  self.phone=phone;self.before=full_rows(phone);self.mine={};self.gone=set();record(phone,'baseline',fingerprints=self.before)
 def guard(self):
  now=full_rows(self.phone)
  if any(now.get(i)!=digest for i,digest in self.before.items()):fail('a preexisting message changed or disappeared; test data retained')
  if set(now)-set(self.before)-set(self.mine):fail('an unrelated message arrived; test data retained')
  if (set(self.mine)-self.gone)-set(now):fail('an owned message disappeared unexpectedly; test data retained')
  return now
 def recognize(self,text):
  found=owned.rows(self.phone,'SELECT id,direction,body,kind FROM messages WHERE body=?',text)
  if len(found)!=1:fail('synthetic body did not identify exactly one message; nothing removed')
  identity,direction,body,kind=found[0]
  if identity in self.before or identity in self.mine or direction!='incoming' or body!=text or kind!='message' or not re.fullmatch('[a-f0-9]{32,64}',identity):fail('incoming test identity could not be proven; nothing removed')
  self.mine[identity]=text;self.guard();record(self.phone,'owned',identity=identity,body=text);return identity
 def exact(self,identity):
  self.guard()
  if identity not in self.mine or identity in self.gone:fail('requested message is not a live owned test item')
  owned.check_own(self.phone,{identity:self.mine[identity]})
 def deleted(self,identity):
  self.gone.add(identity)
  if identity in self.guard():fail('owned message remains after Delete')
  owned.check_own(self.phone,{identity:self.mine[identity]},cleared=True);record(self.phone,'deleted',identity=identity)
 def cleanup(self):
  self.guard();live={i:text for i,text in self.mine.items() if i not in self.gone}
  if live:owned.remove_own(self.phone,live);self.gone.update(live)
  self.guard()

def idle(phone):
 if owned.call_state(phone)!='IDLE':fail('radio is not proven idle; no send/delete admitted')
def admit(phone):
 if phone.ssh('cat /run/flip-root').strip()!='main':fail('phone is not on the main root')
 idle(phone)
 if owned.query(phone,'PRAGMA integrity_check')!='ok':fail('message store integrity check failed')
 if unread(phone)!=0:fail('baseline has unread messages; no send/delete admitted')
 if int(owned.query(phone,"SELECT count(*) FROM messages WHERE status='Receiving'")):fail('multipart receipt is in progress; no send/delete admitted')
 if phone.ssh('flip-message notifications-ui'):fail('message notifications already exist; no send/delete admitted')
 phone.home();phone.keys(f'{j.LEFT_SOFT}:1000');phone.expect('Notifications','No notifications');phone.home()
 return Owner(phone)

def wait_count(phone,want,seconds=20):
 deadline=time.monotonic()+seconds
 while unread(phone)!=want:
  if time.monotonic()>deadline:fail('backend unread total did not reach the expected test count')
  time.sleep(.5)

def receive(phone,owner):
 owner.guard();idle(phone);text='journey '+j.words(3)
 if owned.rows(phone,'SELECT id FROM messages WHERE body=?',text):fail('fresh test body already exists')
 record(phone,'send-intent',body=text)
 j.far_end('send-text',text) # once only; no unknown-outcome replay
 deadline=time.monotonic()+120
 while True:
  rows,now=message_snapshot(phone)
  found=[row for row in rows if row[4]==text]
  if set(now)-set(owner.before)-set(owner.mine)-{row[0] for row in found}:fail('unrelated incoming ID while awaiting text; data retained')
  if found:break
  if time.monotonic()>deadline:fail('test text did not arrive; no resend and no cleanup of unknown IDs')
  # The next poll observes later commits. Never combine body absence from one snapshot with IDs from another.
  if any(now.get(i)!=v for i,v in owner.before.items()):fail('baseline changed while awaiting text; data retained')
  time.sleep(1)
 identity=owner.recognize(text);wait_count(phone,1);return identity

def open_notices(phone,owner):
 owner.guard();idle(phone);phone.home();phone.keys(f'{j.LEFT_SOFT}:1200');phone.expect('Notifications','No notifications');owner.guard()

# build/gui/shell.c STATUS_H18; the excluded strip contains status-only fields, never page content.
STATUS_STRIP_H=18
MAIN_FRAME=(240,320)
def empty_notifications_frame(image):
 if image.size!=MAIN_FRAME:return False
 # Cover every pixel below status; exact title/body/footer OCR, not a union of noisy partial passes.
 regions=[(18,40,7,'notifications'),(40,290,6,'no notifications'),(290,320,7,'back')]
 with tempfile.TemporaryDirectory(prefix='unread-privacy-') as temporary:
  for index,(top,bottom,mode,expected) in enumerate(regions):
   crop=image.crop((0,top,240,bottom)).convert('L')
   if j.page_shade(crop)<110:crop=crop.point(lambda value:255-value)
   path=pathlib.Path(temporary)/(str(index)+'.png');crop.resize((720,(bottom-top)*3)).save(path)
   result=subprocess.run(['tesseract',str(path),'-','--psm',str(mode)],capture_output=True,text=True,check=True)
   if j.normal(result.stdout)!=expected:return False
 return True
def safe_empty_publish(phone,owner,label,caption):
 owner.guard()
 if not phone.publishing:return
 image=phone.screen()
 if not empty_notifications_frame(image):fail('empty Notifications image is not proven safe to publish; private frame retained')
 owner.guard();phone.publish(label,caption)

def cover(phone):
 info=phone.ssh('/usr/local/bin/fbkeys info /dev/fb1').strip();raw=phone.folder/'unread-cover.raw';png=phone.folder/'unread-cover.png'
 raw.write_bytes(phone.ssh('cat /dev/fb1',binary=True))
 subprocess.run([sys.executable,str(j.TOOLS/'fb2png.py'),str(raw),str(png),info],capture_output=True,check=True);raw.unlink();return Image.open(png).convert('RGB')
def counter_line(image):
 # Clock/date use their own blue line. Counter line, when present, is the second separate blue row group.
 mask=Image.new('L',image.size,255);pixels=image.load();out=mask.load()
 for y in range(image.height):
  for x in range(image.width):
   r,g,b=pixels[x,y]
   if b>80 and b>r+25 and b>g+20:out[x,y]=0
 rows=[any(out[x,y]==0 for x in range(image.width)) for y in range(image.height)];groups=[];start=None;last=None
 for y,on in enumerate(rows+[False]*4):
  if on and start is None:start=y
  if on:last=y
  elif start is not None and y-last>3:groups.append((start,last+1));start=None
 if len(groups)==1:return None
 if len(groups)!=2:fail('cover is not a proven idle clock with optional counter; nothing published')
 top,bottom=groups[1];return mask.crop((0,max(0,top-3),128,min(128,bottom+3)))
def read_counter(image,folder):
 line=counter_line(image)
 if line is None:return 0
 # The fixed128px outer font draws one12x9 envelope, then digits. Strip that glyph before OCR: including it
 # loses lone1 and can turn the legacy CALL0+SMS4 row into704. Unexpected glyph/extra field fails closed.
 runs=[];start=None
 for x in range(line.width+1):
  ink=x<line.width and any(line.getpixel((x,y))==0 for y in range(line.height))
  if ink and start is None:start=x
  if not ink and start is not None:runs.append((start,x));start=None
 if not 2<=len(runs)<=6:fail('cover is not one envelope and a bounded counter')
 glyph=line.crop((runs[0][0],0,runs[0][1],line.height));bounds=glyph.point(lambda value:255-value).getbbox()
 glyph=glyph.crop(bounds)
 if glyph.size!=(12,9) or any(glyph.getpixel((x,y))!=0 for x in range(12) for y in (0,8)):
  fail('cover counter envelope was not established')
 if any(right-left>8 for left,right in runs[1:]) or any(runs[i][0]-runs[i-1][1]>5 for i in range(1,len(runs))):
  fail('cover counter contains extra or malformed fields')
 line=line.crop((max(0,runs[1][0]-3),0,min(line.width,runs[-1][1]+3),line.height))
 path=folder/'counter-ocr.png';line.resize((line.width*5,line.height*5)).save(path)
 for mode in ['7','13']:
  answer=subprocess.run(['tesseract',str(path),'-','--psm',mode,'-c','tessedit_char_whitelist=0123456789'],capture_output=True,text=True,check=True).stdout.strip()
  if re.fullmatch('[1-9][0-9]{0,4}',answer):return int(answer) # admitted missed-call0; only the nonzero SMS field is drawn
 fail('cover counter digits could not be read exactly; inspect private capture')
def check_cover(phone,owner,want,label):
 owner.guard();idle(phone);phone.lid(True,1.2)
 try:
  image=cover(phone)
  text=j.read(image);words=set(re.findall(r'[a-z]+',text.lower()))
  if not words.intersection(set('mon tue wed thu fri sat sun'.split())) or not words.intersection(set('jan feb mar apr may jun jul aug sep oct nov dec'.split())):fail('cover did not show a plain idle clock/date; count not established')
  if read_counter(image,phone.folder)!=want:fail('outer unread total differs from expected backend test count')
  if unread(phone)!=want:fail('canonical unread changed during cover observation')
  owner.guard();phone.steps.append(f'cover and canonical backend both show unread{want}')
  # Publishing is separately fail-closed: this must read as a plain clock, never a caller/message card.
  allowed=set('am pm mon tue wed thu fri sat sun jan feb mar apr may jun jul aug sep oct nov dec'.split())
  if phone.publishing and (any(len(w)>1 and w not in allowed for w in words) or re.search(r'[0-9]{7}',text) or not words.intersection(set('mon tue wed thu fri sat sun'.split()))):fail('cover is not proven safe to publish; private image retained')
  phone.last=phone.folder/(label+'-outer.png');image.save(phone.last);phone.publish(label+'-outer','Unread count on the idle outer display')
 finally:phone.lid(False,1)

def open_owned(phone,owner,identity,home_early=False):
 owner.exact(identity);idle(phone);text=owner.mine[identity];phone.home();phone.keys(f'{phone.MESSAGES_KEY}:1200');phone.expect('Messages',text);phone.expect_focus(text)
 if home_early:
  # Timed user interaction only: this does not prove an in-flight callback without independent job observation.
  phone.burst(j.OK,1,.03);idle(phone);phone.burst(j.END,1,.03);phone.steps.append('Home immediately after opening a thread; actual pending callback timing is unproven')
 else:
  phone.keys(f'{j.OK}:1200');phone.expect(text);phone.expect_focus(text)
 wait_count(phone,0);owner.guard()

def ui_delete(phone,owner,identity):
 open_owned(phone,owner,identity)
 phone.keys(f'{j.LEFT_SOFT}:1200');phone.expect('Options');phone.focus_option('Delete',unless=('all','conversation'))
 phone.keys(f'{j.OK}:700');phone.expect('Delete message?',owner.mine[identity],'Cancel');owner.exact(identity);idle(phone)
 phone.keys(f'{j.LEFT_SOFT}:1200');deadline=time.monotonic()+20
 while owned.rows(phone,'SELECT id FROM messages WHERE id=?',identity):
  if time.monotonic()>deadline:fail('UI Delete did not remove the exact owned message')
  time.sleep(.5)
 owner.deleted(identity);wait_count(phone,0);idle(phone);phone.home()

def receipt_json(data):
 def unique(items):
  out={}
  for key,value in items:
   if key in out:fail('resume receipt contains duplicate fields')
   out[key]=value
  return out
 try:return json.loads(data,object_pairs_hook=unique)
 except (ValueError,UnicodeError):fail('resume receipt is malformed')

def read_resume(folder,baseline_sha,owned_sha=None,*,intent_sha=None):
 if (owned_sha is None)==(intent_sha is None):fail('exactly one owned or intent receipt binding is required')
 intent_mode=intent_sha is not None
 if not all(isinstance(x,str) and re.fullmatch('[a-f0-9]{64}',x) for x in (baseline_sha,intent_sha if intent_mode else owned_sha)):fail('resume receipt hashes are required')
 folder=pathlib.Path(folder)
 if not folder.is_absolute() or folder.resolve()!=folder or folder.parent!=pathlib.Path(tempfile.gettempdir()) or not re.fullmatch('phone-journey-[A-Za-z0-9_]+',folder.name):fail('resume folder is not an original canonical private journey')
 descriptor=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
 try:
  info=os.fstat(descriptor)
  if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:fail('resume folder is not private and owned')
  names=[name for name in os.listdir(descriptor) if name.startswith('unread-') and name.endswith('.json')]
  expected={event:[name for name in names if re.fullmatch('unread-'+event+'-[A-Za-z0-9_]+.json',name)] for event in (['baseline','send-intent'] if intent_mode else ['baseline','owned','send-intent'])}
  if any(len(found)!=1 for found in expected.values()) or set(names)!={found[0] for found in expected.values()}:fail('resume is not the one-send one-owned-item checkpoint')
  values={};hashes={}
  for event,found in expected.items():
   fd=os.open(found[0],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=descriptor)
   try:
    before=os.fstat(fd)
    if not stat.S_ISREG(before.st_mode) or before.st_uid!=os.geteuid() or stat.S_IMODE(before.st_mode)!=0o600 or before.st_nlink!=1 or not 0<before.st_size<=4*1024*1024:fail('resume receipt is not a bounded private regular file')
    data=bytearray()
    while len(data)<=before.st_size:
     chunk=os.read(fd,min(65536,before.st_size+1-len(data)))
     if not chunk:break
     data.extend(chunk)
    after=os.fstat(fd)
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) or len(data)!=before.st_size:fail('resume receipt changed during read')
   finally:os.close(fd)
   hashes[event]=hashlib.sha256(data).hexdigest();values[event]=receipt_json(data)
  if hashes['baseline']!=baseline_sha or hashes['send-intent' if intent_mode else 'owned']!=(intent_sha if intent_mode else owned_sha):fail('resume receipt binding differs from the approved checkpoint')
  base,intent=values['baseline'],values['send-intent'];own=values.get('owned')
  if not isinstance(base,dict) or set(base)!={'event','fingerprints'} or base['event']!='baseline' or not isinstance(base['fingerprints'],dict):fail('resume baseline has an invalid schema')
  if not all(re.fullmatch('[a-f0-9]{32}|[a-f0-9]{64}',key) and isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value) for key,value in base['fingerprints'].items()):fail('resume baseline fingerprints are invalid')
  if not isinstance(intent,dict) or set(intent)!={'event','body'} or intent['event']!='send-intent':fail('resume send intent has an invalid schema')
  body=intent['body']
  if not isinstance(body,str) or len(body.split(' '))!=4 or body.split(' ')[0]!='journey' or any(word not in j.WORDS for word in body.split(' ')[1:]):fail('resume body is not the exact synthetic send intent')
  result=dict(before=base['fingerprints'],body=body,hashes=hashes,folder=str(folder),folder_identity=[info.st_dev,info.st_ino],mode='received-intent' if intent_mode else 'owned')
  if intent_mode:return result  # No historical ID/ownership was recorded; live prospective proof is still required.
  if not isinstance(own,dict) or set(own)!={'event','identity','body'} or own['event']!='owned' or own['body']!=body:fail('resume ownership has an invalid schema')
  identity=own['identity']
  if not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{32}|[a-f0-9]{64}',identity) or identity in base['fingerprints']:fail('resume ID was not newly owned')
  result['identity']=identity;return result
 finally:os.close(descriptor)

def resume_admit(phone,resume,*,already_read=False):
 # No new baseline, send, dismissal or Delete. Original receipts prove identity, not the unrecorded original row time.
 if phone.ssh('cat /run/flip-root').strip()!='main':fail('phone is not on the main root')
 idle(phone)
 if owned.query(phone,'PRAGMA integrity_check')!='ok':fail('message store integrity check failed')
 if unread(phone)!=(0 if already_read else 1) or phone.ssh('flip-message notifications-ui'):fail('resume unread total or dismissal state differs from the checkpoint')
 rows,now=message_snapshot(phone)
 if any(now.get(identity)!=digest for identity,digest in resume['before'].items()) or set(now)!=set(resume['before'])|{resume['identity']}:fail('resume baseline or message membership changed; nothing removed')
 mine=[row for row in rows if row[0]==resume['identity']]
 # Current source schema is (id,direction,peer,created,body,status,kind); status is the unread field.
 if len(mine)!=1 or len(mine[0])!=7 or (mine[0][1],mine[0][4],mine[0][5],mine[0][6])!=('incoming',resume['body'],'Read' if already_read else 'Unread','message'):fail('resume current owned message differs; nothing removed')
 if any(row[5]=='Receiving' for row in rows):fail('multipart receipt is in progress; no send/delete admitted')
 owner=Owner.checkpoint(phone,resume['before'],{resume['identity']:resume['body']});owner.guard();owner.exact(resume['identity'])
 # A new append-only receipt: record() creates exclusively and fsyncs file+directory before returning.
 # Never overwrite, relabel or repair the failed run's original files.
 record(phone,'resume-admitted',source_folder=resume['folder'],source_folder_identity=resume['folder_identity'],receipt_hashes=resume['hashes'],identity=resume['identity'],current_owned_fingerprint=now[resume['identity']],baseline_fingerprints=owner.before,already_read=already_read)
 owner.guard();phone.steps.append('resume checkpoint admitted; original baseline exact, one current owned '+('read' if already_read else 'unread')+' item; original owned time was not recorded')
 return owner


def intent_admit(phone,resume):
 # A send intent is not historical ownership. Prove this current unique row before writing a new prospective receipt.
 if phone.ssh('cat /run/flip-root').strip()!='main':fail('phone is not on the main root')
 idle(phone)
 if owned.query(phone,'PRAGMA integrity_check')!='ok' or unread(phone)!=1:fail('intent recovery store or unread count is unavailable')
 notices=phone.ssh('flip-message notifications-ui')
 rows,now=message_snapshot(phone)
 if any(now.get(identity)!=digest for identity,digest in resume['before'].items()):fail('intent recovery baseline changed; no send/delete admitted')
 fresh=[row for row in rows if row[0] not in resume['before']]
 if len(fresh)!=1 or len(fresh[0])!=7 or any(row[5]=='Receiving' for row in rows):fail('intent recovery is not one current new message')
 row=fresh[0];identity=row[0]
 if not isinstance(identity,str) or not re.fullmatch('[a-f0-9]{32}|[a-f0-9]{64}',identity) or (row[1],row[4],row[5],row[6])!=('incoming',resume['body'],'Unread','message'):fail('intent recovery current message does not match the bound body')
 # Tracked flip-message notifications-ui emits seven escaped TSV fields:
 # thread,id,unread,display-time,peer,preview,int(received). This private recovery requires an ordinary numeric peer,
 # so its exact wire representation is unchanged by CLI escaping. Display time is bounded presentation, not identity.
 lines=notices.splitlines();fields=lines[0].split('\t') if len(lines)==1 else []
 index=owned.rows(phone,"SELECT c.thread,COALESCE((SELECT max(p.received) FROM raw_pdus p WHERE p.message=a.id),a.created) FROM messages a JOIN message_conversations c ON c.message=a.id WHERE a.id=?",identity)
 if not isinstance(row[2],str) or not re.fullmatch(r'\+?[0-9]{1,20}',row[2]) or len(index)!=1 or len(index[0])!=2 or not isinstance(index[0][0],str) or not re.fullmatch('[a-f0-9]{64}',index[0][0]) or not isinstance(index[0][1],(int,float)) or not 0<=index[0][1]<2**63 or len(fields)!=7 or fields[:3]!=[index[0][0],identity,'1'] or not fields[3] or len(fields[3])>64 or any(ord(character)<32 or ord(character)==127 for character in fields[3]) or fields[4:]!=[row[2],' '.join(resume['body'].split())[:90],str(int(index[0][1]))]:fail('intent recovery canonical notification differs; nothing dismissed')
 owner=Owner.checkpoint(phone,resume['before'],{})
 # No Owner.guard yet: the observed new ID is not claimed until recognize() validates it. First seal the current proof.
 record(phone,'intent-recovery-admitted',source_folder=resume['folder'],source_folder_identity=resume['folder_identity'],receipt_hashes=resume['hashes'],current_identity=identity,current_owned_fingerprint=now[identity],notification_fingerprint=hashlib.sha256(notices.encode()).hexdigest(),baseline_fingerprints=owner.before)
 recognized=owner.recognize(resume['body'])
 if recognized!=identity:fail('intended row changed during prospective recognition; no send/delete admitted')
 resume['identity']=identity;owner.exact(identity)
 phone.steps.append('prospective recovery proved one current new intended message; no historical owned receipt or time claimed')
 return owner


def run(phone,resume=None):
 if not j.far_end_ready():fail('far end unavailable; no handset changes made')
 intent_mode=resume is not None and resume.get('mode')=='received-intent'
 owner=intent_admit(phone,resume) if intent_mode else resume_admit(phone,resume) if resume is not None else admit(phone)
 try:
  with phone.silent():
   if resume is None:
    one=receive(phone,owner);owner.exact(one)
    # ID-bound backend dismissal cannot clear unrelated call/clock/WEA notifications.
    phone.ssh('flip-message notifications-dismiss '+one);owner.guard();wait_count(phone,1)
   else:
    one=resume['identity'];owner.exact(one)
    if intent_mode:
     phone.ssh('flip-message notifications-dismiss '+one);owner.guard();wait_count(phone,1)
     phone.steps.append('prospectively owned the previously received intended text and dismissed its exact ID once; no initial send')
    else:phone.steps.append('resumed the already dismissed exact owned text; no initial send or repeated dismissal')
   open_notices(phone,owner);safe_empty_publish(phone,owner,'unread-dismissed-not-read','No notifications; message remains unread')
   check_cover(phone,owner,1,'unread-dismissed-one')
   ui_delete(phone,owner,one);open_notices(phone,owner);check_cover(phone,owner,0,'unread-ui-delete-zero')
   two=receive(phone,owner);owner.exact(two)
   phone.ssh('flip-message notifications-dismiss '+two);open_notices(phone,owner);wait_count(phone,1);check_cover(phone,owner,1,'unread-before-cli')
   # Delete while UNREAD: this is the actual external1-to0 DB-8 reconciliation trigger, not an already-read item.
   owner.exact(two);idle(phone);owned.remove_own(phone,{two:owner.mine[two]});owner.deleted(two);wait_count(phone,0)
   open_notices(phone,owner);safe_empty_publish(phone,owner,'unread-cli-reconciled','Notifications reopened after exact unread test-message cleanup')
   check_cover(phone,owner,0,'unread-cli-zero')
   three=receive(phone,owner);open_owned(phone,owner,three,home_early=True);owner.exact(three)
   owned.remove_own(phone,{three:owner.mine[three]});owner.deleted(three);open_notices(phone,owner);check_cover(phone,owner,0,'unread-home-zero');owner.cleanup()
 except BaseException:
  # Preserve ambiguous evidence/data; the lead can inspect the private receipt. No broad finally deletion.
  phone.steps.append('stopped: synthetic messages retained unless their exact deletion was already confirmed')
  raise
 finally:phone.lid(False,.5)
 owner.guard();phone.steps.append('all baseline message fields unchanged; only exact owned IDs removed; no unrelated arrivals')
 attempts=list(phone.folder.glob('unread-send-intent-*.json'));expected=2 if resume is not None else 3
 if len(attempts)!=expected:fail('new send-intent count differs from this explicit journey mode')
 record(phone,'completed',resumed=resume is not None,new_send_intents=expected,owned_items=len(owner.mine),baseline_rows=len(owner.before))

def recover_read(phone,resume):
 # Explicit recovery after the focus-reader refusal. No send or implicit mark-unread operation.
 owner=resume_admit(phone,resume,already_read=True)
 try:
  with phone.silent():
   ui_delete(phone,owner,resume['identity'])
   open_notices(phone,owner);check_cover(phone,owner,0,'unread-recovered-read-zero')
  owner.guard();record(phone,'completed-read-recovery',owned_items=1,new_send_intents=0)
  phone.steps.append('receipt-bound Read test item deleted through exact UI confirmation; no new sends')
 finally:phone.lid(False,.5)

def main():
 p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');p.add_argument('--publish',action='store_true');p.add_argument('--resume-from',type=pathlib.Path);p.add_argument('--resume-baseline-sha');p.add_argument('--resume-owned-sha');p.add_argument('--finish-read-owned',action='store_true');p.add_argument('--recover-received-intent',action='store_true');p.add_argument('--resume-intent-sha');a=p.parse_args()
 if a.recover_received_intent:
  if not all((a.run,a.resume_from,a.resume_baseline_sha,a.resume_intent_sha)) or a.resume_owned_sha or a.finish_read_owned or a.publish:p.error('intent recovery requires explicit run, baseline+intent bindings and private captures only')
 elif a.resume_intent_sha or (any((a.resume_from,a.resume_baseline_sha,a.resume_owned_sha)) and not all((a.run,a.resume_from,a.resume_baseline_sha,a.resume_owned_sha))):p.error('resume requires --run, --resume-from and both receipt SHA256 bindings')
 if a.finish_read_owned and (not a.resume_from or a.publish):p.error('read recovery requires bound resume and private captures only')
 if not a.run:print('\n'.join(PLAN));return 0
 try:resume=read_resume(a.resume_from,a.resume_baseline_sha,a.resume_owned_sha,intent_sha=a.resume_intent_sha) if a.resume_from else None
 except (j.JourneyError,OSError,ValueError):p.error('resume checkpoint unavailable or not admitted; no phone constructed')
 phone=j.Phone(publishing=a.publish);problem=None
 try:recover_read(phone,resume) if a.finish_read_owned else run(phone,resume)
 except (j.JourneyError,subprocess.SubprocessError) as exc:problem=exc
 finally:
  try:idle(phone);phone.home()
  except j.JourneyError:pass
 for step in phone.steps:print(step)
 if problem:print(('FAIL owned read recovery: ' if a.finish_read_owned else 'FAIL unread reconciliation: ')+str(problem));phone.close(True);return 1
 if a.publish:j.publish(phone,'unread-reconcile',time.strftime('%H:%M:%S'),time.strftime('%H:%M:%S'))
 phone.close(True);print('PASS owned read recovery (full unread journey remains separate)' if a.finish_read_owned else 'PASS unread reconciliation (Home-during-pending timing remains separately unproven)');return 0
if __name__=='__main__':raise SystemExit(main())
