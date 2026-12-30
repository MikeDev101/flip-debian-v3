/* The camera producer's photo processing on given frames, for tests/test_camera_isp.py:
 *   camera_isp OUT.jpg GAIN RED BLUE FRAMES.raw        a photo from SRGGB8 frames, one after the other
 *   camera_isp OUT.jpg ideal RED BLUE YCC.f32          the same colours from perfect planes (Y, B-Y, R-Y; balanced); ideal-turned: upside down */
#define FLIP_CAMERA_V4L2_TEST
#include "../build/tools/flip-camera-v4l2.c"
#undef main
int main(int argc,char **argv)
{
    static struct isp p;static uint8_t line[H*3];unsigned char *jpeg;unsigned long size;const size_t n=(size_t)W*H;
    if(argc!=6)return 2;
    bool ideal=!strncmp(argv[2],"ideal",5);double gain=ideal?1:atof(argv[2]);
    isp_init(&p);p.turned=!strcmp(argv[2],"ideal-turned");p.r=atof(argv[3]);p.b=atof(argv[4]);p.black=black_level(gain);p.shadow=shadow_level(gain);
    FILE *f=fopen(argv[5],"rb");float *plane=malloc(3*n*sizeof *plane);if(!f || !plane)return 2;
    if(ideal) {
        if(fread(plane,sizeof *plane,3*n,f)!=3*n)return 2;
        encode(&p,plane,plane+n,plane+2*n,line,&jpeg,&size);
    } else {
        struct burst k={.gain=gain,.black=p.black,.want=burst_frames(gain)};
        while(k.frames<k.want && (k.frame[k.frames]=malloc(n)) && fread(k.frame[k.frames],1,n,f)==n)k.frames++;
        long long start=now_ms();if(!k.frames || burst_merge(&k,plane))return 1;
        long long merged=now_ms();
        if(photo_jpeg(&p,plane,noise_shot(gain)/(float)k.frames,noise_read(gain)/sqrtf((float)k.frames),&jpeg,&size))return 1;
        fprintf(stderr,"%u frames: merge %lld ms, photo %lld ms\n",k.frames,merged-start,now_ms()-merged);
    }
    FILE *o=fopen(argv[1],"wb");return o && fwrite(jpeg,1,size,o)==size && !fclose(o)?0:1;
}
