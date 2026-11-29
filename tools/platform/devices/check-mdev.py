#!/usr/bin/python3 -IB
"""Run real BusyBox mdev in an isolated synthetic /sys and /dev; never scans live /sys.
Requires root for chroot and private mknod. Exit99 means CANNOT CHECK.
"""
from pathlib import Path
import os,subprocess,stat,json,shutil,tempfile,argparse,atexit
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--rules',default='/etc/mdev.conf')
parser.add_argument('--busybox',default='/usr/local/sbin/busybox')
args=parser.parse_args()
if os.geteuid()!=0:
 print('CANNOT CHECK: root is required for an isolated device namespace');raise SystemExit(99)
work=tempfile.TemporaryDirectory(prefix='flip-mdev-check-');atexit.register(work.cleanup)
root=Path(work.name)/'root';root.mkdir()
(root/'dev').mkdir(parents=True);(root/'etc').mkdir();(root/'sys/devices').mkdir(parents=True)
shutil.copy2(args.busybox,root/'busybox')
rules=Path(args.rules).read_text()
rows=[]
def event(name,major,minor):
 target=root/'sys/devices'/name;target.mkdir(exist_ok=True)
 (target/'dev').write_text(f'{major}:{minor}\n')
 (target/'uevent').write_text(f'MAJOR={major}\nMINOR={minor}\nDEVNAME={name}\n')
 env=dict(os.environ,ACTION='add',DEVPATH='/devices/'+name,DEVNAME=name,MAJOR=str(major),MINOR=str(minor),SUBSYSTEM='mem')
 subprocess.run(['chroot',str(root),'/busybox','mdev'],env=env,check=True,capture_output=True)
# Negative control: the pre-fix default denies the stock unprivileged GPS identity.
event('null',1,3)
assert stat.S_ISCHR((root/'dev/null').stat().st_mode) and stat.S_IMODE((root/'dev/null').stat().st_mode)==0o660
def unprivileged(command):return subprocess.run(['chroot','--userspec=1021:1021','--groups=1021',str(root),'/busybox','sh','-c',command],capture_output=True).returncode
assert unprivileged('printf x > /dev/null')!=0
(root/'etc/mdev.conf').write_text(rules)
for name,major,minor,uid,gid,mode in [('null',1,3,0,0,0o666),('zero',1,5,0,0,0o666),('full',1,7,0,0,0o666),('random',1,8,0,0,0o666),('urandom',1,9,0,0,0o666),('tty',5,0,0,0,0o666),('ptmx',5,2,0,0,0o666),('stpgps',191,0,1021,1021,0o660),('ttyC2',510,5,1001,1001,0o660),('ccci_c2k_agps',510,25,1001,1001,0o660),('ccci_imsm',510,30,1001,1001,0o660),('ccci_aud',510,31,1005,1005,0o660),('unlisted',240,254,0,0,0o660)]:
 event(name,major,minor);info=(root/'dev'/name).stat()
 assert stat.S_ISCHR(info.st_mode) and (info.st_uid,info.st_gid,stat.S_IMODE(info.st_mode))==(uid,gid,mode),name
 rows.append({'node':name,'uid':info.st_uid,'gid':info.st_gid,'mode':oct(stat.S_IMODE(info.st_mode))})
assert unprivileged('set -e; printf x > /dev/null; /busybox dd if=/dev/urandom of=/dev/null bs=16 count=1')==0
print(json.dumps({'negative_control_denied':True,'stock_uid_null_and_entropy':True,'nodes':rows}))
