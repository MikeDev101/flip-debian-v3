/* Bounded private vendor logs and background stdout capture. No log process per
 * helper: --log-exec connects once, redirects descriptors, then execs in place. */
#ifndef FLIP_VENDOR_LOG_LIMIT
#define FLIP_VENDOR_LOG_LIMIT (2 * 1024 * 1024)
#endif
#define LOG_STREAMS 64
static int vendor_log_fd=-1, vendor_log_level=5;
static char vendor_log_path[PATH_MAX], vendor_stdio_path[108];
struct log_stream {int fd;pid_t pid;};
static struct log_stream vendor_streams[LOG_STREAMS];
static int vendor_listener=-1;

static int vendor_write(int fd,const void *data,size_t size)
{
	const char *p=data;
	while(size) {
		ssize_t n=write(fd,p,size);
		if(n<0&&errno==EINTR)continue;
		if(n<=0)return -1;
		p+=n;size-=(size_t)n;
	}
	return 0;
}

static int vendor_rotate(void)
{
	char previous[PATH_MAX],temporary[PATH_MAX];
	if(snprintf(previous,sizeof previous,"%s.1",vendor_log_path)>=(int)sizeof previous ||
	   snprintf(temporary,sizeof temporary,"%s.XXXXXX",vendor_log_path)>=(int)sizeof temporary)return -1;
	int next=mkostemp(temporary,O_CLOEXEC);if(next<0)return -1;
	if(fchmod(next,0600)||fcntl(next,F_SETFL,O_APPEND)) {close(next);unlink(temporary);return -1;}
	if(rename(vendor_log_path,previous) && errno!=ENOENT) {close(next);unlink(temporary);return -1;}
	if(rename(temporary,vendor_log_path)) {
		(void)rename(previous,vendor_log_path);close(next);unlink(temporary);return -1;
	}
	close(vendor_log_fd);vendor_log_fd=next;return 0;
}

static void vendor_emit(const char *data,size_t size)
{
	if(!size)return;
	if(!vendor_log_path[0]) { (void)vendor_write(STDOUT_FILENO,data,size);return; }
	// A failed log destination must not break radio/property service or redirect
	// an unlimited stream into a fallback file. Drop diagnostics on sink failure.
	if(vendor_log_fd<0)return;
	struct stat st;
	if(fstat(vendor_log_fd,&st))return;
	if(size>FLIP_VENDOR_LOG_LIMIT) {data+=size-FLIP_VENDOR_LOG_LIMIT;size=FLIP_VENDOR_LOG_LIMIT;}
	if(st.st_size+(off_t)size>FLIP_VENDOR_LOG_LIMIT && vendor_rotate())return;
	(void)vendor_write(vendor_log_fd,data,size);
}

/* A power cut inside vendor_rotate can leave its 0600 staging file ("<log>.XXXXXX", mkostemp's six letters or
 * digits) and, between the two renames, no "<log>" at all; the open below recreates the log. The collector is the
 * only writer of these names, so a staging file found at start is stale and goes. */
static void vendor_log_sweep(const char *path)
{
	char directory[PATH_MAX];
	const char *slash=strrchr(path,'/'),*base=slash?slash+1:path;
	if(snprintf(directory,sizeof directory,"%.*s",slash?(int)(slash-path)+1:1,slash?path:".")>=(int)sizeof directory)return;
	DIR *d=opendir(directory);if(!d)return;
	size_t length=strlen(base);
	for(struct dirent *e;(e=readdir(d));) {
		const char *tail=e->d_name+length;
		if(!strncmp(e->d_name,base,length) && tail[0]=='.' && strlen(tail+1)==6 &&
		   strspn(tail+1,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")==6)
			(void)unlinkat(dirfd(d),e->d_name,0);
	}
	closedir(d);
}

static int vendor_log_open(const char *path)
{
	if(strlen(path)+8>=sizeof vendor_log_path)return -1;
	strcpy(vendor_log_path,path);
	vendor_log_sweep(path);
	vendor_log_fd=open(path,O_CREAT|O_WRONLY|O_APPEND|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);
	if(vendor_log_fd<0)return -1;
	struct stat st;
	if(fstat(vendor_log_fd,&st)||!S_ISREG(st.st_mode)||fchmod(vendor_log_fd,0600))goto fail;
	// One-time migration of the former unbounded file. The deployment archives
	// that old diagnostic stream before enabling this collector.
	if(st.st_size>FLIP_VENDOR_LOG_LIMIT && ftruncate(vendor_log_fd,0))goto fail;
	char previous[PATH_MAX];snprintf(previous,sizeof previous,"%s.1",path);
	int old=open(previous,O_WRONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if(old>=0) {
		if(!fstat(old,&st)&&S_ISREG(st.st_mode)) {
			(void)fchmod(old,0600);
			if(st.st_size>FLIP_VENDOR_LOG_LIMIT) {int result=ftruncate(old,0);(void)result;}
		}
		close(old);
	}
	return 0;
fail:
	close(vendor_log_fd);vendor_log_fd=-1;return -1;
}

static int vendor_stdio_setup(const char *directory)
{
	if(snprintf(vendor_stdio_path,sizeof vendor_stdio_path,"%s/vendor_stdio",directory)>=(int)sizeof vendor_stdio_path)return -1;
	for(unsigned i=0;i<LOG_STREAMS;i++)vendor_streams[i].fd=-1;
	vendor_listener=bind_sock(vendor_stdio_path,SOCK_STREAM);
	return 0;
}

static void vendor_stdio_accept(void)
{
	int fd=accept4(vendor_listener,NULL,NULL,SOCK_NONBLOCK|SOCK_CLOEXEC);if(fd<0)return;
	struct ucred peer; socklen_t size=sizeof peer;
	if(getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&size)) {close(fd);return;}
	for(unsigned i=0;i<LOG_STREAMS;i++)if(vendor_streams[i].fd<0) {
		vendor_streams[i]=(struct log_stream){.fd=fd,.pid=peer.pid};return;
	}
	close(fd); // bounded slots; log pressure must not allocate unbounded RAM
}

static void vendor_stdio_read(unsigned index)
{
	char bytes[4096],record[4160];
	ssize_t n=read(vendor_streams[index].fd,bytes,sizeof bytes);
	if(n<0&&(errno==EINTR||errno==EAGAIN))return;
	if(n<=0) {close(vendor_streams[index].fd);vendor_streams[index].fd=-1;return;}
	int prefix=snprintf(record,sizeof record,"stdio[%ld]: ",(long)vendor_streams[index].pid);
	memcpy(record+prefix,bytes,(size_t)n);
	size_t used=(size_t)prefix+(size_t)n;
	if(record[used-1]!='\n')record[used++]='\n';
	vendor_emit(record,used);
}

static int vendor_stdio_connect(const char *path)
{
	struct sockaddr_un a={.sun_family=AF_UNIX};
	if(!path||strlen(path)>=sizeof a.sun_path)return -1;
	strcpy(a.sun_path,path);
	int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);if(fd<0)return -1;
	int result=connect(fd,(struct sockaddr *)&a,sizeof a);
	if(result&&errno==EINPROGRESS) {
		struct pollfd p={.fd=fd,.events=POLLOUT};
		int error=1;socklen_t size=sizeof error;
		if(poll(&p,1,100)>0&&!getsockopt(fd,SOL_SOCKET,SO_ERROR,&error,&size)&&!error)result=0;
	}
	if(result) {close(fd);return -1;}
	return fd;
}

static void vendor_redirect_stdio(const char *path)
{
	int fd=vendor_stdio_connect(path);
	if(fd<0)fd=open("/dev/null",O_WRONLY|O_CLOEXEC);
	if(fd>=0) {
		(void)dup2(fd,STDOUT_FILENO);(void)dup2(fd,STDERR_FILENO);
		if(fd>STDERR_FILENO)close(fd);
	}
	// Broken log sockets must never terminate a modem/NVRAM helper. Writes are
	// nonblocking: diagnostic congestion cannot hold a radio/call path hostage.
	signal(SIGPIPE,SIG_IGN);
}

static int vendor_log_exec(int argc,char **argv)
{
	prctl(PR_SET_NAME,"flip-log-exec",0,0,0);
	if(argc<3)return 2;
	const char *path=getenv("FLIP_LOG_SOCKET");
	vendor_redirect_stdio(path?path:"/dev/socket/vendor_stdio");
	execvp(argv[2],argv+2);return 127;
}
