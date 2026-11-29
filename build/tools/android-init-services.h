/* Fixed native service controls required by this phone's CCCI init protocol.
 * Included after save_property. No commands/paths are accepted from properties.
 */
#include <dirent.h>
#include <signal.h>
#include <sys/resource.h>
#include <sys/signalfd.h>
#include <sys/wait.h>

/* A stock init "socket" line, for the one service that has one here (stock mtkrild.rc: socket rild-oem stream 660
 * radio system). The owner binds it before the service starts and passes it on as android_get_control_socket() reads
 * it (docs/platform/thermal-charging.md, "Modem RF temperature"). */
struct init_socket {
	const char *name, *env;         /* DIR/name; the child's environment names the descriptor in env (a shell-safe name) */
	mode_t mode; uid_t uid; gid_t gid;
	dev_t dev; ino_t ino;           /* the node this owner bound for the current generation; ino 0: none */
};
static struct init_socket init_rild_oem = {.name="rild-oem", .env="ANDROID_SOCKET_rild_oem", .mode=0660, .uid=1001, .gid=1000};

struct init_service {
	const char *name, *comm;
	const char *argv[14];
	struct init_socket *socket;
	int restart, nice;
	pid_t pid;
	unsigned long long birth;
	int wanted, stopping, adopted, delay, reconfiguring;
	unsigned crashes;                         /* exits nobody asked for, this boot (flip.svc_crashes.NAME) */
	long long deadline, retry, started;
};
static struct init_service init_services[] = {
	/* the modem's helpers with stock's identities (usr/share/flip/stock-identities): radio / system, no capabilities */
	{.name="vendor.ccci_fsd", .comm="ccci_fsd", .nice=-20,
	 .argv={"/usr/local/bin/android-as","vendor.ccci_fsd","/usr/local/bin/android-run","/vendor/bin/ccci_fsd","0",NULL}},
	{.name="vendor.ccci_rpcd", .comm="ccci_rpcd",
	 .argv={"/usr/local/bin/android-as","vendor.ccci_rpcd","/usr/local/bin/android-run","/vendor/bin/ccci_rpcd","0",NULL}},
	{.name="ccci_mdinit", .comm="ccci_mdinit",
	 .argv={"/usr/local/bin/android-as","ccci_mdinit","/usr/local/bin/android-run","/vendor/bin/ccci_mdinit","0",NULL}},
	/* stock's identity (radio, groups cache inet misc), not root: usr/share/flip/stock-identities */
	{.name="vendor.gsm0710muxd", .comm="gsm0710muxd", .restart=1,
	 .argv={"/usr/local/bin/android-as","vendor.gsm0710muxd","/usr/local/bin/android-run","/vendor/bin/gsm0710muxd",
		"-s","/dev/ttyC0","-f","512","-n","8","-m","basic",NULL}},
	{.name="vendor.ril-daemon-mtk", .comm="flip-rild", .restart=1, .socket=&init_rild_oem,
	 .argv={"/usr/local/sbin/flip-stock-radio","_run",NULL}},
	{.name="vendor.muxreport-daemon", .comm="muxreport", .argv={"/usr/local/bin/android-run","/vendor/bin/muxreport",NULL}},
	/* The Trustonic TEE's normal-world registry (stock trustonic.rc "mobicore": class core, restarted, priority -20).
	 * Without it the kernel's RPMB session opener polls for it every 10 ms forever. */
	/* runs the radio bridge's hooks for it, so the RIL can drop root (build/tools/flip-hookd.c; privileges.md) */
	{.name="flip.hookd", .comm="flip-hookd", .restart=1, .argv={"/usr/local/sbin/flip-hookd",NULL}},
	/* stock's fuel gauge, restarted when it exits as stock init restarts it (its library can fail its first open
	 * early in boot and the daemon then crashes: seen on the phone, the battery level unknown until a
	 * reboot without supervision) */
	{.name="fuelgauged", .comm="fuelgauged", .restart=1,
	 .argv={"/usr/local/bin/android-as","fuelgauged","/usr/local/bin/android-run","--logged","/vendor/bin/fuelgauged",NULL}},
	{.name="mobicore", .comm="mcDriverDaemon", .restart=1, .nice=-20, .argv={"/etc/init.d/flip-tee","_run",NULL}},
	/* stock init.thermal.rc "thermal" (class main, system:system, no capabilities, restarted): asks the RIL for the
	 * modem's RF temperature and TX power over rild-oem about every 10 s and writes them to /proc/driver/thermal/
	 * mdm_mdinfo, the kernel's PA thermal zone input. Started with the radio (flip-stock-radio start). */
	{.name="thermal", .comm="thermal", .restart=1,
	 .argv={"/usr/local/bin/android-as","thermal","/usr/local/bin/android-run","--logged","/vendor/bin/thermal",NULL}},
	/* These optional loggers are deliberately absent. A stop can truthfully
	 * acknowledge stopped; a start must report unsupported, never fake running. */
	{.name="emdlogger1", .comm="emdlogger1"},
	{.name="emdlogger2", .comm="emdlogger2"},
	{.name="emdlogger3", .comm="emdlogger3"},
	{.name="dualmdlogger", .comm="dualmdlogger"},
	{.name="vendor.ril-proxy", .comm="ril-proxy"},
};
#define INIT_SERVICE_COUNT (sizeof init_services / sizeof *init_services)
static int init_enabled, init_signal_fd = -1, init_stopping;
static int init_radio_restore;
/* Crash recovery of the radio backend, as the stock firmware does it (docs/telephony/radio-recovery.md):
 * a backend that dies while the modem is up is not restarted onto the warm SIM. The modem is reset through
 * the stock muxreport oneshot (case 2), and the backend starts again only on the stock ready trigger
 * (vendor.ril.mtk=1), so it is listening when the SIM powers up. */
enum {INIT_RECOVERY_IDLE, INIT_RECOVERY_PENDING, INIT_RECOVERY_WAITING};
#define INIT_RECOVERY_LIMIT 3           /* consecutive resets without a healthy (5 min) backend in between */
#define INIT_RECOVERY_WAIT_MS 90000     /* reset requested or seen -> ready trigger */
#define INIT_RECOVERY_BACKOFF_MS 5000   /* before the 2nd reset; doubled before the 3rd */
#define INIT_RECOVERY_HEALTHY_MS 300000 /* a backend up this long is healthy: the crash count starts over */
#define INIT_RECOVERY_IDLE_RETRY_MS 30000   /* a degraded radio waits this long between checks for an idle moment */
static int init_recovery, init_recovery_failures, init_modem_down;
static long long init_recovery_deadline;
/* The crash-loop cap restarted the RIL alone ("degraded"): a RIL restarted on a modem that was not reset never
 * gets the alert channels applied and holds an incomplete emergency list (seen on the phone).
 * Once that RIL has been healthy, and no call is up, the stock reset path (reconfigure) restores them. */
static int init_degraded;
static long long init_degraded_check;
static long long init_stop_deadline;
static const char *init_propfile, *init_sockdir;

static long long init_now(void)
{
	struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
	return t.tv_sec*1000LL+t.tv_nsec/1000000;
}

static unsigned long long init_birth(pid_t pid)
{
	char path[64], buf[1024];
	snprintf(path,sizeof path,"/proc/%ld/stat",(long)pid);
	int fd=open(path,O_RDONLY|O_CLOEXEC); if(fd<0)return 0;
	ssize_t n=read(fd,buf,sizeof buf-1);close(fd);if(n<=0)return 0;buf[n]=0;
	char *p=strrchr(buf,')');if(!p)return 0;p++;
	for(int field=3;field<22;field++) {
		while(*p==' ')p++;
		while(*p&&*p!=' ')p++;
	}
	return strtoull(p,NULL,10);
}

static int init_alive(struct init_service *s)
{
	return s->pid>1 && s->birth && init_birth(s->pid)==s->birth;
}

static void init_state(struct init_service *s,const char *state)
{
	char key[160];snprintf(key,sizeof key,"init.svc.%s",s->name);
	(void)save_property(init_propfile,key,state);
}

/* flip.socket.NAME: "passed" (bound, owned as stock, handed to the service's process), "refused-WHY" (the service ran
 * without it: directory, occupied, owner, error, fork) or "adopted" (a service found running: its socket is unknown). */
static void init_socket_state(const struct init_socket *k,const char *state)
{
	char key[96];snprintf(key,sizeof key,"flip.socket.%s",k->name);
	(void)save_property(init_propfile,key,state);
}

/* The socket directory, only when it is a real directory of this owner (root on the phone) that nobody else may write:
 * then only that owner can put or replace an entry in it. */
static int init_socket_dir(void)
{
	struct stat st;
	int dir=init_sockdir?open(init_sockdir,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC):-1;
	if(dir>=0 && (fstat(dir,&st)||st.st_uid!=geteuid()||(st.st_mode&022))) {close(dir);dir=-1;}
	return dir;
}

/* Removes the node this owner bound, and only while it is still that node (same device and inode, still a socket).
 * A replaced or unknown entry is never removed; the record is dropped either way. */
static void init_socket_release(struct init_socket *k)
{
	if(!k->ino)return;
	int dir=init_socket_dir();
	struct stat st;
	if(dir>=0 && !fstatat(dir,k->name,&st,AT_SYMLINK_NOFOLLOW) && S_ISSOCK(st.st_mode) &&
	   st.st_dev==k->dev && st.st_ino==k->ino)
		(void)unlinkat(dir,k->name,0);
	if(dir>=0)close(dir);
	k->dev=0;k->ino=0;
}

/* A fresh socket for the next generation of the service, like stock init's: bound (never after removing whatever holds
 * the name: an entry of any kind refuses the bind), owned and moded as stock, left unlistened for the service. The
 * descriptor is 3 or more and close-on-exec here; -1 when refused, and the service then starts without it. */
static int init_socket_prepare(struct init_socket *k)
{
	uid_t uid=k->uid;gid_t gid=k->gid;
#ifdef FLIP_INIT_HOST_TEST
	const char *test_uid=getenv("FLIP_TEST_SOCKET_UID"),*test_gid=getenv("FLIP_TEST_SOCKET_GID");
	uid=test_uid?(uid_t)atol(test_uid):geteuid();gid=test_gid?(gid_t)atol(test_gid):getegid();
#endif
	const char *why="directory";
	struct sockaddr_un address={.sun_family=AF_UNIX};
	struct stat st;
	int fd=-1,dir=init_socket_dir();
	if(dir<0)goto refused;
	why="error";
	if(snprintf(address.sun_path,sizeof address.sun_path,"%s/%s",init_sockdir,k->name)>=(int)sizeof address.sun_path)
		goto refused;
	fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);
	if(fd>=0 && fd<3) {int high=fcntl(fd,F_DUPFD_CLOEXEC,3);close(fd);fd=high;}   /* never one of the stdio numbers */
	if(fd<0)goto refused;
	mode_t mask=umask(0177);                        /* created 0600: nobody else can use it before it is owned */
	int bound=bind(fd,(struct sockaddr *)&address,sizeof address);
	umask(mask);
	if(bound) {why=errno==EADDRINUSE?"occupied":"error";goto refused;}
	if(fstatat(dir,k->name,&st,AT_SYMLINK_NOFOLLOW)||!S_ISSOCK(st.st_mode))goto refused;   /* not knowably ours */
	k->dev=st.st_dev;k->ino=st.st_ino;
	why="owner";
	if(fchownat(dir,k->name,uid,gid,AT_SYMLINK_NOFOLLOW)||fchmodat(dir,k->name,k->mode,0)||
	   fstatat(dir,k->name,&st,AT_SYMLINK_NOFOLLOW)||!S_ISSOCK(st.st_mode)||st.st_dev!=k->dev||st.st_ino!=k->ino||
	   st.st_uid!=uid||st.st_gid!=gid||(st.st_mode&07777)!=k->mode) {init_socket_release(k);goto refused;}
	close(dir);
	return fd;
refused:
	if(fd>=0)close(fd);
	if(dir>=0)close(dir);
	char state[32];snprintf(state,sizeof state,"refused-%s",why);
	init_socket_state(k,state);
	return -1;
}

/* In the service's child: the descriptor stays open across exec and its number is named in k->env (no other process
 * gets either). k->env is stock init's published name: ANDROID_SOCKET_ + the socket's name with every character that is
 * not a letter or digit made "_" (libcutils android_get_control_socket looks it up so, vndk libcutils 0x970e-0x972e),
 * a valid shell name that the launch scripts pass on unchanged. */
static void init_socket_hand(const struct init_socket *k,int fd)
{
	char number[16];
	if(fd<0||fcntl(fd,F_SETFD,0)) {unsetenv(k->env);return;}
	snprintf(number,sizeof number,"%d",fd);
	setenv(k->env,number,1);
}

static struct init_service *init_find(const char *name)
{
	for(size_t i=0;i<INIT_SERVICE_COUNT;i++)
		if(!strcmp(init_services[i].name,name))return &init_services[i];
	return NULL;
}

static void init_adopt(struct init_service *s)
{
	if(init_alive(s))return;
	s->pid=0;s->birth=0;
#ifndef FLIP_INIT_HOST_TEST
	DIR *dir=opendir("/proc");if(!dir)return;
	struct dirent *e;
	while((e=readdir(dir))) {
		char *end;long pid=strtol(e->d_name,&end,10);if(*end||pid<=1)continue;
		char path[64],name[32];snprintf(path,sizeof path,"/proc/%ld/comm",pid);
		FILE *f=fopen(path,"r");if(!f)continue;
		int got=fgets(name,sizeof name,f)!=NULL;fclose(f);
		if(!got)continue;
		name[strcspn(name,"\n")]=0;
		if(strcmp(name,s->comm))continue;
		s->pid=(pid_t)pid;s->birth=init_birth(s->pid);s->adopted=1;break;
	}
	closedir(dir);
#endif
}

/* A planned radio shutdown: flip-radio-shutdown's marker, root's only (flip_run_marker: another user's file or link
 * there does not stop the radio's restarts). Host tests name their own marker. */
static int init_shutdown_pending(void)
{
#ifdef FLIP_INIT_HOST_TEST
	const char *marker=getenv("FLIP_TEST_SHUTDOWN_MARKER");
#else
	const char *marker="/run/flip-radio-shutdown";
#endif
	return init_stopping || (marker && flip_run_marker(marker));
}

static void init_radio_lost(void)
{
#ifdef FLIP_INIT_HOST_TEST
	const char *base=getenv("FLIP_TEST_MODEM_SOCK");if(!base)return;
#else
	const char *base="/run/flip-modem.sock";
#endif
	char path[256];
	const char *suffix[]={".status",".calls"};
	int had_snapshot=0;
	for(unsigned i=0;i<2;i++) {
		if(snprintf(path,sizeof path,"%s%s",base,suffix[i])<(int)sizeof path && !unlink(path))had_snapshot=1;
	}
#ifndef FLIP_INIT_HOST_TEST
	unlink("/run/flip-radio-configured");
	if(had_snapshot) {
		pid_t child=fork();
		if(!child) {
			sigset_t set;sigemptyset(&set);sigprocmask(SIG_SETMASK,&set,NULL);
			/* the adapter's calls are over: the GUI ends them at once (flip-call-event announces it) */
			execl("/usr/local/sbin/flip-call-event","flip-call-event","--radio-lost",(char *)NULL);
			_exit(127);
		}
	}
#else
	(void)had_snapshot;
#endif
}

static long long init_test_ms(const char *name,long long value)
{
#ifdef FLIP_INIT_HOST_TEST
	const char *text=getenv(name);if(text)return atoll(text);
#else
	(void)name;
#endif
	return value;
}

/* The kernel's own view: "md1:4" = modem ready. Anything else is booting, stopped, resetting or in exception. */
static int init_modem_ready(void)
{
#ifdef FLIP_INIT_HOST_TEST
	const char *path=getenv("FLIP_TEST_MODEM_BOOT");if(!path)return 1;
#else
	const char *path="/sys/kernel/ccci/boot";
#endif
	char text[128];int fd=open(path,O_RDONLY|O_CLOEXEC);if(fd<0)return 0;
	ssize_t n=read(fd,text,sizeof text-1);close(fd);if(n<=0)return 0;
	text[n]=0;return strstr(text,"md1:4")!=NULL;
}

static struct init_service *init_find(const char *name);
static int init_control(const char *action,const char *name);
static void init_recovery_note(const char *state) {(void)save_property(init_propfile,"flip.radio.recovery",state);}

/* Give up on the reset path: the backend is restarted the plain way, with the ordinary crash backoff. */
static void init_recovery_abandon(const char *why)
{
	init_recovery=INIT_RECOVERY_IDLE;init_recovery_note(why);
	/* muxreport refuses to run while its own "running" flag is set; stock clears it when CMUX starts again,
	 * which did not happen. Clear it so a later recovery is not refused for the rest of the boot. */
	(void)save_property(init_propfile,"vendor.ril.muxreport.run","0");
	struct init_service *r=init_find("vendor.ril-daemon-mtk");
	if(r && r->wanted && !r->pid && !init_shutdown_pending()) {
		if(r->delay<2000)r->delay=2000;
		r->retry=init_now()+r->delay;
		if(r->delay<60000)r->delay*=2;
		if(r->delay>60000)r->delay=60000;
	}
}

static void init_recovery_reset(void)
{
	long long now=init_now();
	if(init_shutdown_pending()) {init_recovery=INIT_RECOVERY_IDLE;return;}
	/* Checked again at the moment of acting: a modem that began resetting by itself is never reset twice. */
	if(init_modem_down || !init_modem_ready()) init_recovery_note("waiting");
	else {
		init_recovery_failures++;
		(void)save_property(init_propfile,"vendor.ril.mux.report.case","2");
		(void)init_control("start","vendor.muxreport-daemon");   /* if it cannot run, the wait below times out */
		init_recovery_note("reset");
	}
	init_recovery=INIT_RECOVERY_WAITING;
	init_recovery_deadline=now+init_test_ms("FLIP_TEST_RECOVERY_WAIT_MS",INIT_RECOVERY_WAIT_MS);
}

/* The backend died unexpectedly. 1 = recovery owns its restart; 0 = restart it the plain way. */
static int init_recovery_begin(void)
{
	if(init_recovery)return 1;
	if(!init_modem_down && init_modem_ready() && init_recovery_failures>=INIT_RECOVERY_LIMIT) {
		init_recovery_note("degraded");init_degraded=1;init_degraded_check=0;
		return 0;                                       /* stop cycling the modem under a crash loop */
	}
	long long backoff=init_recovery_failures ?
		init_test_ms("FLIP_TEST_RECOVERY_BACKOFF_MS",INIT_RECOVERY_BACKOFF_MS)<<(init_recovery_failures-1) : 0;
	init_recovery=INIT_RECOVERY_PENDING;init_recovery_deadline=init_now()+backoff;
	if(!backoff)init_recovery_reset();
	else init_recovery_note("backoff");
	return 1;
}

static void init_stop(struct init_service *s,int retain_wanted)
{
	if(!retain_wanted)s->wanted=0;
	s->retry=0;
	init_adopt(s);
	if(!strcmp(s->comm,"flip-rild"))init_radio_lost();
	if(!s->pid) { s->stopping=0;init_state(s,"stopped");return; }
	if(!s->stopping) {
		if(init_alive(s))kill(s->pid,SIGTERM);
		s->stopping=1;s->deadline=init_now()+3000;
		init_state(s,"stopping");
	}
}

static void init_spawn(struct init_service *s)
{
	if(init_shutdown_pending() || !s->argv[0])return;
	init_adopt(s);
	if(s->pid) {
		if(s->adopted&&s->socket)init_socket_state(s->socket,"adopted");
		init_state(s,"running");return;
	}
	int passed=s->socket?init_socket_prepare(s->socket):-1;
	pid_t pid=fork();
	if(pid==0) {
		sigset_t signals;sigemptyset(&signals);sigprocmask(SIG_SETMASK,&signals,NULL);
		signal(SIGTERM,SIG_DFL);signal(SIGINT,SIG_DFL);signal(SIGPIPE,SIG_DFL);
		setpgid(0,0);
		if(s->socket)init_socket_hand(s->socket,passed);
#ifndef FLIP_INIT_HOST_TEST
		vendor_redirect_stdio(vendor_stdio_path);
#endif
		if(!strcmp(s->comm,"flip-rild")) {
			if(init_radio_restore)setenv("FLIP_RADIO_RESTORE","1",1);
			else unsetenv("FLIP_RADIO_RESTORE");
		}
#ifdef FLIP_INIT_HOST_TEST
		const char *helper=getenv("FLIP_TEST_SERVICE_HELPER");
		if(helper)execl(helper,helper,s->name,(char *)NULL);
#else
		if(s->nice) (void)setpriority(PRIO_PROCESS,0,s->nice);
		execv(s->argv[0],(char *const *)s->argv);
#endif
		_exit(127);
	}
	if(passed>=0) {
		close(passed);                              /* the service holds the only descriptor: it dies with the service */
		if(pid<0)init_socket_release(s->socket);
		init_socket_state(s->socket,pid<0?"refused-fork":"passed");
	}
	if(pid<0) {s->retry=init_now()+2000;return;}
	s->pid=pid;s->birth=init_birth(pid);s->adopted=0;s->stopping=0;
	s->started=init_now();s->retry=0;
	init_state(s,"running");
}

/* Only the current backend's complete idle snapshot permits a planned modem reset.
 * Missing, partial, linked or stale files fail closed; never interpret unknown as idle. */
static int init_radio_idle(struct init_service *s)
{
#ifdef FLIP_INIT_HOST_TEST
	const char *base=getenv("FLIP_TEST_MODEM_SOCK");if(!base)return 0;
#else
	const char *base="/run/flip-modem.sock";
#endif
	char path[256],text[128],expected[128];
	if(snprintf(path,sizeof path,"%s.calls",base)>=(int)sizeof path)return 0;
	int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(fd<0)return 0;
	struct stat st;ssize_t n=-1;
	if(!fstat(fd,&st)&&S_ISREG(st.st_mode))n=read(fd,text,sizeof text);
	close(fd);
	int length=snprintf(expected,sizeof expected,"%ld\n+FLIPCALL: idle\n",(long)s->pid);
	return n==length&&!memcmp(text,expected,(size_t)length);
}

static int init_control(const char *action,const char *name)
{
	struct init_service *s=init_find(name);if(!s)return 0x0020;
	if(!strcmp(action,"stop")) {init_stop(s,0);return 0;}
	if(!strcmp(action,"reconfigure")) {
		if(strcmp(s->comm,"flip-rild")||init_shutdown_pending())return 0x0020;
		if(!s->wanted||s->stopping||s->reconfiguring||init_recovery||
		   (init_recovery_failures>=INIT_RECOVERY_LIMIT&&init_now()-s->started<init_test_ms("FLIP_TEST_RECOVERY_HEALTHY_MS",INIT_RECOVERY_HEALTHY_MS))||
		   !init_alive(s)||!init_radio_idle(s))return 0x0040;
		if(kill(s->pid,SIGTERM))return 0x0020;
		/* Keep this distinct from a planned plain restart: init_exited must use
		 * muxreport + the ready trigger, including if the backend needs SIGKILL. */
		s->reconfiguring=1;s->deadline=init_now()+3000;
		return 0;
	}
	if(strcmp(action,"start")&&strcmp(action,"restart"))return 0x0020;
	if(!s->argv[0] || init_shutdown_pending())return 0x0020;
	s->wanted=1;
	/* While a recovery waits for the modem, the backend is started by the ready trigger, not by a request. */
	int held=init_recovery && !strcmp(s->comm,"flip-rild");
	if(s->reconfiguring)return 0x0040;
	if(!strcmp(action,"restart")) {
		init_stop(s,1);
		if(!s->pid && !held)init_spawn(s);
	} else if(!s->stopping && !held)init_spawn(s);
	return 0;
}

static int init_trusted(uid_t uid) {return uid==0||uid==1000||uid==1001;}

static int init_protected(const char *name)
{
	return !strncmp(name,"ctl.",4)||!strncmp(name,"init.svc.",9)||
		!strcmp(name,"vendor.ril.muxreport")||!strcmp(name,"vendor.ril.mtk")||
		!strcmp(name,"vendor.ril.md_status_from_ccci")||!strcmp(name,"vendor.mtk.md1.status");
}

static void init_exited(struct init_service *s)
{
	int planned=s->stopping;
	if(!planned && s->wanted) {                     /* an exit nobody asked for: counted for the boot, in /run's store */
		char key[160],value[16];                       /* (the regression check reads flip.svc_crashes.*) */
		snprintf(key,sizeof key,"flip.svc_crashes.%s",s->name);snprintf(value,sizeof value,"%u",++s->crashes);
		(void)save_property(init_propfile,key,value);
	}
	s->pid=0;s->birth=0;s->adopted=0;s->stopping=0;s->reconfiguring=0;
	if(s->socket)init_socket_release(s->socket);   /* as stock init on a service's exit: its socket's name goes */
	init_state(s,"stopped");
	if(!strcmp(s->comm,"flip-rild")) {
		init_radio_restore=1;init_radio_lost();
		if(s->started && init_now()-s->started>=init_test_ms("FLIP_TEST_RECOVERY_HEALTHY_MS",INIT_RECOVERY_HEALTHY_MS))
			init_recovery_failures=0;                  /* it had been healthy */
		if(!planned && s->wanted && !init_shutdown_pending() && init_recovery_begin()) {s->retry=0;return;}
	}
	if(!strcmp(s->comm,"gsm0710muxd")) {
		if(!planned)init_radio_restore=1;
		init_radio_lost();
		if(!planned) {
			struct init_service *r=init_find("vendor.ril-daemon-mtk");
			if(r && r->wanted)init_stop(r,1);
		}
	}
	if(s->wanted&&(planned||s->restart)&&!init_shutdown_pending()) {
		long long now=init_now();
		if(now-s->started>=300000)s->delay=2000;
		if(s->delay<2000)s->delay=2000;
		s->retry=now+(planned?0:s->delay);
		if(!planned && s->delay<60000)s->delay*=2;
		if(s->delay>60000)s->delay=60000;
	} else {s->wanted=0;s->retry=0;}
}

/* When the degraded radio is next looked at: once its RIL has been healthy, then at each idle retry. */
static long long init_degraded_due(void)
{
	struct init_service *r=init_find("vendor.ril-daemon-mtk");
	long long healthy=r && r->started ? r->started+init_test_ms("FLIP_TEST_RECOVERY_HEALTHY_MS",INIT_RECOVERY_HEALTHY_MS) : LLONG_MAX;
	return healthy>init_degraded_check ? healthy : init_degraded_check;
}

static void init_tick(void)
{
	int status;pid_t pid;
	while((pid=waitpid(-1,&status,WNOHANG))>0) {
		for(size_t i=0;i<INIT_SERVICE_COUNT;i++)
			if(init_services[i].pid==pid) {init_exited(&init_services[i]);break;}
	}
	long long now=init_now();
	for(size_t i=0;i<INIT_SERVICE_COUNT;i++) {
		struct init_service *s=&init_services[i];
		if(s->stopping||s->reconfiguring) {
			if(!init_alive(s)) {init_exited(s);continue;}
			if(now>=s->deadline) {
				kill(s->pid,SIGKILL);s->deadline=now+100;
			}
		}
		if(!s->pid&&s->wanted&&s->retry&&now>=s->retry)init_spawn(s);
	}
	if(init_recovery==INIT_RECOVERY_PENDING && now>=init_recovery_deadline)init_recovery_reset();
	else if(init_recovery==INIT_RECOVERY_WAITING && now>=init_recovery_deadline)init_recovery_abandon("timeout");
	if(init_degraded && !init_recovery && now>=init_degraded_due()) {
		struct init_service *r=init_find("vendor.ril-daemon-mtk");
		if(r && r->pid && init_control("reconfigure",r->name)==0) {
			init_degraded=0;init_recovery_failures=0;   /* the RIL's exit takes the reset path: "reset", then "ready" */
		} else init_degraded_check=now+init_test_ms("FLIP_TEST_RECOVERY_IDLE_RETRY_MS",INIT_RECOVERY_IDLE_RETRY_MS);
	}
}

static int init_timeout(void)
{
	long long now=init_now(),next=LLONG_MAX;
	for(size_t i=0;i<INIT_SERVICE_COUNT;i++) {
		struct init_service *s=&init_services[i];
		if((s->stopping||s->reconfiguring)&&s->deadline<next)next=s->deadline;
		if(!s->pid&&s->wanted&&s->retry&&s->retry<next)next=s->retry;
	}
	if(init_stopping&&init_stop_deadline<next)next=init_stop_deadline;
	if(init_recovery&&init_recovery_deadline<next)next=init_recovery_deadline;
	if(init_degraded&&!init_recovery&&init_degraded_due()<next)next=init_degraded_due();
	return next==LLONG_MAX?-1:next<=now?0:next-now>INT_MAX?INT_MAX:(int)(next-now);
}

static int init_children_stopped(void)
{
	for(size_t i=0;i<INIT_SERVICE_COUNT;i++)if(init_services[i].pid)return 0;
	return 1;
}

static int init_setup(const char *sockdir,const char *propfile)
{
	init_sockdir=sockdir;init_propfile=propfile;
	sigset_t set;sigemptyset(&set);sigaddset(&set,SIGCHLD);sigaddset(&set,SIGTERM);sigaddset(&set,SIGINT);
	if(sigprocmask(SIG_BLOCK,&set,NULL))return -1;
	init_signal_fd=signalfd(-1,&set,SFD_NONBLOCK|SFD_CLOEXEC);
	return init_signal_fd<0?-1:0;
}

static void init_signals(void)
{
	struct signalfd_siginfo signal;
	while(read(init_signal_fd,&signal,sizeof signal)==sizeof signal)
		if(signal.ssi_signo==SIGTERM||signal.ssi_signo==SIGINT) {
			init_stopping=1;init_stop_deadline=init_now()+4000;
			for(size_t i=0;i<INIT_SERVICE_COUNT;i++)init_stop(&init_services[i],0);
		}
	init_tick();
}

static void init_property(const char *name,const char *value)
{
	if(!strcmp(name,"vendor.ril.mtk")&&!strcmp(value,"1")) {
		struct init_service *r=init_find("vendor.ril-daemon-mtk");
		/* The stock ready trigger: the modem is up and CMUX is serving. This, and nothing earlier, starts
		 * the backend after a reset, so it hears the SIM's one-time signals. */
		init_modem_down=0;
		if(init_recovery) {init_recovery=INIT_RECOVERY_IDLE;init_recovery_note("ready");}
		// Debian's initial bootstrap owns the PTYs until the first native-RIL
		// handoff. Subsequent stock ready triggers must restart that backend.
		if(r && (r->started||r->pid)) (void)init_control("start",r->name);
	}
	if(!strcmp(name,"vendor.ril.muxreport")&&!strcmp(value,"1"))
		(void)init_control("start","vendor.muxreport-daemon");
	if((!strcmp(name,"vendor.ril.md_status_from_ccci") || !strcmp(name,"vendor.mtk.md1.status")) &&
	   (!strcmp(value,"reset")||!strcmp(value,"stop")||!strcmp(value,"exception"))) {
		init_radio_restore=1;init_radio_lost();
		init_modem_down=1;                 /* until the ready trigger: never reset a modem that is resetting */
	}
}
