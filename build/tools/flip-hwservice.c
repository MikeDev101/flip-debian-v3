/* Debian-only userspace permission adapter for the stock hwservicemanager.
 * Kernel SELinux checks are unchanged. Other classes still use libselinux.
 * The Binder driver, rather than a caller-supplied security label, supplies UID.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

int flip_hwservice_policy(uid_t uid,const char *object_class,const char *permission)
{
    if (!object_class || strcmp(object_class,"hwservice_manager")) return -1;
    if (!permission || (strcmp(permission,"add") && strcmp(permission,"find") && strcmp(permission,"list"))) return 0;
    return uid==0 || uid==1000 || uid==1001 || uid==1013 || uid==1041 || uid==1047;
}
static pthread_once_t once=PTHREAD_ONCE_INIT;
static void *(*thread_self)(void);
static uid_t (*calling_uid)(const void *);
static int (*original_check)(const char *,const char *,const char *,const char *,void *);
static int manager_process;
static void initialize(void)
{
    thread_self=dlsym(RTLD_DEFAULT,"_ZN7android8hardware14IPCThreadState4selfEv");
    calling_uid=dlsym(RTLD_DEFAULT,"_ZNK7android8hardware14IPCThreadState13getCallingUidEv");
    original_check=dlsym(RTLD_NEXT,"selinux_check_access");
#ifdef FLIP_HWSERVICE_HOST_TEST
    manager_process=1;
#else
    char executable[512];ssize_t size=readlink("/proc/self/exe",executable,sizeof executable-1);
    if (size>0) {
        executable[size]=0;const char *base=strrchr(executable,'/');
        /* the manager runs as stock's system user (usr/share/flip/stock-identities); root is accepted too */
        manager_process=(getuid()==0 || getuid()==1000) && base && !strcmp(base+1,"hwservicemanager");
    }
#endif
}
int selinux_check_access(const char *source,const char *target,const char *object_class,
                         const char *permission,void *audit)
{
    pthread_once(&once,initialize);
    if (manager_process && object_class && !strcmp(object_class,"hwservice_manager")) {
        void *thread=thread_self ? thread_self():NULL;
        if (thread && calling_uid && flip_hwservice_policy(calling_uid(thread),object_class,permission)==1) return 0;
        errno=EACCES;return -1;
    }
    if (original_check) return original_check(source,target,object_class,permission,audit);
    errno=EACCES;return -1;
}
