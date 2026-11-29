/* The real session loop and callback receiver, with an asynchronous simulated
 * HAL. No stock library or hardware is involved in this test. */
#include <fcntl.h>
#include <dlfcn.h>
static void *pipeline_dlopen(const char*,int);
#define dlopen pipeline_dlopen
#include <cstdarg>
#include <poll.h>
static int pipeline_poll(struct pollfd*,nfds_t,int);
#define poll pipeline_poll
static int pipeline_fcntl(int,int,...);
#define fcntl pipeline_fcntl
#define fcam_store_jpeg pipeline_store
#define FLIP_CAMERA_SESSION_TEST
#include "../build/tools/flip-camera-session.cpp"
#undef fcam_store_jpeg
#undef fcntl
#undef poll
#undef dlopen
extern "C" int fcam_store_jpeg(const char*,const void*,size_t);
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <thread>
#include <sys/ioctl.h>
#include <dirent.h>

struct HardwareBuffer {NativeHandle handle{12,0,0};bool jpeg=false,bad=false;unsigned char y[320*240],u[160*120],v[160*120];};
static std::shared_ptr<FrameState> fake_state;
static std::mutex fake_mutex;
static std::condition_variable fake_changed;
static std::deque<NSCam::v3::CaptureRequest> fake_requests;
static std::atomic<unsigned> submitted{0},completed{0},locks{0},peak{0};
static bool occupied[3]{},finished=false;
static std::atomic<bool> frozen{false},blocked{false},service_done{false};
static std::string scenario;
static std::atomic<bool> still_fenced{false},drain_errors{false},unknown_returned{false};
static std::atomic<unsigned> duplicate_interruptions{0},cpu_pending{0};
static std::vector<std::thread> cpu_fences;
static void *pipeline_dlopen(const char *name,int flags)
{
    assert(!strcmp(name,"libnativewindow.so") || !strcmp(name,"libcamera_metadata.so"));
    return ::dlopen(nullptr,flags); /* exported asynchronous stand-in HAL */
}
static int pipeline_poll(struct pollfd *fds,nfds_t count,int timeout)
{
    if(scenario=="fence-poll-error" && count==1){fds[0].revents=POLLIN|POLLERR;return 1;}
    if(scenario=="fence-wait-interrupted" && count==1){
        std::this_thread::sleep_for(std::chrono::milliseconds(40));errno=EINTR;return -1;
    }
    return ::poll(fds,count,timeout);
}
static int pipeline_fcntl(int fd,int command,...)
{
    if(command==F_DUPFD_CLOEXEC){
        va_list args;va_start(args,command);int minimum=va_arg(args,int);va_end(args);
        if(scenario=="preview-fence-dup-failure" || scenario=="shutter-fence-dup-failure") {errno=EMFILE;return -1;}
        if(scenario=="fence-dup-interrupted" && duplicate_interruptions++==0){errno=EINTR;return -1;}
        return ::fcntl(fd,command,minimum);
    }
    return ::fcntl(fd,command);
}

extern "C" int pipeline_store(const char *path,const void *bytes,size_t size)
{
    if(scenario=="shutter-write-failure"){errno=ENOSPC;return -1;}
    int result=fcam_store_jpeg(path,bytes,size);
    return !result && scenario=="shutter-unconfirmed"?1:result;
}
extern "C" const NativeHandle *AHardwareBuffer_getNativeHandle(const HardwareBuffer *buffer){return &buffer->handle;}
extern "C" int AHardwareBuffer_lockPlanes(HardwareBuffer *buffer,uint64_t,int,const void*,BufferPlanes *planes)
{
    std::lock_guard<std::mutex> guard(fake_mutex);
    for(auto& request:fake_requests)assert(request.output[0].buffer!=&buffer->handle);
    assert(!buffer->bad);planes->count=3;planes->planes[0]={buffer->y,1,320};planes->planes[1]={buffer->u,1,160};planes->planes[2]={buffer->v,1,160};
    locks++;return 0;
}
extern "C" int AHardwareBuffer_unlock(HardwareBuffer *buffer,int *fence)
{
    *fence=-1;
    if(scenario.find("allocation-unlock-")==0 || scenario.find("probe-unlock-")==0){
        int fd=eventfd(0,EFD_CLOEXEC|EFD_NONBLOCK);assert(fd>=0);*fence=fd;cpu_pending++;
        cpu_fences.emplace_back([fd]{
            std::this_thread::sleep_for(std::chrono::milliseconds(35));cpu_pending--;
            if(scenario.find("timeout")==std::string::npos){uint64_t one=1;assert(write(fd,&one,8)==8);}
        });
    }
    return buffer->jpeg && scenario=="shutter-unlock-failure"?-EIO:0;
}
extern "C" int AHardwareBuffer_allocate(const BufferDescription *description,HardwareBuffer **out){assert(!cpu_pending);*out=new HardwareBuffer{};(*out)->jpeg=description->format==33;return 0;}
extern "C" void AHardwareBuffer_describe(const HardwareBuffer*,BufferDescription *out){*out={};out->width=320;out->height=240;out->format=35;}
extern "C" void AHardwareBuffer_release(HardwareBuffer *buffer){assert(service_done || fake_state->buffer_idle);assert(!buffer->jpeg || !still_fenced);assert(!cpu_pending);delete buffer;}
extern "C" int AHardwareBuffer_lock(HardwareBuffer *buffer,uint64_t,int,const void*,void **bytes){assert(!still_fenced);*bytes=buffer->y;return 0;}
extern "C" size_t get_camera_metadata_entry_count(const void*){return 0;}
extern "C" size_t get_camera_metadata_data_count(const void*){return 0;}
extern "C" void *allocate_camera_metadata(size_t,size_t){return new int(2);}
extern "C" int append_camera_metadata(void*,const void*){return 0;}
extern "C" void free_camera_metadata(void *data){assert(service_done || fake_state->buffer_idle);assert(!still_fenced);delete static_cast<int*>(data);}
extern "C" int find_camera_metadata_entry(void*,uint32_t,MetadataEntry*){return -ENOENT;}
extern "C" int add_camera_metadata_entry(void*,uint32_t,const void*,size_t){return 0;}
extern "C" int update_camera_metadata_entry(void*,size_t,const void*,size_t,MetadataEntry*){return 0;}
extern "C" const void *fake_defaults(void*,int) asm("_ZN5NSCam2v324CameraDevice3SessionImpl31constructDefaultRequestSettingsENS0_15RequestTemplateE");
extern "C" const void *fake_defaults(void*,int){static int settings=1;return &settings;}
extern "C" int fake_process(void*,const std::vector<NSCam::v3::CaptureRequest>&,unsigned&)
 asm("_ZN5NSCam2v324CameraDevice3SessionImpl21processCaptureRequestERKNSt3__16vectorINS0_14CaptureRequestENS2_9allocatorIS4_EEEERj");
extern "C" int fake_process(void*,const std::vector<NSCam::v3::CaptureRequest>& requests,unsigned& count)
{
    assert(!unknown_returned);assert(requests.size()==1);auto request=requests[0];assert(request.output.size()==1);
    if(scenario=="submit-error"){count=0;return -EINVAL;}
    std::lock_guard<std::mutex> guard(fake_mutex);
    if(request.output[0].stream_id==1)assert(!std::count(occupied,occupied+3,true));
    unsigned slot=request.output[0].buffer_id-1;assert(slot<3 && !occupied[slot]);occupied[slot]=true;
    fake_requests.push_back(request);submitted++;
    peak=std::max(peak.load(),static_cast<unsigned>(std::count(occupied,occupied+3,true)));
    assert(peak<=3);count=1;fake_changed.notify_all();return 0;
}
static void hardware()
{
    for(;;){
        NSCam::v3::CaptureRequest request;
        {
            std::unique_lock<std::mutex> guard(fake_mutex);
            fake_changed.wait(guard,[]{return finished || !fake_requests.empty();});
            if(finished && fake_requests.empty())return;
            if(scenario=="reverse"){request=fake_requests.back();fake_requests.pop_back();}
            else {request=fake_requests.front();fake_requests.pop_front();}
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(15));
        if(frozen){blocked=true;while(frozen)std::this_thread::sleep_for(std::chrono::milliseconds(1));blocked=false;}
        auto result=request.output[0];auto *buffer=reinterpret_cast<HardwareBuffer*>(const_cast<NativeHandle*>(result.buffer));
        memset(buffer->y,30+request.frame%100,sizeof buffer->y);memset(buffer->u,128,sizeof buffer->u);memset(buffer->v,128,sizeof buffer->v);
        if(result.stream_id==1){
            // A deliberately tiny marker stream exercises the real JPEG publication
            // path; decoder/image quality is checked separately on real hardware.
            unsigned char bytes[16]={255,216,1,2,3,4,5,6,7,8,9,10,11,12,255,217};memcpy(buffer->y,bytes,16);
            struct Footer{uint16_t id,pad;uint32_t size;} footer{255,0,16};memcpy(buffer->y+1024-sizeof footer,&footer,sizeof footer);
        }
        result.status=scenario=="result-error" || (scenario=="isolated-error" && request.frame%4==1) ||
            (scenario=="error-burst" && request.frame<=2) || (drain_errors && result.stream_id==0)?1:
            scenario=="unknown-result-status"?-5:0;
        if(result.status==-5)unknown_returned=true;
        buffer->bad=result.status!=0;
        if(result.stream_id==1)drain_errors=false;
        int fence=-1;
        if(((scenario=="fence" || scenario=="preview-fence-dup-failure" || scenario=="fence-dup-interrupted" || scenario=="fence-wait-interrupted" || scenario=="fence-poll-error") && result.stream_id==0) || ((scenario=="shutter-fence-error" || scenario=="shutter-fence-dup-failure") && result.stream_id==1)){fence=eventfd(0,EFD_CLOEXEC|EFD_NONBLOCK);assert(fence>=0);result.release.type=0;result.release.fd=fence;}
        if(result.stream_id==1 && fence>=0)still_fenced=true;
        {
            std::lock_guard<std::mutex> guard(fake_mutex);occupied[result.buffer_id-1]=false;
            receive_buffer(*fake_state,request.frame,result);completed++;
            // A stale duplicate must not wake/reuse the buffer twice.
            receive_buffer(*fake_state,request.frame,result);
        }
        if(fence>=0){unsigned before=locks;std::this_thread::sleep_for(std::chrono::milliseconds(35));assert(locks==before);uint64_t one=1;if(scenario!="shutter-fence-error")assert(write(fence,&one,8)==8);close(fence);if(result.stream_id==1)still_fenced=false;}
    }
}
static fcam_message receive(int fd)
{
    pollfd descriptor{fd,POLLIN,0};assert(poll(&descriptor,1,6500)>0);
    fcam_message message{};assert(recv(fd,&message,sizeof message,MSG_TRUNC)==sizeof message);
    assert(message.magic==FCAM_MAGIC);return message;
}
int main(int argc,char **argv)
{
    assert(argc==2);scenario=argv[1];alarm(10);
    unsetenv("FLIP_CAMERA_PIPELINE");
    if(scenario=="invalid-depth" || scenario=="hal-limit" || scenario=="single")setenv("FLIP_CAMERA_PIPELINE",scenario=="invalid-depth"?"4":scenario=="single"?"1":"3",1);
    unsetenv("FLIP_CAMERA_PREVIEW_FPS");unsetenv("FLIP_CAMERA_NULL_SETTINGS");unsetenv("FLIP_CAMERA_TIMING");
    int pair[2];assert(socketpair(AF_UNIX,SOCK_SEQPACKET,0,pair)==0);
    int memory=memfd_create("camera-pipeline-test",MFD_ALLOW_SEALING);assert(memory>=0);
    assert(ftruncate(memory,FCAM_BYTES)==0 && fcntl(memory,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK)==0);
    auto *pixels=static_cast<unsigned char*>(mmap(nullptr,FCAM_BYTES,PROT_READ,MAP_SHARED,memory,0));assert(pixels!=MAP_FAILED);
    std::string control=std::to_string(pair[1]),shared=std::to_string(memory);
    setenv("FLIP_CAMERA_CONTROL_FD",control.c_str(),1);setenv("FLIP_CAMERA_PIXELS_FD",shared.c_str(),1);
    HardwareBuffer buffers[3]{};BufferPool pool,jpeg;for(unsigned i=0;i<3;i++)pool.buffers[i]=&buffers[i];
    fake_state=std::make_shared<FrameState>();
    if(scenario.find("allocation-unlock-")==0 || scenario.find("probe-unlock-")==0){
        int probe;
        if(scenario.find("allocation-")==0){
            BufferPool allocated;probe=buffer_probe(3,allocated);
            assert(!cpu_pending);service_done=true;
        }else{
            setenv("FLIP_CAMERA_FRAMES","1",1);
            std::thread worker(hardware);probe=capture_probe(nullptr,nullptr,pool.buffers[0],fake_state);
            assert(!cpu_pending);
            {std::lock_guard<std::mutex> guard(fake_mutex);finished=true;fake_changed.notify_all();}
            worker.join();service_done=true;
        }
        for(auto& thread:cpu_fences)thread.join();
        assert(scenario.find("timeout")!=std::string::npos?probe!=0:probe==0);
        printf("pipeline %s: CPU unlock fence OK\n",scenario.c_str());return 0;
    }
    std::thread worker(hardware);int result=-1;
    std::thread service([&]{result=camera_service(nullptr,nullptr,pool,scenario=="hal-limit"?2:3,1024,90,3,jpeg,fake_state);service_done=true;});
    bool still_fence_failure=scenario=="shutter-fence-error" || scenario=="shutter-fence-dup-failure";
    bool error=scenario=="invalid-depth" || scenario=="hal-limit" || scenario=="submit-error" || scenario=="result-error" || scenario=="preview-fence-dup-failure" || scenario=="fence-wait-interrupted" || scenario=="fence-poll-error" || scenario=="unknown-result-status";
    auto message=receive(pair[0]);
    if(message.type==FCAM_READY)message=receive(pair[0]);
    if(error)assert(message.type==FCAM_ERROR);
    else {
        assert(message.type==FCAM_FRAME);auto previous=message.sequence;std::vector<unsigned char> held(pixels,pixels+FCAM_BYTES);
        std::this_thread::sleep_for(std::chrono::milliseconds(230));
        assert(!memcmp(held.data(),pixels,FCAM_BYTES));assert(submitted>=4);
        if(scenario.find("shutter")==0){
            frozen=true;while(!blocked)std::this_thread::sleep_for(std::chrono::milliseconds(1));
            assert(camera_send(pair[0],FCAM_SHUTTER,1));
            // Wait until the real loop has consumed SHUTTER, while the simulated
            // hardware holds the preview drain open. Then inject the interruption.
            int queued=1;while(queued){assert(ioctl(pair[1],FIONREAD,&queued)==0);std::this_thread::sleep_for(std::chrono::milliseconds(1));}
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
            if(scenario=="shutter-close" || scenario=="shutter-drain-error-close")assert(camera_send(pair[0],FCAM_CLOSE,0));
            if(scenario=="shutter-terminate" || scenario=="shutter-drain-error-terminate")raise(SIGTERM);
            if(scenario=="shutter-disconnect")close(pair[0]);
            if(scenario.find("shutter-drain-error")==0)drain_errors=true;
            frozen=false;
            if(scenario!="shutter-disconnect"){
                message=receive(pair[0]);int expected=scenario=="shutter-unconfirmed"?EINPROGRESS:scenario=="shutter-write-failure"?ENOSPC:still_fence_failure?13:0;
                assert(message.type==FCAM_SAVED && message.sequence==1 && message.status==expected);
                if(!expected){struct stat photo;assert(!stat(message.path,&photo) && photo.st_size==16 && (photo.st_mode&0777)==0600);}
                if(scenario=="shutter" || scenario=="shutter-drain-error" || scenario=="shutter-unconfirmed" || scenario=="shutter-write-failure"){
                    assert(camera_send(pair[0],FCAM_ACK,previous));message=receive(pair[0]);
                    assert(message.type==FCAM_FRAME && message.sequence>previous+1);assert(camera_send(pair[0],FCAM_CLOSE,0));
                }
            }
        }
        else if(scenario=="no-ack"){message=receive(pair[0]);assert(message.type==FCAM_ERROR && message.status==ETIMEDOUT);}
        else if(scenario=="terminate")raise(SIGTERM);
        else if(scenario=="disconnect")close(pair[0]);
        else {
            for(unsigned i=0;i<5;i++){
                assert(camera_send(pair[0],FCAM_ACK,previous));message=receive(pair[0]);
                assert(message.type==FCAM_FRAME && message.sequence>previous);previous=message.sequence;
            }
            assert(camera_send(pair[0],FCAM_CLOSE,0));
        }
    }
    service.join();{std::lock_guard<std::mutex> guard(fake_mutex);finished=true;fake_changed.notify_all();}worker.join();
    assert((error || scenario=="no-ack" || scenario=="shutter-disconnect" || scenario=="shutter-unlock-failure" || still_fence_failure)?result!=0:result==0);assert(peak<=(scenario=="single"?1u:3u));if(!error)assert(peak==(scenario=="single"?1u:3u));
    close(pair[1]);if(scenario!="disconnect" && scenario!="shutter-disconnect")close(pair[0]);close(memory);munmap(pixels,FCAM_BYTES);
    if(scenario.find("shutter")==0){
        unsigned photos=0;const char *dir=getenv("FLIP_CAMERA_PHOTO_DIR");assert(dir);DIR *listing=opendir(dir);assert(listing);
        while(auto *entry=readdir(listing))if(strstr(entry->d_name,".jpg"))photos++;
        closedir(listing);assert(photos==((scenario=="shutter-write-failure" || still_fence_failure)?0u:1u));
    }
    fake_state.reset();printf("pipeline %s: submitted %u completed %u peak %u locks %u OK\n",scenario.c_str(),submitted.load(),completed.load(),peak.load(),locks.load());
}
