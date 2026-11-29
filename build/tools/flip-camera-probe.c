/* Read-only enumeration through the phone's stock camera manager.
 * ARM32 libc++ string/vector and android::sp layouts are verified against this
 * product's exported methods. Optional session/buffer/frame modes perform
 * bounded hardware checks; image diagnostics stay in private ignored files. */
#include <dlfcn.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

struct stock_string {unsigned char bytes[12];};
struct stock_names {struct stock_string *begin,*end,*capacity;};
struct metadata_entry {size_t index;uint32_t tag;uint8_t type;size_t count;const void *data;};
extern int camera_session_probe(void *,void *) __attribute__((weak));
_Static_assert(sizeof(struct stock_string)==12,"stock ARM32 libc++ string");
_Static_assert(sizeof(struct metadata_entry)==20,"stock camera metadata entry");
static void *required(void *library,const char *name)
{
    void *symbol=dlsym(library,name);
    if (!symbol) {fprintf(stderr,"camera symbol missing: %s\n",name);exit(2);}
    return symbol;
}
static const char *string_value(const struct stock_string *s)
{
    if (s->bytes[0]&1) {const char *text;memcpy(&text,s->bytes+8,sizeof text);return text;}
    return (const char *)s->bytes+1;
}
/* Opt-in tracing of this probe's HIDL lookups, never a resident logger. */
static void trace_service(const void *name,const void *instance)
{
    if (!getenv("FLIP_CAMERA_TRACE_SERVICES")) return;
    const char *n=NULL,*i=NULL;uint32_t nl=0,il=0;
    memcpy(&n,name,4);memcpy(&i,instance,4);memcpy(&nl,(const char *)name+8,4);memcpy(&il,(const char *)instance+8,4);
    if (n && i) printf("camera service %.*s/%.*s\n",(int)(nl<160?nl:160),n,(int)(il<80?il:80),i);
}
#define TRACE_LOOKUP(function,symbol) \
void function(void *,void *,const void *,const void *) __asm__(symbol); \
void function(void *out,void *self,const void *name,const void *instance) { \
    void (*original)(void *,void *,const void *,const void *)=dlsym(RTLD_NEXT,symbol); \
    if (!original) {void *library=dlopen("libhidlbase.so",RTLD_NOW);if (library) original=dlsym(library,symbol);} \
    if (!original || (void *)original==(void *)function) _exit(12); \
    trace_service(name,instance);original(out,self,name,instance); \
}
TRACE_LOOKUP(camera_get10,"_ZN7android4hidl7manager4V1_018BpHwServiceManager3getERKNS_8hardware11hidl_stringES7_")
TRACE_LOOKUP(camera_get11,"_ZN7android4hidl7manager4V1_118BpHwServiceManager3getERKNS_8hardware11hidl_stringES7_")
TRACE_LOOKUP(camera_get12,"_ZN7android4hidl7manager4V1_218BpHwServiceManager3getERKNS_8hardware11hidl_stringES7_")
TRACE_LOOKUP(camera_transport10,"_ZN7android4hidl7manager4V1_018BpHwServiceManager12getTransportERKNS_8hardware11hidl_stringES7_")
TRACE_LOOKUP(camera_transport11,"_ZN7android4hidl7manager4V1_118BpHwServiceManager12getTransportERKNS_8hardware11hidl_stringES7_")
TRACE_LOOKUP(camera_transport12,"_ZN7android4hidl7manager4V1_218BpHwServiceManager12getTransportERKNS_8hardware11hidl_stringES7_")
static int probe(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    puts("camera probe: loading provider");
    void *library=dlopen("/vendor/lib/hw/android.hardware.camera.provider@2.6-impl-mediatek.so",RTLD_NOW);
    if (!library) {fprintf(stderr,"camera load: %s\n",dlerror());return 2;}
    void *(*manager_get)(void)=required(library,"getCameraDeviceManager");
    int (*names_get)(void *,struct stock_names *)=required(library,"_ZN5NSCam23CameraDeviceManagerBase17getDeviceNameListERNSt3__16vectorINS1_12basic_stringIcNS1_11char_traitsIcEENS1_9allocatorIcEEEENS6_IS8_EEEE");
    puts("camera probe: creating manager");
    void *manager=manager_get();if (!manager) {fprintf(stderr,"camera manager unavailable\n");return 3;}
    puts("camera probe: enumerating");
    struct stock_names names={0};int result=names_get(manager,&names);
    ptrdiff_t count=names.end-names.begin;
    if (result || count<0 || count>8) {fprintf(stderr,"camera enumeration failed: %d\n",result);return 3;}
    printf("cameras %ld\n",(long)count);
    for (ptrdiff_t i=0;i<count;i++) printf("camera %.*s\n",96,string_value(&names.begin[i]));
    if (count) {
        int (*get_device)(void *,const struct stock_string *,void **)=required(library,
            "_ZN5NSCam23CameraDeviceManagerBase18getDeviceInterfaceERKNSt3__112basic_stringIcNS1_11char_traitsIcEENS1_9allocatorIcEEEERN7android2spINS_17CameraDevice3ImplEEE");
        puts("camera probe: resolving device");
        void *device=NULL;int status=get_device(manager,names.begin,&device);
        if (status || !device) {fprintf(stderr,"camera device unavailable: %d\n",status);return 5;}
        const void *(*characteristics)(void *)=required(library,"_ZN5NSCam17CameraDevice3Impl24getCameraCharacteristicsEv");
        puts("camera probe: reading characteristics");
        const void *metadata=characteristics(device);
        void *cm=dlopen("libcamera_metadata.so",RTLD_NOW);
        if (!cm || !metadata) {fprintf(stderr,"camera metadata unavailable\n");return 6;}
        uint32_t header[4];memcpy(header,metadata,sizeof header);
        printf("metadata header %u %u %u %u\n",header[0],header[1],header[2],header[3]);
        if (header[0]<32 || header[0]>1048576 || header[1]!=1) return 6;
        const void *converted=metadata;unsigned bytes=header[0];
        int (*validate)(const void *,const size_t *)=required(cm,"validate_camera_metadata_structure");
        size_t expected=bytes;if (validate(converted,&expected)) {fprintf(stderr,"camera metadata invalid\n");return 6;}
        size_t (*entries)(const void *)=required(cm,"get_camera_metadata_entry_count");
        int (*entry_get)(const void *,size_t,struct metadata_entry *)=required(cm,"get_camera_metadata_ro_entry");
        const char *(*tag_name)(uint32_t)=required(cm,"get_camera_metadata_tag_name");
        size_t n=entries(converted);if (n>1024) return 6;
        printf("metadata entries %lu bytes %u\n",(unsigned long)n,bytes);
        for (size_t i=0;i<n;i++) {
            struct metadata_entry entry={0};if (entry_get(converted,i,&entry)) continue;
            const char *name=tag_name(entry.tag);if (!name) continue;
            if (strstr(name,"availableStreamConfigurations") || strstr(name,"pixelArraySize") || strstr(name,"orientation") || strstr(name,"maxSize") || strstr(name,"partialResultCount") || strstr(name,"supportedHardwareLevel")) {
                printf("%s tag=%u type=%u count=%lu",name,entry.tag,entry.type,(unsigned long)entry.count);
                if (entry.type==1 && entry.count<512) for (size_t j=0;j<entry.count;j++) printf(" %d",((const int32_t *)entry.data)[j]);
                if (entry.type==0 && entry.count<32) for (size_t j=0;j<entry.count;j++) printf(" %u",((const uint8_t *)entry.data)[j]);
                putchar('\n');
            }
        }
        if (getenv("FLIP_CAMERA_SESSION")) {
            if (!camera_session_probe) {fprintf(stderr,"camera session probe not linked\n");return 7;}
            return camera_session_probe(library,device);
        }
    }
    return count?0:4;
}
void __libc_init(void *raw,void (*exit_fn)(void),int (*original)(int,char **,char **),void *constructors)
{
    (void)raw;(void)exit_fn;(void)original;(void)constructors;
    exit(probe());
}
