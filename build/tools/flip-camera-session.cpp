/* Stock MTK layouts traced from this firmware's HIDL/native converters. */
#include <dlfcn.h>
#include <cstdio>
#include <functional>
#include <memory>
#include <vector>
#include <string>
#include <cstdint>
#include <cstdlib>
#include <unistd.h>
#include <pthread.h>
#include <poll.h>
#include <fcntl.h>
#include <cerrno>
#include <ctime>
#include <cstring>
#include <csignal>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/eventfd.h>
#include "flip-camera-pixels.h"
#include "flip-camera-store.h"
#include "flip-camera-protocol.h"

struct HardwareBuffer;
struct BufferDescription {uint32_t width,height,layers,format;uint64_t usage;uint32_t stride,reserved;uint64_t reserved2;};
struct BufferPlane {void *data;uint32_t pixel_stride,row_stride;};
struct BufferPlanes {uint32_t count;BufferPlane planes[4];};
struct NativeHandle {int version,fds,ints;};
#ifndef FLIP_CAMERA_SESSION_TEST
static_assert(sizeof(BufferDescription)==40,"stock AHardwareBuffer description");
static_assert(sizeof(BufferPlanes)==52,"stock AHardwareBuffer planes");
#endif

static bool write_all(int fd,const void *data,size_t size)
{
    const auto *bytes=static_cast<const uint8_t*>(data);
    while (size) {ssize_t n=write(fd,bytes,size);if (n<0 && errno==EINTR) continue;
        if (n<=0) return false;bytes+=n;size-=n;}
    return true;
}

static int settle_fence(int fence);
static int capture_probe(void *library,void *session,HardwareBuffer *buffer,const std::shared_ptr<struct FrameState>& state);

struct BufferPool {
    HardwareBuffer *buffers[3]={};
    void (*release)(HardwareBuffer*)=nullptr;
    ~BufferPool() {if (release) for (auto *buffer:buffers) if (buffer) release(buffer);}
};

static int buffer_probe(uint64_t usage,BufferPool& pool)
{
    void *library=dlopen("libnativewindow.so",RTLD_NOW);if (!library) return 11;
    auto allocate=reinterpret_cast<int(*)(const BufferDescription*,HardwareBuffer**)>(dlsym(library,"AHardwareBuffer_allocate"));
    auto describe=reinterpret_cast<void(*)(const HardwareBuffer*,BufferDescription*)>(dlsym(library,"AHardwareBuffer_describe"));
    auto handle=reinterpret_cast<const NativeHandle*(*)(const HardwareBuffer*)>(dlsym(library,"AHardwareBuffer_getNativeHandle"));
    auto lock=reinterpret_cast<int(*)(HardwareBuffer*,uint64_t,int,const void*,BufferPlanes*)>(dlsym(library,"AHardwareBuffer_lockPlanes"));
    auto unlock=reinterpret_cast<int(*)(HardwareBuffer*,int*)>(dlsym(library,"AHardwareBuffer_unlock"));
    auto release=reinterpret_cast<void(*)(HardwareBuffer*)>(dlsym(library,"AHardwareBuffer_release"));
    if (!allocate || !describe || !handle || !lock || !unlock || !release) return 11;
    pool.release=release;auto &buffers=pool.buffers;int result=0;
    for (unsigned i=0;i<3;i++) {
        BufferDescription input{};input.width=320;input.height=240;input.layers=1;input.format=35;input.usage=usage;
        result=allocate(&input,&buffers[i]);std::printf("camera buffer %u allocate %d\n",i,result);
        if (result) break;
        BufferDescription output{};describe(buffers[i],&output);
        const NativeHandle *native=handle(buffers[i]);
        if (!native || native->version!=12 || native->fds<0 || native->fds>32 || native->ints<0 || native->ints>256) {result=-22;break;}
        std::printf("camera buffer %u %ux%u format %u stride %u fds %d ints %d\n",i,
            output.width,output.height,output.format,output.stride,native->fds,native->ints);
        BufferPlanes planes{};result=lock(buffers[i],3,-1,nullptr,&planes);
        std::printf("camera buffer %u lock %d planes %u\n",i,result,planes.count);
        if (result) break;
        for (unsigned p=0;p<planes.count && p<4;p++) std::printf("camera plane %u pixel %u row %u\n",p,planes.planes[p].pixel_stride,planes.planes[p].row_stride);
        int fence=-1;result=unlock(buffers[i],&fence);int settled=settle_fence(fence);if(!result)result=settled;
        if (result || planes.count!=3) {if (!result) result=-22;break;}
    }
    std::printf("camera buffer validation result %d\n",result);return result?11:0;
}

/* New host headers call this on disabled-exception allocation failures. The
 * phone's older ABI1 runtime predates it; preserve the intended fail-stop path. */
namespace std { inline namespace __1 {
[[noreturn]] void __libcpp_verbose_abort(const char *message,...)
{
    (void)message;std::fputs("camera adapter allocation failure\n",stderr);std::abort();
}
}}

namespace NSCam { namespace v3 {
struct NotifyMsg;struct BufferRequest;struct StreamBufferRet;
struct Fence {int32_t type,fd;const NativeHandle *handle;};
struct StreamBuffer {
    int32_t stream_id;uint64_t buffer_id;const NativeHandle *buffer;int32_t status;
    Fence acquire,release;std::shared_ptr<void> holder;bool extra;
};
struct PhysicalCameraSettings {uint8_t opaque[40];};
struct CaptureRequest {
    uint32_t frame;const void *settings;StreamBuffer input;
    std::vector<StreamBuffer> output;std::vector<PhysicalCameraSettings> physical;
};
struct PhysicalCameraMetadata {uint8_t opaque[20];};
struct CaptureResult {
    uint32_t frame,metadata_size;const void *metadata;std::vector<StreamBuffer> output;
    StreamBuffer input;uint32_t partial;std::vector<PhysicalCameraMetadata> physical;
};
struct Stream {
    int32_t id,type;uint32_t width,height;int32_t format;uint64_t usage;
    int32_t dataspace,rotation;std::string physical_id;uint32_t buffer_size;
};
struct StreamConfiguration {
    std::vector<Stream> streams;uint32_t operation_mode;
    const void *session_parameters;uint32_t counter;
};
struct HalStream {
    int32_t id,format;uint64_t producer_usage,consumer_usage;
    uint32_t max_buffers;int32_t dataspace;std::string physical_id;bool offline;
};
struct HalStreamConfiguration {std::vector<HalStream> streams;};
struct CameraDevice3SessionCallback {
    std::function<void(std::vector<CaptureResult>&)> results;
    std::function<void(const std::vector<NotifyMsg>&)> notify;
    std::function<int(const std::vector<BufferRequest>&,std::vector<StreamBufferRet>*)> request_buffers;
    std::function<int(const std::vector<StreamBuffer>&)> return_buffers;
};
}}
#ifndef FLIP_CAMERA_SESSION_TEST
static_assert(sizeof(NSCam::v3::CameraDevice3SessionCallback)==96,"stock ARM32 callbacks");
static_assert(sizeof(std::shared_ptr<NSCam::v3::CameraDevice3SessionCallback>)==8,"stock shared pointer");
static_assert(sizeof(NSCam::v3::Stream)==56,"stock Stream stride");
static_assert(sizeof(NSCam::v3::StreamConfiguration)==24,"stock StreamConfiguration");
static_assert(sizeof(NSCam::v3::HalStream)==48,"stock HalStream stride");
static_assert(sizeof(NSCam::v3::StreamBuffer)==64,"stock native buffer stride");
static_assert(sizeof(NSCam::v3::CaptureRequest)==96,"stock native request stride");
static_assert(sizeof(NSCam::v3::CaptureResult)==104,"stock native result stride");
static_assert(offsetof(NSCam::v3::CaptureRequest,output)==72,"stock request outputs");
static_assert(offsetof(NSCam::v3::CaptureResult,output)==12,"stock result outputs");
#endif

struct CompletionFence {int fd=-1;bool lost=false;};
static CompletionFence own_release_fence(const NSCam::v3::Fence& source)
{
    int fd=source.type==0?source.fd:
        source.type==1 && source.handle && source.handle->fds==1?
        reinterpret_cast<const int*>(source.handle+1)[0]:-1;
    CompletionFence result;
    if(fd>=0){
        do {result.fd=fcntl(fd,F_DUPFD_CLOEXEC,0);} while(result.fd<0 && errno==EINTR);
        result.lost=result.fd<0;
    }
    return result;
}

struct PreviewCompletion {
    bool active=false,ready=false,fence_error=false;uint32_t number=0;int status=-1,fence=-1;
    uint64_t submitted_ns=0,ready_ns=0;long long deadline_ms=0;
};
struct FrameState {
    pthread_mutex_t mutex=PTHREAD_MUTEX_INITIALIZER;
    pthread_cond_t condition;
    bool queued=false,queue_timing=false;int queue_event=eventfd(0,EFD_NONBLOCK|EFD_CLOEXEC);PreviewCompletion pending[3];
    void *preview_metadata=nullptr,*still_metadata=nullptr;void (*free_metadata)(void*)=nullptr;
    bool buffer_idle=false,fence_error=false;
    bool received=false;uint32_t wanted=1;int32_t stream=0;uint64_t buffer=1;int status=-1,fence=-1;
    FrameState() {
        pthread_condattr_t attr;pthread_condattr_init(&attr);
        pthread_condattr_setclock(&attr,CLOCK_MONOTONIC);
        pthread_cond_init(&condition,&attr);pthread_condattr_destroy(&attr);
    }
    ~FrameState() {
        if(preview_metadata && free_metadata)free_metadata(preview_metadata);
        if(still_metadata && free_metadata)free_metadata(still_metadata);
        if(fence>=0)::close(fence);
        for(auto &p:pending)if(p.fence>=0)::close(p.fence);
        if(queue_event>=0)::close(queue_event);
        pthread_cond_destroy(&condition);pthread_mutex_destroy(&mutex);
    }
};

struct CameraTiming {uint64_t submit=0,wait=0,fence=0,convert=0,ack=0;unsigned frames=0;};
static uint64_t clock_ns(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return static_cast<uint64_t>(t.tv_sec)*1000000000ULL+t.tv_nsec;}
static void receive_buffer(FrameState& state,uint32_t frame,const NSCam::v3::StreamBuffer& b)
{
    pthread_mutex_lock(&state.mutex);
    if(state.queued && b.stream_id==0 && b.buffer_id>=1 && b.buffer_id<=3){
        auto &entry=state.pending[b.buffer_id-1];
        if(entry.active && !entry.ready && entry.number==frame){
            auto fence=own_release_fence(b.release);
            entry.fence=fence.fd;entry.fence_error=fence.lost;
            entry.status=b.status;entry.ready=true;
            if(state.queue_timing)entry.ready_ns=clock_ns();
            uint64_t one=1;ssize_t notified;do{notified=write(state.queue_event,&one,sizeof one);}while(notified<0 && errno==EINTR);
        }
    }else if (frame==state.wanted && b.stream_id==state.stream && b.buffer_id==state.buffer && !state.received) {
        auto fence=own_release_fence(b.release);
        state.fence=fence.fd;state.fence_error=fence.lost;state.status=b.status;
        state.received=true;pthread_cond_signal(&state.condition);
    }
    pthread_mutex_unlock(&state.mutex);
}

static int settle_fence(int fence)
{
    if(fence<0)return 0;
    pollfd descriptor{fence,POLLIN,0};int ready;
    long long deadline=static_cast<long long>(clock_ns()/1000000)+3000;
    for(;;){
        long long left=deadline-static_cast<long long>(clock_ns()/1000000);
        if(left<=0){ready=0;break;}
        ready=poll(&descriptor,1,static_cast<int>(left));
        if(ready>=0 || errno!=EINTR)break;
    }
    ::close(fence);return ready>0 && (descriptor.revents&POLLIN) && !(descriptor.revents&(POLLERR|POLLNVAL|POLLHUP))?0:EIO;
}
static int submit_frame(void *library,void *session,const NSCam::v3::CaptureRequest& request,const std::shared_ptr<FrameState>& state,CameraTiming *timing=nullptr)
{
    using namespace NSCam::v3;
    auto process=reinterpret_cast<int(*)(void*,const std::vector<CaptureRequest>&,unsigned&)>(dlsym(library,
        "_ZN5NSCam2v324CameraDevice3SessionImpl21processCaptureRequestERKNSt3__16vectorINS0_14CaptureRequestENS2_9allocatorIS4_EEEERj"));
    if (!process || request.output.size()!=1) return 12;
    pthread_mutex_lock(&state->mutex);
    state->wanted=request.frame;state->stream=request.output[0].stream_id;
    state->buffer=request.output[0].buffer_id;state->received=false;state->status=-1;state->buffer_idle=false;state->fence_error=false;
    pthread_mutex_unlock(&state->mutex);
    std::vector<CaptureRequest> requests;requests.push_back(request);unsigned processed=0;
    uint64_t began=timing?clock_ns():0;
    int result=process(session,requests,processed);
    uint64_t submitted=timing?clock_ns():0;
    if(timing){timing->submit+=submitted-began;timing->frames++;}
    std::printf("camera capture frame %u submit %d processed %u\n",request.frame,result,processed);
    if (result || processed!=1) return 12;
    timespec deadline{};clock_gettime(CLOCK_MONOTONIC,&deadline);deadline.tv_sec+=5;
    pthread_mutex_lock(&state->mutex);
    while (!state->received) {
        int wait=pthread_cond_timedwait(&state->condition,&state->mutex,&deadline);
        if (wait) break;
    }
    bool received=state->received;bool fence_error=state->fence_error;int status=state->status;int fence=state->fence;state->fence=-1;
    uint64_t returned=timing?clock_ns():0;if(timing)timing->wait+=returned-submitted;
    pthread_mutex_unlock(&state->mutex);
    std::printf("camera capture frame %u returned %d status %d fence %d lost_fence %d\n",request.frame,received,status,fence>=0,fence_error);
    if(!received){if(fence>=0)::close(fence);return 12;}
    if(fence_error || settle_fence(fence))return 12;
    state->buffer_idle=true;
    if(status)return 12;
    if(timing)timing->fence+=clock_ns()-returned;
    return 0;
}

static int capture_probe(void *library,void *session,HardwareBuffer *buffer,const std::shared_ptr<FrameState>& state)
{
    using namespace NSCam::v3;
    auto defaults=reinterpret_cast<const void*(*)(void*,int)>(dlsym(library,
        "_ZN5NSCam2v324CameraDevice3SessionImpl31constructDefaultRequestSettingsENS0_15RequestTemplateE"));
    void *native=dlopen("libnativewindow.so",RTLD_NOW);
    auto handle=reinterpret_cast<const NativeHandle*(*)(const HardwareBuffer*)>(dlsym(native,"AHardwareBuffer_getNativeHandle"));
    auto lock=reinterpret_cast<int(*)(HardwareBuffer*,uint64_t,int,const void*,BufferPlanes*)>(dlsym(native,"AHardwareBuffer_lockPlanes"));
    auto unlock=reinterpret_cast<int(*)(HardwareBuffer*,int*)>(dlsym(native,"AHardwareBuffer_unlock"));
    if (!defaults || !handle || !lock || !unlock) return 12;
    CaptureRequest request{};request.frame=1;request.settings=defaults(session,1);
    request.input.stream_id=-1;request.input.acquire.fd=-1;request.input.release.fd=-1;
    if (!request.settings) return 12;
    StreamBuffer output{};output.stream_id=0;output.buffer_id=1;output.buffer=handle(buffer);
    output.acquire.fd=-1;output.release.fd=-1;request.output.push_back(output);
    unsigned frames=24;const char *count=std::getenv("FLIP_CAMERA_FRAMES");
    if (count) {char *end=nullptr;unsigned long value=strtoul(count,&end,10);if (!end || *end || !value || value>60) return 12;frames=value;}
    int result=0,fence=-1;
    for (unsigned frame=1;frame<=frames;frame++) {
        request.frame=frame;
        if (submit_frame(library,session,request,state)) return 12;
    }
    BufferPlanes planes{};result=lock(buffer,3,-1,nullptr,&planes);
    std::printf("camera captured buffer lock %d planes %u\n",result,planes.count);
    if (result) return 12;
    if (planes.count!=3 || !planes.planes[0].data) result=-22;
    if (!result) {
        const auto &y=planes.planes[0];unsigned minimum=255,maximum=0;uint64_t sum=0;
        for (unsigned row=0;row<240;row++) for (unsigned col=0;col<320;col++) {
            unsigned value=static_cast<uint8_t*>(y.data)[row*y.row_stride+col*y.pixel_stride];
            if (value<minimum) minimum=value;if (value>maximum) maximum=value;sum+=value;
        }
        std::printf("camera captured luma min %u max %u mean %u\n",minimum,maximum,static_cast<unsigned>(sum/(320*240)));
        const char *path=std::getenv("FLIP_CAMERA_FRAME");
        if (path && path[0]=='/') {
            int fd=::open(path,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
            if (fd<0) result=-errno;
            else {
                const char header[]="P5\n320 240\n255\n";
                if (!write_all(fd,header,sizeof(header)-1)) result=-EIO;
                uint8_t line[320];
                for (unsigned row=0;row<240 && !result;row++) {
                    for (unsigned col=0;col<320;col++) line[col]=static_cast<uint8_t*>(y.data)[row*y.row_stride+col*y.pixel_stride];
                    if (!write_all(fd,line,sizeof(line))) result=-EIO;
                }
                if (!result && fsync(fd)) result=-errno;
                if (::close(fd) && !result) result=-errno;
                if (result) unlink(path);
            }
        }
        path=std::getenv("FLIP_CAMERA_COLOR");
        if (!result && path && path[0]=='/') {
            fcam_plane source[3]{};
            for (unsigned p=0;p<3;p++) {
                source[p].data=static_cast<const uint8_t*>(planes.planes[p].data);
                source[p].row_stride=planes.planes[p].row_stride;
                source[p].pixel_stride=planes.planes[p].pixel_stride;
                source[p].size=(p?120:240)*source[p].row_stride;
            }
            std::vector<uint32_t> pixels(320*240);
            result=fcam_yuv420_rotate90(source,320,240,pixels.data(),pixels.size());
            if (!result) {
                int fd=::open(path,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
                if (fd<0) result=-errno;
                else {
                    const char header[]="P6\n240 320\n255\n";
                    if (!write_all(fd,header,sizeof(header)-1)) result=-EIO;
                    uint8_t line[240*3];
                    for (unsigned row=0;row<320 && !result;row++) {
                        for (unsigned col=0;col<240;col++) {
                            uint32_t rgb=pixels[row*240+col];
                            line[col*3]=rgb>>16;line[col*3+1]=rgb>>8;line[col*3+2]=rgb;
                        }
                        if (!write_all(fd,line,sizeof(line))) result=-EIO;
                    }
                    if (!result && fsync(fd)) result=-errno;
                    if (::close(fd) && !result) result=-errno;
                    if (result) unlink(path);
                }
            }
            std::printf("camera colour conversion result %d\n",result);
        }
    }
    fence=-1;int unlocked=unlock(buffer,&fence);int settled=settle_fence(fence);
    return result || unlocked || settled?12:0;
}

struct MetadataEntry {size_t index;uint32_t tag;uint8_t type;size_t count;const void *data;};
#ifndef FLIP_CAMERA_SESSION_TEST
static_assert(sizeof(MetadataEntry)==20,"stock metadata entry");
#endif
static void trace_settings(const void *settings)
{
    void *cm=dlopen("libcamera_metadata.so",RTLD_NOW);
    auto count=reinterpret_cast<size_t(*)(const void*)>(dlsym(cm,"get_camera_metadata_entry_count"));
    auto get=reinterpret_cast<int(*)(const void*,size_t,MetadataEntry*)>(dlsym(cm,"get_camera_metadata_ro_entry"));
    auto name=reinterpret_cast<const char*(*)(uint32_t)>(dlsym(cm,"get_camera_metadata_tag_name"));
    if (!count || !get || !name) return;
    size_t entries=count(settings);std::printf("camera still settings entries %u\n",static_cast<unsigned>(entries));
    for (size_t i=0;i<entries && i<128;i++) {
        MetadataEntry entry{};if (get(settings,i,&entry)) continue;
        const char *label=name(entry.tag);std::printf("camera setting %s type %u count %u",label?label:"vendor",entry.type,static_cast<unsigned>(entry.count));
        if (entry.count<8) for (size_t j=0;j<entry.count;j++) {
            if (entry.type==0) std::printf(" %u",static_cast<const uint8_t*>(entry.data)[j]);
            else if (entry.type==1) std::printf(" %d",static_cast<const int32_t*>(entry.data)[j]);
        }
        std::putchar('\n');
    }
}
static void trace_fps(const void *settings,const char *kind)
{
    void *cm=dlopen("libcamera_metadata.so",RTLD_NOW);
    auto count=reinterpret_cast<size_t(*)(const void*)>(dlsym(cm,"get_camera_metadata_entry_count"));
    auto get=reinterpret_cast<int(*)(const void*,size_t,MetadataEntry*)>(dlsym(cm,"get_camera_metadata_ro_entry"));
    auto name=reinterpret_cast<const char*(*)(uint32_t)>(dlsym(cm,"get_camera_metadata_tag_name"));
    auto log=reinterpret_cast<int(*)(int,const char*,const char*,...)>(dlsym(RTLD_DEFAULT,"__android_log_print"));
    if(!settings || !count || !get || !name || !log)return;
    size_t entries=count(settings);
    for(size_t i=0;i<entries && i<1024;i++){
        MetadataEntry entry{};if(get(settings,i,&entry))continue;const char *label=name(entry.tag);
        if(!label || entry.type!=1 || entry.count>16 || !std::strstr(label,"FpsRange"))continue;
        char values[256]={};size_t used=0;
        for(size_t j=0;j<entry.count;j++)used+=std::snprintf(values+used,sizeof values-used,"%s%d",j?",":"",static_cast<const int32_t*>(entry.data)[j]);
        log(5,"FlipCameraTiming","%s %s=%s tag=%u",kind,label,values,entry.tag);
    }
}
static bool characteristic_integer(void *library,void *device,uint32_t tag,int32_t& value)
{
    auto characteristics=reinterpret_cast<const void*(*)(void*)>(dlsym(library,"_ZN5NSCam17CameraDevice3Impl24getCameraCharacteristicsEv"));
    void *metadata=dlopen("libcamera_metadata.so",RTLD_NOW);
    auto find=reinterpret_cast<int(*)(const void*,uint32_t,MetadataEntry*)>(dlsym(metadata,"find_camera_metadata_ro_entry"));
    MetadataEntry entry{};
    if (!characteristics || !find || find(characteristics(device),tag,&entry) || entry.type!=1 || entry.count!=1) return false;
    std::memcpy(&value,entry.data,4);return true;
}

static int jpeg_probe(void *library,void *session,uint32_t maximum,int32_t orientation,uint64_t usage,
                      BufferPool& pool,const std::shared_ptr<FrameState>& state,const char *path)
{
    using namespace NSCam::v3;
    state->buffer_idle=false;
    void *native=dlopen("libnativewindow.so",RTLD_NOW);
    auto allocate=reinterpret_cast<int(*)(const BufferDescription*,HardwareBuffer**)>(dlsym(native,"AHardwareBuffer_allocate"));
    auto handle=reinterpret_cast<const NativeHandle*(*)(const HardwareBuffer*)>(dlsym(native,"AHardwareBuffer_getNativeHandle"));
    auto lock=reinterpret_cast<int(*)(HardwareBuffer*,uint64_t,int,const void*,void**)>(dlsym(native,"AHardwareBuffer_lock"));
    auto unlock=reinterpret_cast<int(*)(HardwareBuffer*,int*)>(dlsym(native,"AHardwareBuffer_unlock"));
    pool.release=reinterpret_cast<void(*)(HardwareBuffer*)>(dlsym(native,"AHardwareBuffer_release"));
    void *cm=dlopen("libcamera_metadata.so",RTLD_NOW);
    auto defaults=reinterpret_cast<const void*(*)(void*,int)>(dlsym(library,
        "_ZN5NSCam2v324CameraDevice3SessionImpl31constructDefaultRequestSettingsENS0_15RequestTemplateE"));
    auto entry_count=reinterpret_cast<size_t(*)(const void*)>(dlsym(cm,"get_camera_metadata_entry_count"));
    auto data_count=reinterpret_cast<size_t(*)(const void*)>(dlsym(cm,"get_camera_metadata_data_count"));
    auto metadata_allocate=reinterpret_cast<void*(*)(size_t,size_t)>(dlsym(cm,"allocate_camera_metadata"));
    auto metadata_append=reinterpret_cast<int(*)(void*,const void*)>(dlsym(cm,"append_camera_metadata"));
    auto metadata_free=reinterpret_cast<void(*)(void*)>(dlsym(cm,"free_camera_metadata"));
    auto find=reinterpret_cast<int(*)(void*,uint32_t,MetadataEntry*)>(dlsym(cm,"find_camera_metadata_entry"));
    auto update=reinterpret_cast<int(*)(void*,size_t,const void*,size_t,MetadataEntry*)>(dlsym(cm,"update_camera_metadata_entry"));
    auto add=reinterpret_cast<int(*)(void*,uint32_t,const void*,size_t)>(dlsym(cm,"add_camera_metadata_entry"));
    if (!allocate || !handle || !lock || !unlock || !pool.release || !defaults || !entry_count || !data_count ||
        !metadata_allocate || !metadata_append || !metadata_free || !find || !update || !add) return 13;
    const void *base=defaults(session,2);if (!base) return 13;
    void *settings=metadata_allocate(entry_count(base)+8,data_count(base)+128);if (!settings) return 13;
    int result=metadata_append(settings,base);MetadataEntry entry{};
    uint8_t quality=90;
    if (!result) result=find(settings,458755,&entry)?add(settings,458755,&orientation,1):update(settings,entry.index,&orientation,1,nullptr);
    if (!result) result=find(settings,458756,&entry)?add(settings,458756,&quality,1):update(settings,entry.index,&quality,1,nullptr);
    trace_settings(settings);
    BufferDescription description{};description.width=maximum;description.height=1;description.layers=1;description.format=33;description.usage=usage|3;
    if (!result) result=allocate(&description,&pool.buffers[0]);
    std::printf("camera JPEG allocate %d maximum %u\n",result,maximum);
    if (result) {metadata_free(settings);return 13;}
    CaptureRequest request{};request.frame=state->wanted+1;request.settings=settings;request.input.stream_id=-1;
    request.input.acquire.fd=-1;request.input.release.fd=-1;
    StreamBuffer output{};output.stream_id=1;output.buffer_id=2;output.buffer=handle(pool.buffers[0]);
    output.acquire.fd=-1;output.release.fd=-1;request.output.push_back(output);
    state->still_metadata=settings;state->free_metadata=metadata_free;
    result=submit_frame(library,session,request,state);
    if(state->buffer_idle){metadata_free(settings);state->still_metadata=nullptr;}
    if (result) return 13;
    void *bytes=nullptr;result=lock(pool.buffers[0],3,-1,nullptr,&bytes);
    std::printf("camera JPEG lock %d\n",result);if (result) return 13;
    struct Footer {uint16_t id,pad;uint32_t size;} footer{};
    std::memcpy(&footer,static_cast<uint8_t*>(bytes)+maximum-sizeof(footer),sizeof(footer));
    std::printf("camera JPEG footer id %u bytes %u\n",footer.id,footer.size);
    auto *data=static_cast<uint8_t*>(bytes);
    if (footer.id!=255 || footer.size<4 || footer.size>maximum-sizeof(footer) ||
        data[0]!=255 || data[1]!=216 || data[footer.size-2]!=255 || data[footer.size-1]!=217) result=-22;
    bool published=false;int publication_status=0;
    if (!result && path && path[0]=='/') {
        int saved=fcam_store_jpeg(path,data,footer.size);
        published=saved>=0;
        publication_status=saved>0?EINPROGRESS:saved<0?errno:0;
        if(saved<0)result=-publication_status;
        std::printf("camera JPEG publication %d\n",saved);
    }
    int fence=-1;int unlocked=unlock(pool.buffers[0],&fence);int settled=settle_fence(fence);
    state->buffer_idle=!unlocked && !settled;
    // A published photo is never described as absent because a later HAL unlock
    // failed. Failed final directory sync is an uncertain save, never a retry.
    if(published)return publication_status;
    if(result==-ENOSPC || result==-EDQUOT)return ENOSPC;
    return result || unlocked || settled?13:0;
}

static volatile sig_atomic_t camera_stopping;
static volatile sig_atomic_t camera_stop_fd=-1;
static void camera_stop(int) {
    int error=errno;camera_stopping=1;int fd=camera_stop_fd;
    if (fd>=0) {uint64_t one=1;ssize_t ignored=write(fd,&one,sizeof one);(void)ignored;}errno=error;
}
static bool camera_send(int fd,unsigned type,unsigned sequence,int status=0,const char *path=nullptr)
{
    fcam_message message{};message.magic=FCAM_MAGIC;message.type=type;message.sequence=sequence;message.status=status;
    if (path) std::snprintf(message.path,sizeof message.path,"%s",path);
    return send(fd,&message,sizeof message,MSG_NOSIGNAL)==sizeof message;
}

static int camera_service(void *library,void *session,BufferPool& preview_pool,unsigned max_inflight,uint32_t maximum,
                          int32_t orientation,uint64_t jpeg_usage,BufferPool& jpeg,const std::shared_ptr<FrameState>& state)
{
    using namespace NSCam::v3;
    const char *control_text=std::getenv("FLIP_CAMERA_CONTROL_FD"),*pixels_text=std::getenv("FLIP_CAMERA_PIXELS_FD");
    if (!control_text || !pixels_text) return 14;
    char *end=nullptr;long control_value=strtol(control_text,&end,10);
    if (*end || control_value<3 || control_value>1024) return 14;
    long pixels_value=strtol(pixels_text,&end,10);
    if (*end || pixels_value<3 || pixels_value>1024 || pixels_value==control_value) return 14;
    int control=control_value,pixels_fd=pixels_value,type=0;socklen_t type_size=sizeof type;struct stat information{};
    if (getsockopt(control,SOL_SOCKET,SO_TYPE,&type,&type_size) || type!=SOCK_SEQPACKET ||
        fstat(pixels_fd,&information) || !S_ISREG(information.st_mode) || information.st_size!=FCAM_BYTES) return 14;
    int seals=fcntl(pixels_fd,F_GET_SEALS);
    if (seals<0 || (seals&(F_SEAL_GROW|F_SEAL_SHRINK))!=(F_SEAL_GROW|F_SEAL_SHRINK)) return 14;
    auto *pixels=static_cast<uint32_t*>(mmap(nullptr,FCAM_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,pixels_fd,0));
    if (pixels==MAP_FAILED) return 14;
    int stop_fd=eventfd(0,EFD_CLOEXEC|EFD_NONBLOCK);
    if (stop_fd<0) {munmap(pixels,FCAM_BYTES);return 14;}camera_stop_fd=stop_fd;
    struct sigaction action{};action.sa_handler=camera_stop;sigemptyset(&action.sa_mask);
    sigaction(SIGTERM,&action,nullptr);sigaction(SIGINT,&action,nullptr);sigaction(SIGHUP,&action,nullptr);
    void *native=dlopen("libnativewindow.so",RTLD_NOW);
    auto handle=reinterpret_cast<const NativeHandle*(*)(const HardwareBuffer*)>(dlsym(native,"AHardwareBuffer_getNativeHandle"));
    auto lock=reinterpret_cast<int(*)(HardwareBuffer*,uint64_t,int,const void*,BufferPlanes*)>(dlsym(native,"AHardwareBuffer_lockPlanes"));
    auto unlock=reinterpret_cast<int(*)(HardwareBuffer*,int*)>(dlsym(native,"AHardwareBuffer_unlock"));
    auto defaults=reinterpret_cast<const void*(*)(void*,int)>(dlsym(library,
        "_ZN5NSCam2v324CameraDevice3SessionImpl31constructDefaultRequestSettingsENS0_15RequestTemplateE"));
    if (!handle || !lock || !unlock || !defaults) {camera_stop_fd=-1;::close(stop_fd);munmap(pixels,FCAM_BYTES);return 14;}
    CaptureRequest request{};const void *preview_settings=defaults(session,1);request.settings=preview_settings;request.input.stream_id=-1;
    bool timing_enabled=std::getenv("FLIP_CAMERA_TIMING") && !std::strcmp(std::getenv("FLIP_CAMERA_TIMING"),"1");
    bool repeat_null=std::getenv("FLIP_CAMERA_NULL_SETTINGS") && !std::strcmp(std::getenv("FLIP_CAMERA_NULL_SETTINGS"),"1");
    bool settings_needed=true;CameraTiming timing{};
    void *preview_clone=nullptr;void (*free_preview)(void*)=nullptr;
    const char *fixed_fps=std::getenv("FLIP_CAMERA_PREVIEW_FPS");
    if(fixed_fps){
        int fps=!std::strcmp(fixed_fps,"15")?15:!std::strcmp(fixed_fps,"20")?20:!std::strcmp(fixed_fps,"30")?30:0;
        void *metadata=dlopen("libcamera_metadata.so",RTLD_NOW);
        auto clone=reinterpret_cast<void*(*)(const void*)>(dlsym(metadata,"clone_camera_metadata"));
        auto find=reinterpret_cast<int(*)(void*,uint32_t,MetadataEntry*)>(dlsym(metadata,"find_camera_metadata_entry"));
        auto update=reinterpret_cast<int(*)(void*,size_t,const void*,size_t,MetadataEntry*)>(dlsym(metadata,"update_camera_metadata_entry"));
        free_preview=reinterpret_cast<void(*)(void*)>(dlsym(metadata,"free_camera_metadata"));
        MetadataEntry entry{};int32_t range[]={fps,fps};
        if(!fps || !clone || !find || !update || !free_preview || !(preview_clone=clone(preview_settings)) ||
           find(preview_clone,65541,&entry) || entry.type!=1 || entry.count!=2 || update(preview_clone,entry.index,range,2,nullptr)){
            if(preview_clone && free_preview)free_preview(preview_clone);
            camera_stop_fd=-1;::close(stop_fd);munmap(pixels,FCAM_BYTES);return 14;
        }
        request.settings=preview_settings=preview_clone;
        state->preview_metadata=preview_clone;state->free_metadata=free_preview;
    }
    if(timing_enabled)trace_fps(preview_settings,"template");
    request.input.acquire.fd=-1;request.input.release.fd=-1;
    StreamBuffer output{};output.stream_id=0;output.buffer_id=1;output.buffer=handle(preview_pool.buffers[0]);
    output.acquire.fd=-1;output.release.fd=-1;request.output.push_back(output);
    unsigned frame=0,preview=0,last_shutter=0,shutter=0,bad_preview=0;bool waiting=false,closing=false;uint64_t waiting_since=0;long long ack_deadline=0;int result=0;
    unsigned depth=max_inflight<3?max_inflight:3;const char *pipeline=std::getenv("FLIP_CAMERA_PIPELINE");
    if(pipeline){if(!std::strcmp(pipeline,"2"))depth=2;else if(!std::strcmp(pipeline,"3"))depth=3;else if(!std::strcmp(pipeline,"1"))depth=1;else result=14;}
    auto process=reinterpret_cast<int(*)(void*,const std::vector<CaptureRequest>&,unsigned&)>(dlsym(library,
        "_ZN5NSCam2v324CameraDevice3SessionImpl21processCaptureRequestERKNSt3__16vectorINS0_14CaptureRequestENS2_9allocatorIS4_EEEERj"));
    if(!preview_settings || !process || state->queue_event<0 || !depth || depth>max_inflight)result=14;
    auto submit=[&](unsigned index)->bool{
        if(frame==UINT32_MAX)return false;
        request.frame=++frame;request.settings=repeat_null && !settings_needed?nullptr:preview_settings;
        request.output[0].buffer_id=index+1;request.output[0].buffer=handle(preview_pool.buffers[index]);
        pthread_mutex_lock(&state->mutex);auto &entry=state->pending[index];
        entry={};entry.active=true;entry.number=frame;entry.deadline_ms=static_cast<long long>(clock_ns()/1000000)+5000;
        pthread_mutex_unlock(&state->mutex);
        std::vector<CaptureRequest> requests;requests.push_back(request);unsigned processed=0;
        uint64_t began=timing_enabled?clock_ns():0;int submitted=process(session,requests,processed);
        uint64_t finished=timing_enabled?clock_ns():0;
        pthread_mutex_lock(&state->mutex);entry.submitted_ns=finished;pthread_mutex_unlock(&state->mutex);
        if(timing_enabled){timing.submit+=finished-began;timing.frames++;}
        settings_needed=false;return !submitted && processed==1;
    };
    pthread_mutex_lock(&state->mutex);state->queued=true;state->queue_timing=timing_enabled;pthread_mutex_unlock(&state->mutex);
    if(!result && !camera_send(control,FCAM_READY,0))result=14;
    for(unsigned i=0;!result && i<depth;i++)if(!submit(i))result=14;
    while(!result && (!camera_stopping || shutter)){
        // Consume each returned buffer once. Newest ready is chosen first for
        // display; while an ACK is outstanding captures continue without ever
        // rewriting the shared image that the GUI is reading.
        for(unsigned budget=0;budget<depth;budget++){
            int selected=-1;PreviewCompletion completed;
            pthread_mutex_lock(&state->mutex);
            for(unsigned i=0;i<depth;i++)if(state->pending[i].active && state->pending[i].ready &&
               (selected<0 || state->pending[i].number>state->pending[selected].number))selected=static_cast<int>(i);
            if(selected>=0){completed=state->pending[selected];state->pending[selected].active=false;state->pending[selected].fence=-1;}
            pthread_mutex_unlock(&state->mutex);
            if(selected<0)break;
            uint64_t fence_began=timing_enabled?clock_ns():0;
            int settled=settle_fence(completed.fence);
            if(timing_enabled){
                timing.fence+=clock_ns()-fence_began;
                if(completed.ready_ns>completed.submitted_ns)timing.wait+=completed.ready_ns-completed.submitted_ns;
            }
            if(settled || completed.fence_error){result=14;break;}
            // A returned ERROR buffer has no image, but its settled fence gives
            // ownership back. Drop isolated errors; never map their pixels.
            // During an admitted shutter only drain them, then take the still.
            if(completed.status==1){
                if(++bad_preview>=3 && !shutter){result=14;break;}
            }else if(completed.status){result=14;break;}
            else bad_preview=0;
            if(!completed.status && !waiting && completed.number>preview && !shutter){
                auto *buffer=preview_pool.buffers[selected];uint64_t began=timing_enabled?clock_ns():0;
                BufferPlanes planes{};int converted=lock(buffer,3,-1,nullptr,&planes);
                if(converted){result=14;break;}
                if(planes.count!=3)converted=-22;
                if(!converted){
                    fcam_plane source[3]{};
                    for(unsigned p=0;p<3;p++){
                        source[p].data=static_cast<const uint8_t*>(planes.planes[p].data);
                        source[p].row_stride=planes.planes[p].row_stride;source[p].pixel_stride=planes.planes[p].pixel_stride;
                        source[p].size=(p?120:240)*source[p].row_stride;
                    }
                    converted=fcam_yuv420_rotate90(source,320,240,pixels,FCAM_WIDTH*FCAM_HEIGHT);
                }
                int fence=-1;int unlocked=unlock(buffer,&fence);int released=settle_fence(fence);
                if(timing_enabled)timing.convert+=clock_ns()-began;
                if(converted || unlocked || released){result=14;break;}
                preview=completed.number;waiting=true;ack_deadline=static_cast<long long>(clock_ns()/1000000)+5000;waiting_since=timing_enabled?clock_ns():0;if(!camera_send(control,FCAM_FRAME,preview)){result=14;break;}
            }
            if(!shutter && !camera_stopping && !submit(static_cast<unsigned>(selected))){result=14;break;}
        }
        if(result || (camera_stopping && !shutter))break;
        unsigned active=0;long long deadline=0;
        pthread_mutex_lock(&state->mutex);
        for(unsigned i=0;i<depth;i++)if(state->pending[i].active){active++;if(!deadline || state->pending[i].deadline_ms<deadline)deadline=state->pending[i].deadline_ms;}
        pthread_mutex_unlock(&state->mutex);
        if(shutter && !active){
            // All preview buffers have returned before reusing the legacy still
            // request path. Their pools stay alive until session close.
            pthread_mutex_lock(&state->mutex);state->queued=false;state->wanted=frame;state->stream=-1;pthread_mutex_unlock(&state->mutex);
            const char *directory=std::getenv("FLIP_CAMERA_PHOTO_DIR");if(!directory)directory="/var/lib/flip/media/DCIM/Camera";
            timespec now{};clock_gettime(CLOCK_REALTIME,&now);struct tm local{};gmtime_r(&now.tv_sec,&local);
            char date[64],path[256];strftime(date,sizeof date,"%Y%m%d_%H%M%S",&local);
            int length=std::snprintf(path,sizeof path,"%s/Photo_%sZ_%09ld.jpg",directory,date,now.tv_nsec);int saved=13;
            if(directory[0]=='/' && length>0 && static_cast<size_t>(length)<sizeof path){
                saved=jpeg_probe(library,session,maximum,orientation,jpeg_usage,jpeg,state,path);frame=state->wanted;settings_needed=true;
                if(!state->buffer_idle)result=14;
                else if(jpeg.buffers[0]){jpeg.release(jpeg.buffers[0]);jpeg.buffers[0]=nullptr;}
            }
            unsigned settled_shot=shutter;shutter=0;
            if(!camera_send(control,FCAM_SAVED,settled_shot,saved,saved?nullptr:path)){result=14;break;}
            if(waiting)ack_deadline=static_cast<long long>(clock_ns()/1000000)+5000;
            if(result || camera_stopping || closing)break;
            pthread_mutex_lock(&state->mutex);state->queued=true;pthread_mutex_unlock(&state->mutex);
            for(unsigned i=0;i<depth;i++)if(!submit(i)){result=14;break;}
            continue;
        }
        long long now=static_cast<long long>(clock_ns()/1000000);
        // A live but stalled GUI must not keep the sensor and CPU running forever.
        if(waiting && !shutter && (!deadline || ack_deadline<deadline))deadline=ack_deadline;
        if(deadline && now>=deadline){result=ETIMEDOUT;break;}
        int timeout=deadline?static_cast<int>(deadline-now):-1;
        pollfd descriptors[3]={{closing?-1:control,POLLIN,0},{stop_fd,POLLIN,0},{state->queue_event,POLLIN,0}};
        int ready=poll(descriptors,3,timeout);
        if(ready<0 && errno==EINTR)continue;
        if(ready<=0){result=ETIMEDOUT;break;}
        if(descriptors[1].revents){
            uint64_t count;while(read(stop_fd,&count,sizeof count)==sizeof count){}
            if(!shutter)break;
            closing=true;
        }
        if(descriptors[0].revents&POLLIN){
            fcam_message command{};ssize_t n=recv(control,&command,sizeof command,MSG_TRUNC);
            if(!n){if(!shutter)break;closing=true;}
            else if(n!=sizeof command || command.magic!=FCAM_MAGIC){result=14;break;}
            else if(command.type==FCAM_CLOSE){if(!shutter)break;closing=true;}
            else if(command.type==FCAM_ACK && command.sequence<=preview){if(command.sequence==preview && waiting){if(timing_enabled)timing.ack+=clock_ns()-waiting_since;waiting=false;}}
            else if(command.type==FCAM_SHUTTER && command.sequence && command.sequence>last_shutter && !shutter){last_shutter=shutter=command.sequence;}
            else {result=14;break;}
        }
        if(descriptors[0].revents&(POLLERR|POLLHUP|POLLNVAL)){
            if(!shutter)break;
            closing=true;
        }
        if(descriptors[2].revents&POLLIN){uint64_t count;while(read(state->queue_event,&count,sizeof count)==sizeof count){}}
    }
    if(timing_enabled){
        auto log=reinterpret_cast<int(*)(int,const char*,const char*,...)>(dlsym(RTLD_DEFAULT,"__android_log_print"));
        if(log)log(5,"FlipCameraTiming","frames=%u submit_us=%llu wait_us=%llu fence_us=%llu convert_us=%llu ack_us=%llu null_settings=%d depth=%u max_buffers=%u",timing.frames,
            static_cast<unsigned long long>(timing.submit/1000),static_cast<unsigned long long>(timing.wait/1000),static_cast<unsigned long long>(timing.fence/1000),
            static_cast<unsigned long long>(timing.convert/1000),static_cast<unsigned long long>(timing.ack/1000),repeat_null,depth,max_inflight);
    }
    if(shutter)camera_send(control,FCAM_SAVED,shutter,result?result:ECHILD);
    if (result) camera_send(control,FCAM_ERROR,frame,result);
    // Request metadata and buffer pools outlive every in-flight request and HAL close.
    camera_stop_fd=-1;::close(stop_fd);munmap(pixels,FCAM_BYTES);return result?14:0;
}

extern "C" int camera_session_probe(void *library,void *device)
{
    using Callback=NSCam::v3::CameraDevice3SessionCallback;
    auto get_session=reinterpret_cast<void(*)(void**,void*)>(dlsym(library,"_ZN5NSCam17CameraDevice3Impl16getDeviceSessionEv"));
    auto open=reinterpret_cast<int(*)(void*,std::shared_ptr<Callback>)>(dlsym(library,"_ZN5NSCam2v324CameraDevice3SessionImpl4openENSt3__110shared_ptrINS0_28CameraDevice3SessionCallbackEEE"));
    auto close=reinterpret_cast<int(*)(void*)>(dlsym(library,"_ZN5NSCam2v324CameraDevice3SessionImpl5closeEv"));
    if (!get_session || !open || !close) {std::fputs("camera session symbols missing\n",stderr);return 7;}
    void *session=nullptr;get_session(&session,device);
    if (!session) {std::fputs("camera session unavailable\n",stderr);return 7;}
    auto callbacks=std::make_shared<Callback>();
    auto state=std::make_shared<FrameState>();
    if(std::getenv("FLIP_CAMERA_TIMING")){
        auto characteristics=reinterpret_cast<const void*(*)(void*)>(dlsym(library,"_ZN5NSCam17CameraDevice3Impl24getCameraCharacteristicsEv"));
        if(characteristics)trace_fps(characteristics(device),"available");
    }
    callbacks->results=[state](auto& results){
        for (const auto &r:results) {
            std::printf("camera result frame %u partial %u outputs %u\n",r.frame,r.partial,static_cast<unsigned>(r.output.size()));
            for (const auto &b:r.output) {
                receive_buffer(*state,r.frame,b);
            }
        }
    };
    callbacks->notify=[](const auto&){std::puts("camera session: notification");};
    callbacks->request_buffers=[](const auto&,auto*){return -38;};
    callbacks->return_buffers=[](const auto&){return 0;};
    std::puts("camera session: opening");
    int result=open(session,callbacks);std::printf("camera session open %d\n",result);
    if (result) return 8;
    int configured=0;BufferPool pool,jpeg_pool;
    if (std::getenv("FLIP_CAMERA_CONFIG")) {
        auto configure=reinterpret_cast<int(*)(void*,const NSCam::v3::StreamConfiguration&,NSCam::v3::HalStreamConfiguration&)>(
            dlsym(library,"_ZN5NSCam2v324CameraDevice3SessionImpl16configureStreamsERKNS0_19StreamConfigurationERNS0_22HalStreamConfigurationE"));
        if (!configure) {close(session);return 10;}
        NSCam::v3::StreamConfiguration config{};config.counter=1;
        NSCam::v3::Stream stream{};stream.width=320;stream.height=240;stream.format=35;stream.usage=0x20003;stream.dataspace=0x08c20000;
        config.streams.push_back(stream);
        int32_t jpeg_maximum=0,orientation=0;
        bool interactive=std::getenv("FLIP_CAMERA_CONTROL_FD")!=nullptr;
        if (std::getenv("FLIP_CAMERA_JPEG") || interactive) {
            if (!characteristic_integer(library,device,458760,jpeg_maximum) || jpeg_maximum<8 || jpeg_maximum>16*1024*1024 ||
                !characteristic_integer(library,device,917518,orientation)) {close(session);return 13;}
            NSCam::v3::Stream jpeg{};jpeg.id=1;jpeg.width=1600;jpeg.height=1200;jpeg.format=33;
            jpeg.usage=0x20003;jpeg.dataspace=0x08c20000;jpeg.buffer_size=jpeg_maximum;config.streams.push_back(jpeg);
        }
        NSCam::v3::HalStreamConfiguration output{};
        std::puts("camera session: configuring YUV preview");
        configured=configure(session,config,output);
        std::printf("camera configure %d streams %u\n",configured,static_cast<unsigned>(output.streams.size()));
        for (const auto &s:output.streams) std::printf("camera stream %d format %d buffers %u usage %llu/%llu\n",
            s.id,s.format,s.max_buffers,static_cast<unsigned long long>(s.producer_usage),static_cast<unsigned long long>(s.consumer_usage));
        if (!configured && std::getenv("FLIP_CAMERA_BUFFERS") && !output.streams.empty() && output.streams[0].id==0)
            configured=buffer_probe(output.streams[0].producer_usage|output.streams[0].consumer_usage|3,pool);
        if (!configured && std::getenv("FLIP_CAMERA_FRAME") && pool.buffers[0])
            configured=capture_probe(library,session,pool.buffers[0],state);
        if (!configured && interactive && pool.buffers[0] && output.streams.size()==2 && output.streams[1].id==1)
            configured=camera_service(library,session,pool,output.streams[0].max_buffers,jpeg_maximum,orientation,
                output.streams[1].producer_usage|output.streams[1].consumer_usage,jpeg_pool,state);
        else if (!configured && jpeg_maximum && output.streams.size()==2 && output.streams[1].id==1)
            configured=jpeg_probe(library,session,jpeg_maximum,orientation,
                output.streams[1].producer_usage|output.streams[1].consumer_usage,jpeg_pool,state,std::getenv("FLIP_CAMERA_JPEG"));
    }
    result=close(session);std::printf("camera session close %d\n",result);
    return result?9:configured?10:0;
}
