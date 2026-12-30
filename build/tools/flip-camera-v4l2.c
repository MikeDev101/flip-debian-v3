/* Camera producer for a Linux camera (V4L2): the Vortex V3's C2599 through vortex-camsv (SRGGB8 1600x1200).
 * Started by flip-camera (FLIP_CAMERA_V4L2) with the control socket and the preview memfd in FLIP_CAMERA_CONTROL_FD
 * and FLIP_CAMERA_PIXELS_FD; speaks flip-camera-protocol.h like the stock producer: READY, then a FRAME per
 * preview (the next only after its ACK), SAVED for each SHUTTER, ends at CLOSE or SIGTERM.
 * Image processing: black level (by gain), white balance from neutral areas, colour matrix with saturation, tone
 * curve, and an exposure/gain/frame-length loop on the sensor's own controls. Photos: several frames laid over
 * each other and averaged, edge-directed demosaic, noise reduction with sharpening, full resolution, upright, JPEG. */
#define _GNU_SOURCE
#include "flip-camera-protocol.h"
#include "flip-camera-store.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <jpeglib.h>            /* after stdio.h, which it needs */
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define W 1600u
#define H 1200u
#define NBUF 4u
#define FULL 239.0f           /* white above black, 8-bit output */
#define BURST_MAX 6u          /* frames averaged into a photo at high gain */
/* The noise of one frame, measured on still scenes at 1x and 8x (2026-12-23): variance NOISE_SHOT*gain*signal +
 * (NOISE_FLOOR+NOISE_READ*gain)^2 in 8-bit units above black. The rest was tuned on a scene with a known answer that has
 * this noise, a moving hand and faulty pixels (tests/test_camera_isp.py), and looked at on real frames. */
#define NOISE_SHOT 0.10f
#define NOISE_READ 0.17f
#define NOISE_FLOOR 0.3f
#define TILE_BETTER 90         /* percent: a tile moves by itself only if it then fits this much better */
#define DEFECT_SPREAD 0.5f     /* a faulty pixel: beyond its neighbours by this share of their own spread, */
#define DEFECT_NOISE 6.0f      /* by the root of this many noise variances, */
#define DEFECT_BESIDE 0.3f     /* and the other colours beside it follow by less than this share */
#define DETAIL_SHARE {0.6f,0.3f,0.15f}
#define DETAIL_RAISE {1.0f,0.5f,0.0f}
#define DETAIL_STRICT 1.5f
#define ACK_MS 5000           /* as the stock producer: a GUI that stops answering ends the session */
#define AE_TARGET 46.0        /* mean green above black, linear: mid grey after gamma */
#define AE_EVERY 3u           /* frames between exposure changes: the sensor applies them a frame or two late */

#ifdef FLIP_CAMERA_V4L2_TEST  /* host tests: the image processing only */
#define main producer_main
#endif

struct sensor {int fd;struct v4l2_queryctrl exposure,gain,vblank;double e,g,emax_base;int vb;bool has_vblank;};
static long long now_ms(void) {struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000LL+t.tv_nsec/1000000;}
static int xioctl(int fd,unsigned long request,void *arg)
{
    int r;do r=ioctl(fd,request,arg);while(r<0 && errno==EINTR);return r;
}
/* The video4linux node whose name file says NAME (driver or subdev name prefix). */
static int open_named(const char *prefix,const char *name)
{
    DIR *d=opendir("/sys/class/video4linux");if(!d)return -1;
    struct dirent *e;int fd=-1;
    while(fd<0 && (e=readdir(d))) {
        if(strncmp(e->d_name,prefix,strlen(prefix)))continue;
        char path[300],text[64]={0};snprintf(path,sizeof path,"/sys/class/video4linux/%s/name",e->d_name);
        FILE *f=fopen(path,"r");if(!f)continue;
        bool match=fgets(text,sizeof text,f) && !strncmp(text,name,strlen(name));fclose(f);
        if(!match)continue;
        snprintf(path,sizeof path,"/dev/%s",e->d_name);fd=open(path,O_RDWR|O_NONBLOCK|O_CLOEXEC);
    }
    closedir(d);return fd;
}
static void sensor_apply(struct sensor *s)
{
    struct v4l2_control c={.id=V4L2_CID_EXPOSURE,.value=(int)lround(s->e)};xioctl(s->fd,VIDIOC_S_CTRL,&c);
    c=(struct v4l2_control){.id=V4L2_CID_ANALOGUE_GAIN,.value=(int)lround(s->g)};xioctl(s->fd,VIDIOC_S_CTRL,&c);
}
/* The C2599's black level in 8-bit output rises with the analogue gain: 16.0 at low gain, 16.6 at 8x (lens-down
 * frames on the phone, 2026-12-24). Left at 16, the remainder was lifted by the white balance into purple shadows. */
static float black_level(double gain_x)
{
    return 16.0f+0.65f*(float)((gain_x<1?1:gain_x>8?8:gain_x)-1)/7.0f;
}
/* Below this (linear, above black) colour fades to grey: four times the read noise at this gain (sd 1.8 at 8x). */
static float shadow_level(double gain_x)
{
    return 4.0f*(0.4f+0.18f*(float)(gain_x<1?1:gain_x));
}
/* Exposure first (no noise), then gain; the product moves by at most 2x per step. In dim light, with the gain at
 * its maximum, the frame is lengthened (vertical blanking) for a longer exposure, down to half the frame rate
 * (15 fps): twice the light, as phones do indoors. Back to full rate as soon as the light allows. */
static void sensor_frame_length(struct sensor *s,double total)
{
    if(!s->has_vblank)return;
    double need=total/s->gain.maximum-s->emax_base;
    int vb=s->vblank.minimum+(need>0?(int)lround(need):0);
    int longest=s->vblank.minimum+(int)s->emax_base;
    vb=vb>longest?longest:vb>s->vblank.maximum?s->vblank.maximum:vb;
    if(abs(vb-s->vb)<=(int)(s->emax_base/50) && !(vb==s->vblank.minimum && s->vb!=vb))return;
    struct v4l2_control c={.id=V4L2_CID_VBLANK,.value=vb};
    if(xioctl(s->fd,VIDIOC_S_CTRL,&c))return;
    s->vb=vb;xioctl(s->fd,VIDIOC_QUERYCTRL,&s->exposure);      /* the driver moves the exposure limit with it */
}
static void sensor_expose(struct sensor *s,double mean,double clipped)
{
    double factor=AE_TARGET/(mean<1?1:mean);
    if(clipped>0.04 && factor>0.7)factor=0.7;          /* highlights blown: come down even if the mean is low */
    if(factor>0.92 && factor<1.08)return;
    factor=factor<0.5?0.5:factor>2?2:factor;
    double total=s->e*s->g*factor;
    sensor_frame_length(s,total);
    double emax=s->exposure.maximum,emin=s->exposure.minimum;
    double gmin=s->gain.minimum,gmax=s->gain.maximum;
    s->e=total/gmin;if(s->e>emax)s->e=emax;if(s->e<emin)s->e=emin;
    s->g=total/s->e;if(s->g<gmin)s->g=gmin;if(s->g>gmax)s->g=gmax;
    sensor_apply(s);
}

/* Colour: white balance gains, then a colour matrix (the sensor's raw colours are pale: its filters overlap), then
 * the tone curve. No stock tuning could be recovered (it is compiled into a stripped vendor library), so the matrix
 * is a moderate one, rows summing to 1 so that neutral stays neutral, checked by eye on frames from the phone. */
#define TONE_STEPS 4096
static const float LUMA[3]={0.2126f,0.7152f,0.0722f};
struct isp {double r,b;bool turned;float black,shadow,ccm[3][3];uint8_t tone[TONE_STEPS];};
static const float CCM[3][3]={{1.45f,-0.32f,-0.13f},{-0.22f,1.42f,-0.20f},{-0.05f,-0.40f,1.45f}};
static void isp_init(struct isp *p)
{
    p->r=1.2;p->b=1.4;p->turned=false;p->black=16;p->shadow=1;                     /* a neutral start (white LED: 1.25, 1.26); the balance takes over */
    /* Saturation folded into the matrix: S*CCM, S = s*I + (1-s)*(each row the luma weights). Rows still sum to 1
     * (neutral stays neutral) and brightness is unchanged; no cost per pixel. Default 1.3, owner's taste after the
     * first on-phone photos; a line saturation=X (0.5 to 2) in /etc/flip/camera.conf overrides it. */
    float sat=1.3f;
    FILE *conf=fopen("/etc/flip/camera.conf","r");
    if(conf) {
        char line[128];float v;
        while(fgets(line,sizeof line,conf))if(sscanf(line," saturation = %f",&v)==1 && v>=0.5f && v<=2.0f)sat=v;
        fclose(conf);
    }
    for(unsigned i=0;i<3;i++)for(unsigned j=0;j<3;j++) {
        float sum=0;
        for(unsigned k=0;k<3;k++)sum+=((i==k?sat:0)+(1-sat)*LUMA[k])*CCM[k][j];
        p->ccm[i][j]=sum;
    }
    /* sRGB curve with a slight S around mid grey: shadows not lifted into noise, highlights rolled off */
    for(unsigned i=0;i<TONE_STEPS;i++) {
        double x=(double)i/(TONE_STEPS-1),y=x<=0.0031308?12.92*x:1.055*pow(x,1/2.4)-0.055;
        y=y*y*(3-2*y)*0.15+y*0.85;                       /* 15% smoothstep: a little contrast in the mid tones */
        p->tone[i]=(uint8_t)lround(255*(y<0?0:y>1?1:y));
    }
}
/* linear RGB above black (0..FULL) -> display byte, through white balance and the colour matrix. TOP is the
 * largest raw value behind the pixel: where the sensor clipped, the balance gains would tint it (a clipped white
 * turns pink or blue), so from 90% of full scale up the pixel fades to its own brightest channel, white at clip.
 * TOP comes from smoothed values (patch averages, denoised planes): per-pixel noise would speckle the fade. */
#define LINE 320u                                        /* pixels at a time: few enough for the first cache */
static void colors(const struct isp *p,const float *restrict r,const float *restrict g,const float *restrict b,const float *restrict top,unsigned n,uint8_t (*restrict out)[3])
{
    const float full=FULL,scale=(TONE_STEPS-1)/full,wr=(float)p->r,wb=(float)p->b,shade=1/p->shadow;
    const float (*m)[3]=p->ccm;static int32_t step[3][LINE];
    for(unsigned i=0;i<n;i++) {
        float x=r[i]*wr,y=g[i],z=b[i]*wb;
        float u=m[0][0]*x+m[0][1]*y+m[0][2]*z,v=m[1][0]*x+m[1][1]*y+m[1][2]*z,w=m[2][0]*x+m[2][1]*y+m[2][2]*z;
        /* Near black the colour is mostly noise, and the noisiest channels (blue under warm light, amplified 2-3x by the
         * balance) would be lifted by the clamp at zero into a purple cast: fade the colour out below SHADOW. */
        float grey=LUMA[0]*u+LUMA[1]*v+LUMA[2]*w,fade=grey*shade;fade=fade<0?0:fade;fade=fade>1?1:fade;
        u=grey+(u-grey)*fade;v=grey+(v-grey)*fade;w=grey+(w-grey)*fade;
        float hi=u>v?u:v;hi=hi>w?hi:w;hi=hi>0?hi:0;
        float t=(top[i]-0.9f*full)*(1/(0.1f*full));t=t<0?0:t;t=t>1?1:t;
        u=(u+(hi-u)*t)*scale;v=(v+(hi-v)*t)*scale;w=(w+(hi-w)*t)*scale;
        const float last=TONE_STEPS-1;
        u=u<0?0:u;v=v<0?0:v;w=w<0?0:w;u=u>last?last:u;v=v>last?last:v;w=w>last?last:w;
        step[0][i]=(int32_t)u;step[1][i]=(int32_t)v;step[2][i]=(int32_t)w;
    }
    for(unsigned i=0;i<n;i++)for(unsigned c=0;c<3;c++)out[i][c]=p->tone[step[c][i]];
}
/* Out of the driver's buffers, which are uncached: every load goes to the memory chip, so the widest there is.
 * Read a byte at a time they gave 4 previews a second (2026-12-29). */
static void fetch(uint8_t *to,const uint8_t *from,size_t bytes)
{
#ifdef __aarch64__
    for(;bytes>=64;bytes-=64,to+=64,from+=64)
        __asm__ volatile("ldnp q0,q1,[%1]\n ldnp q2,q3,[%1,#32]\n stp q0,q1,[%0]\n stp q2,q3,[%0,#32]"::"r"(to),"r"(from):"v0","v1","v2","v3","memory");
#endif
    memcpy(to,from,bytes);
}
/* Preview: 240x320 upright (the sensor lies a quarter turn anticlockwise: turn clockwise). Each pixel averages the
 * four Bayer cells inside its 5x5 patch (half the noise of one cell). The same averages feed exposure and white
 * balance: the balance from near-neutral, unclipped patches only (grey world is fooled by a coloured scene). */
struct stats {double g,clipped,r_gain,b_gain;bool judged;};
static float patch[FCAM_WIDTH*FCAM_HEIGHT][3];     /* the preview's averages, for the white balance's second pass */
static struct stats preview(const struct isp *p,const uint8_t *raw,uint32_t *out,bool judge)
{
    struct stats s={0};unsigned n=0,clip=0,used=0;double gr=0,gg=0,gb=0;
    /* JUDGE: measure the light too. Along the sensor's rows, which are the screen's columns: across them every pixel misses the cache */
    for(unsigned col=0;col<FCAM_WIDTH;col++) {
        static float r[FCAM_HEIGHT],g[FCAM_HEIGHT],b[FCAM_HEIGHT],top[FCAM_HEIGHT];uint8_t c[FCAM_HEIGHT][3];
        unsigned y=((FCAM_WIDTH-1-col)*H/FCAM_WIDTH+1)&~1u;y=y>H-4?H-4:y;
        static uint8_t line[4*W];fetch(line,raw+(size_t)y*W,sizeof line);        /* the rows this one needs */
        for(unsigned row=0;row<FCAM_HEIGHT;row++) {
            unsigned x=(row*W/FCAM_HEIGHT+1)&~1u;x=x>W-4?W-4:x;
            const uint8_t *q=line+x,*u=q+W,*v=u+W,*w=v+W;
            r[row]=(float)(q[0]+q[2]+v[0]+v[2])*0.25f-p->black;b[row]=(float)(u[1]+u[3]+w[1]+w[3])*0.25f-p->black;
            g[row]=(float)(q[1]+q[3]+v[1]+v[3]+u[0]+u[2]+w[0]+w[2])*0.125f-p->black;
            float high=r[row]>g[row]?r[row]:g[row];top[row]=high>b[row]?high:b[row];
        }
        colors(p,r,g,b,top,FCAM_HEIGHT,c);
        for(unsigned row=0;row<FCAM_HEIGHT;row++)
            out[row*FCAM_WIDTH+col]=0xff000000u|(uint32_t)c[row][0]<<16|(uint32_t)c[row][1]<<8|c[row][2];
        if(!judge)continue;
        for(unsigned row=0;row<FCAM_HEIGHT;row++) {
            float *q=patch[n++];s.g+=g[row];q[1]=-1;
            if(top[row]>=250-p->black)clip++;
            else if(g[row]>2 && g[row]<200) {                       /* dim rooms too: at 2 above black, 4 cells average out */
                q[0]=r[row];q[1]=g[row];q[2]=b[row];gr+=r[row];gg+=g[row];gb+=b[row];used++;
            }
        }
    }
    if(!judge)return s;
    s.g/=n;s.clipped=(double)clip/n;
    /* White balance: grey world over the unclipped mid tones, then the average of the patches that are neutral
     * under that first guess (within 20%): a coloured object filling part of the view moves it less. */
    if(used<n/10 || gr<1 || gb<1)return s;
    double r0=gg/gr,b0=gg/gb,nr=0,ng=0,nb=0;unsigned neutral=0;
    for(unsigned i=0;i<n;i++) {
        if(patch[i][1]<0)continue;
        double wr=patch[i][0]*r0/patch[i][1],wb=patch[i][2]*b0/patch[i][1];
        if(wr>0.8 && wr<1.25 && wb>0.8 && wb<1.25){nr+=patch[i][0];ng+=patch[i][1];nb+=patch[i][2];neutral++;}
    }
    if(neutral>=used/8 && nr>1 && nb>1){s.r_gain=ng/nr;s.b_gain=ng/nb;}else{s.r_gain=r0;s.b_gain=b0;}
    s.judged=true;return s;
}
static void balance(struct isp *p,const struct stats *s)
{
    if(!s->judged)return;                             /* too dark or too clipped to judge: keep the last balance */
    double r=s->r_gain,b=s->b_gain;
    r=r<0.5?0.5:r>3?3:r;b=b<0.7?0.7:b>3.5?3.5:b;      /* the range of real light sources on this sensor (candle to shade) */
    p->r+=(r-p->r)*0.25;p->b+=(b-p->b)*0.25;
}
/* Box blur of a float plane (radius R, separable running sums, edges clamped), in place through tmp. By rows in both
 * passes: a column at a time misses the cache at every step. */
static void box_blur(float *plane,float *tmp,int radius)
{
    const int w=W,h=H;float norm=1.0f/(2*radius+1);
    for(int y=0;y<h;y++) {
        const float *row=plane+(size_t)y*W;float *o=tmp+(size_t)y*W,sum=0;
        for(int i=-radius;i<=radius;i++)sum+=row[i<0?0:i];
        for(int x=0;x<w;x++) {
            o[x]=sum*norm;
            int add=x+radius+1,del=x-radius;
            sum+=row[add>=w?w-1:add]-row[del<0?0:del];
        }
    }
    float sum[W]={0};
    for(int i=-radius;i<=radius;i++)for(int x=0;x<w;x++)sum[x]+=tmp[(size_t)(i<0?0:i)*W+(size_t)x];
    for(int y=0;y<h;y++) {
        int add=y+radius+1,del=y-radius;
        const float *in=tmp+(size_t)(add>=h?h-1:add)*W,*gone=tmp+(size_t)(del<0?0:del)*W;float *o=plane+(size_t)y*W;
        for(int x=0;x<w;x++){o[x]=sum[x]*norm;sum[x]+=in[x]-gone[x];}
    }
}
/* One step of the a trous wavelet: OUT is IN smoothed by the B3 spline (1 4 6 4 1)/16 with its taps STEP pixels apart,
 * edges mirrored. */
static inline int mirror(int i,int n) {return i<0?-i:i>=n?2*n-2-i:i;}
static void smooth(const float *in,float *out,float *tmp,int step)
{
    const int w=W,h=H;
    for(int y=0;y<h;y++) {
        const float *a=in+(size_t)mirror(y-2*step,h)*W,*b=in+(size_t)mirror(y-step,h)*W,*c=in+(size_t)y*W;
        const float *d=in+(size_t)mirror(y+step,h)*W,*e=in+(size_t)mirror(y+2*step,h)*W;float *o=tmp+(size_t)y*W;
        for(int x=0;x<w;x++)o[x]=(a[x]+e[x]+4*(b[x]+d[x])+6*c[x])*0.0625f;
    }
    for(int y=0;y<h;y++) {
        const float *s=tmp+(size_t)y*W;float *o=out+(size_t)y*W;
        for(int x=2*step;x<w-2*step;x++)o[x]=(s[x-2*step]+s[x+2*step]+4*(s[x-step]+s[x+step])+6*s[x])*0.0625f;
        for(int i=0;i<4*step;i++) {
            int x=i<2*step?i:w-1-(i-2*step);
            o[x]=(s[mirror(x-2*step,w)]+s[mirror(x+2*step,w)]+4*(s[mirror(x-step,w)]+s[mirror(x+step,w)])+6*s[x])*0.0625f;
        }
    }
}
/* The mosaic, white balance already applied, to brightness and two colour differences. Green is filled in along the
 * direction that changes less (Hamilton and Adams), both ways mixed where they differ by no more than the noise; red
 * and blue then follow green, whose detail they share. Y=(R+2G+B)/4, CB=B-Y, CR=R-Y. */
static void demosaic(const float *raw,float noise,float *y,float *cb,float *cr,float *green)
{
    const int w=W,h=H;float eps=noise*noise+0.25f;
#define RAW(dx,dy) raw[(size_t)mirror(py+(dy),h)*W+(size_t)mirror(px+(dx),w)]
    for(int py=0;py<h;py++)for(int px=0;px<w;px++) {
        size_t i=(size_t)py*W+(size_t)px;float c=raw[i];
        if((px^py)&1){green[i]=c;continue;}
        float l=RAW(-1,0),r=RAW(1,0),u=RAW(0,-1),d=RAW(0,1);
        float lh=2*c-RAW(-2,0)-RAW(2,0),lv=2*c-RAW(0,-2)-RAW(0,2);
        float gh=fabsf(l-r)+fabsf(lh),gv=fabsf(u-d)+fabsf(lv);
        float wh=1/(gh*gh+eps),wv=1/(gv*gv+eps);
        green[i]=(wh*((l+r)*0.5f+lh*0.25f)+wv*((u+d)*0.5f+lv*0.25f))/(wh+wv);
    }
#define DIFF(dx,dy) (RAW(dx,dy)-green[(size_t)mirror(py+(dy),h)*W+(size_t)mirror(px+(dx),w)])
    for(int py=0;py<h;py++)for(int px=0;px<w;px++) {
        size_t i=(size_t)py*W+(size_t)px;float g=green[i],r,b;      /* colour minus green */
        if((px^py)&1) {
            float side=(DIFF(-1,0)+DIFF(1,0))*0.5f,above=(DIFF(0,-1)+DIFF(0,1))*0.5f;
            r=py&1?above:side;b=py&1?side:above;
        } else {
            float own=raw[i]-g,other=(DIFF(-1,-1)+DIFF(1,-1)+DIFF(-1,1)+DIFF(1,1))*0.25f;
            r=py&1?other:own;b=py&1?own:other;
        }
        float mean=(r+b)*0.25f;y[i]=g+mean;cb[i]=b-mean;cr[i]=r-mean;
    }
#undef RAW
#undef DIFF
}
/* Noise reduction and sharpening of the brightness in one: split into three scales of detail and what is left; each
 * detail is kept as far as the energy around it exceeds what the noise alone would give there, and the kept part of the
 * two finer scales, which the small lens softens, is raised. So flat areas are not sharpened into grain. */
static void detail(float *y,float *a,float *b,float *tmp,float shot,float read)
{
    /* what is left of the noise of one pixel at each scale after the demosaic (measured on synthetic noise) */
    static const float share[3]=DETAIL_SHARE,raise[3]=DETAIL_RAISE;
    size_t n=(size_t)W*H;float *energy=b;
    memcpy(a,y,n*sizeof *a);memset(y,0,n*sizeof *y);
    for(int scale=0;scale<3;scale++) {
        float *next=tmp+n;                                      /* the smoother picture */
        smooth(a,next,tmp,1<<scale);
        for(size_t i=0;i<n;i++){float d=a[i]-next[i];a[i]=d;energy[i]=d*d;}
        box_blur(energy,tmp,1<<scale);
        float s=share[scale]*share[scale]*DETAIL_STRICT;
        for(size_t i=0;i<n;i++) {
            float level=next[i]>0?next[i]:0,var=s*(shot*level+read*read),e=energy[i];
            float keep=e>var?(e-var)/e:0;
            y[i]+=a[i]*keep*(1+raise[scale]*keep);
        }
        memcpy(a,next,n*sizeof *a);
    }
    for(size_t i=0;i<n;i++)y[i]+=a[i];
}
/* The planes in the display's colours, upright (1200x1600), as a JPEG in memory */
static void encode(const struct isp *p,const float *y,const float *cb,const float *cr,uint8_t line[H*3],unsigned char **jpeg,unsigned long *size)
{
    struct jpeg_compress_struct c;struct jpeg_error_mgr e;
    c.err=jpeg_std_error(&e);jpeg_create_compress(&c);
    *jpeg=NULL;*size=0;jpeg_mem_dest(&c,jpeg,size);
    c.image_width=H;c.image_height=W;c.input_components=3;c.in_color_space=JCS_RGB;
    jpeg_set_defaults(&c);jpeg_set_quality(&c,92,TRUE);jpeg_start_compress(&c,TRUE);
    struct isp flat=*p;flat.r=flat.b=1;                 /* the balance is already in the planes */
    for(unsigned row=0;row<W;row++) {
        for(unsigned from=0;from<H;from+=LINE) {
            static float r[LINE],g[LINE],b[LINE],top[LINE];unsigned n=H-from<LINE?H-from:LINE;
            for(unsigned j=0;j<n;j++) {
                size_t i=p->turned?(size_t)(from+j)*W+W-1-row:(size_t)(H-1-from-j)*W+row;
                r[j]=cr[i]+y[i];b[j]=cb[i]+y[i];g[j]=(y[i]-0.25f*r[j]-0.25f*b[j])*2;
                float red=r[j]/(float)p->r,blue=b[j]/(float)p->b,high=red>g[j]?red:g[j];top[j]=high>blue?high:blue;
            }
            colors(&flat,r,g,b,top,n,(uint8_t (*)[3])(line+from*3));
        }
        JSAMPROW rows[1]={line};jpeg_write_scanlines(&c,rows,1);
    }
    jpeg_finish_compress(&c);jpeg_destroy_compress(&c);
}
/* The photo from one mosaic. RAW: black removed; SHOT, READ: the noise left in it (variance SHOT*signal+READ^2). Colour
 * speckle, the coarse grain, is smoothed over a wider area the more noise there is. */
static int photo_jpeg(const struct isp *p,float *raw,float shot,float read,unsigned char **jpeg,unsigned long *size)
{
    size_t n=(size_t)W*H;
    float *y=malloc(7*n*sizeof *y);uint8_t *line=malloc(H*3);
    if(!y || !line){free(y);free(line);return ENOMEM;}
    float *cb=y+n,*cr=y+2*n,*a=y+3*n,*b=y+4*n,*tmp=y+5*n;
    for(unsigned py=0;py<H;py++)for(unsigned px=py&1;px<W;px+=2)raw[(size_t)py*W+px]*=(float)(py&1?p->b:p->r);
    demosaic(raw,2*sqrtf(shot*40+read*read),y,cb,cr,a);
    float grain=sqrtf(shot*20+read*read);int radius=grain<1?1:grain<2?2:grain<3.5f?3:4;
    for(int pass=0;pass<2;pass++){box_blur(cb,tmp,radius);box_blur(cr,tmp,radius);}
    detail(y,a,b,tmp,shot,read);
    encode(p,y,cb,cr,line,jpeg,size);
    free(y);free(line);return 0;
}
static int save_photo(const struct isp *p,float *raw,float shot,float read,char path[256])
{
    const char *dir=getenv("FLIP_CAMERA_PHOTO_DIR");if(!dir)dir="/var/lib/flip/media/DCIM/Camera";
    struct timespec now;clock_gettime(CLOCK_REALTIME,&now);struct tm utc;gmtime_r(&now.tv_sec,&utc);
    char date[32];strftime(date,sizeof date,"%Y%m%d_%H%M%S",&utc);
    int n=snprintf(path,256,"%s/Photo_%sZ_%09ld.jpg",dir,date,now.tv_nsec);
    if(dir[0]!='/' || n<0 || n>=256)return ENAMETOOLONG;
    unsigned char *jpeg;unsigned long size;int error=photo_jpeg(p,raw,shot,read,&jpeg,&size);
    if(error)return error;
    int stored=fcam_store_jpeg(path,jpeg,size);error=stored<0?errno:0;free(jpeg);
    return stored==1?EINPROGRESS:stored<0?(error?error:EIO):0;
}
/* A photo is several consecutive frames, more at high gain, averaged into the sharpest of the first three. Copied as they
 * come, worked on afterwards: the camera does not wait. */
struct burst {uint8_t *frame[BURST_MAX];unsigned frames,want;double gain;float black;};
static unsigned burst_frames(double gain_x) {return gain_x>=6?BURST_MAX:gain_x>=3?4:gain_x>=1.5?3:2;}
static float noise_shot(double gain) {return NOISE_SHOT*(float)gain;}
static float noise_read(double gain) {return NOISE_FLOOR+NOISE_READ*(float)gain;}
/* The hand moves between frames: each is laid over the first in steps of one Bayer cell (2 pixels), the whole picture by
 * a search at an eighth of the size, then each 64x64 tile by itself where that fits clearly better (a turn, or
 * something that moves). */
#define CW (W/2)
#define CH (H/2)
#define TILE 32u                                        /* cells */
#define TX (CW/TILE)
#define TY ((CH+TILE-1)/TILE)
#define NEAR 3                                          /* cells searched around the whole picture's shift */
#define WIDE 8                                           /* eighths searched: 64 pixels */
static void cells(const uint8_t *raw,uint16_t *cell,uint16_t *small)
{
    for(unsigned y=0;y<CH;y++)for(unsigned x=0;x<CW;x++) {
        const uint8_t *q=raw+(size_t)y*2*W+x*2;cell[y*CW+x]=(uint16_t)(q[0]+q[1]+q[W]+q[W+1]);
    }
    for(unsigned y=0;y<CH/4;y++)for(unsigned x=0;x<CW/4;x++) {
        unsigned sum=0;for(unsigned j=0;j<16;j++)sum+=cell[(y*4+j/4)*CW+x*4+j%4];
        small[y*(CW/4)+x]=(uint16_t)(sum/4);
    }
}
static uint32_t difference(const uint16_t *a,const uint16_t *b,unsigned n)
{
    uint32_t sum=0;for(unsigned i=0;i<n;i++)sum+=(uint32_t)abs((int)a[i]-(int)b[i]);return sum;
}
struct shift {int x,y;};
static struct shift align(const uint16_t *cell,const uint16_t *small,const uint16_t *cell2,const uint16_t *small2,struct shift tile[TY][TX])
{
    const int sw=CW/4,sh=CH/4;struct shift all={0,0};float best=1e30f;
    for(int dy=-WIDE;dy<=WIDE;dy++)for(int dx=-WIDE;dx<=WIDE;dx++) {
        int x0=dx<0?-dx:0,x1=dx>0?sw-dx:sw,y0=dy<0?-dy:0,y1=dy>0?sh-dy:sh;uint32_t sum=0;
        for(int y=y0;y<y1;y++)sum+=difference(small+y*sw+x0,small2+(y+dy)*sw+x0+dx,(unsigned)(x1-x0));
        float mean=(float)sum/(float)((x1-x0)*(y1-y0))*(1+0.002f*(float)(abs(dx)+abs(dy)));      /* a flat scene stays put */
        if(mean<best){best=mean;all=(struct shift){dx*4,dy*4};}
    }
    enum {SPAN=2*NEAR+1};static uint32_t cost[TY][TX][SPAN*SPAN];uint64_t whole[SPAN*SPAN]={0};
    for(unsigned ty=0;ty<TY;ty++)for(unsigned tx=0;tx<TX;tx++)for(int k=0;k<SPAN*SPAN;k++) {
        int dx=all.x+k%SPAN-NEAR,dy=all.y+k/SPAN-NEAR,x=(int)(tx*TILE),y0=(int)(ty*TILE),y1=y0+(int)TILE;uint32_t sum=0;
        if(y1>(int)CH)y1=CH;
        if(x+dx<0 || x+dx+(int)TILE>(int)CW || y0+dy<0 || y1+dy>(int)CH){cost[ty][tx][k]=UINT32_MAX;continue;}
        for(int y=y0;y<y1;y++)sum+=difference(cell+y*(int)CW+x,cell2+(y+dy)*(int)CW+x+dx,TILE);
        cost[ty][tx][k]=sum;
    }
    for(int k=0;k<SPAN*SPAN;k++)for(unsigned ty=1;ty+1<TY;ty++)for(unsigned tx=1;tx+1<TX;tx++)whole[k]+=cost[ty][tx][k];
    int common=NEAR*SPAN+NEAR;for(int k=0;k<SPAN*SPAN;k++)if(whole[k]<whole[common])common=k;
    for(unsigned ty=0;ty<TY;ty++)for(unsigned tx=0;tx<TX;tx++) {
        const uint32_t *c=cost[ty][tx];int k=common;
        for(int j=0;j<SPAN*SPAN;j++)if(c[j]<c[k])k=j;
        if(k!=common && c[common]!=UINT32_MAX && c[k]>c[common]/100*TILE_BETTER)k=common;
        tile[ty][tx]=(struct shift){(all.x+k%SPAN-NEAR)*2,(all.y+k/SPAN-NEAR)*2};
    }
    return (struct shift){all.x+common%SPAN-NEAR,all.y+common/SPAN-NEAR};
}
/* The sensor's faulty pixels: one that lies beyond the eight of its colour around it, by more than the noise and more than
 * they differ among themselves, gets their middle. One of the eight may be faulty too (on this sensor one pixel in eighty
 * reads too dark). Real detail changes the other colours right beside it as well, a faulty pixel does not. PLANE: black removed. */
static void repair(float *plane,float shot,float read)
{
    static float kept[2][W];                            /* the rows above as they were */
    memcpy(kept[0],plane,sizeof kept);
    for(unsigned y=2;y+2<H;y++) {
        float *row=plane+(size_t)y*W;const float *up=kept[y&1],*down=row+2*W;float own[W];memcpy(own,row,sizeof own);
        for(unsigned x=2;x+2<W;x++) {
            float v[8]={up[x-2],up[x],up[x+2],own[x-2],own[x+2],down[x-2],down[x],down[x+2]},c=own[x];
            float lo=1e9f,lo2=1e9f,hi=-1e9f,hi2=-1e9f,sum=0;             /* the lowest and highest two */
            for(unsigned j=0;j<8;j++) {
                float u=v[j],l=u<lo?lo:u,h=u>hi?hi:u;sum+=u;
                lo=u<lo?u:lo;lo2=l<lo2?l:lo2;hi=u>hi?u:hi;hi2=h>hi2?h:hi2;
            }
            if(c>=lo2 && c<=hi2)continue;
            float mean=(sum-lo-hi)/6,beyond=c<lo2?lo2-c:c-hi2,var=shot*(mean>0?mean:0)+read*read;
            if(beyond<=DEFECT_SPREAD*(hi2-lo2) || beyond*beyond<=DEFECT_NOISE*var || mean<1 || x<3 || x+3>=W || y<3 || y+3>=H)continue;
            float near=own[x-1]+own[x+1]+kept[(y-1)&1][x]+row[x+W],far=own[x-3]+own[x+3]+row[(ptrdiff_t)x-3*(ptrdiff_t)W]+row[x+3*W];
            float beside=(near-far)/(far>4?far:4),here=(c-mean)/mean;
            if(here<0?beside>DEFECT_BESIDE*here:beside<DEFECT_BESIDE*here)row[x]=mean;
        }
        memcpy(kept[y&1],own,sizeof own);
    }
}
static uint64_t sharpness(const uint16_t *small)
{
    uint64_t sum=0;const unsigned w=CW/4;
    for(unsigned y=0;y+1<CH/4;y++)for(unsigned x=0;x+1<w;x++) {
        int dx=small[y*w+x+1]-small[y*w+x],dy=small[(y+1)*w+x]-small[y*w+x];sum+=(uint64_t)(dx*dx+dy*dy);
    }
    return sum;
}
/* The frames averaged into OUT, black removed. A pixel that differs from the reference by more than the noise explains
 * (something moved) is left out, so moving edges stay sharp rather than doubled. */
static int burst_merge(struct burst *k,float *out)
{
    size_t n=(size_t)W*H,c=(size_t)CW*CH,s=c/16;
    uint16_t *work=malloc((c+s)*2*sizeof *work);uint8_t *count=malloc(n);
    if(!work || !count){free(work);free(count);return ENOMEM;}
    uint16_t *cell=work,*small=cell+c,*cell2=small+s,*small2=cell2+c;
    unsigned first=0;uint64_t best=0;
    for(unsigned f=0;f<k->frames && f<3;f++) {
        cells(k->frame[f],cell,small);uint64_t now=sharpness(small);
        if(now>best+best/20){best=now;first=f;}
    }
    uint8_t *ref=k->frame[first];float shot=noise_shot(k->gain),read=noise_read(k->gain);
    for(size_t i=0;i<n;i++)out[i]=ref[i]-k->black;
    repair(out,shot,read);
    for(size_t i=0;i<n;i++){ref[i]=(uint8_t)(out[i]+k->black+0.5f);out[i]=ref[i];count[i]=1;}
    cells(ref,cell,small);
    float limit[256];                                   /* 3 sigma of a difference of two frames, squared */
    for(unsigned v=0;v<256;v++) {
        float sig=(float)v-k->black;limit[v]=18*(shot*(sig>0?sig:0)+read*read);
    }
    for(unsigned f=0;f<k->frames;f++) {
        if(f==first)continue;
        static struct shift tile[TY][TX];
        cells(k->frame[f],cell2,small2);align(cell,small,cell2,small2,tile);
        for(unsigned y=0;y<H;y++)for(unsigned tx=0;tx<TX;tx++) {
            struct shift d=tile[y/2/TILE][tx];int sy=(int)y+d.y,x0=(int)(tx*TILE*2),x1=x0+(int)TILE*2;
            if(sy<0 || sy>=(int)H)continue;
            if(x0+d.x<0)x0=-d.x;
            if(x1+d.x>(int)W)x1=(int)W-d.x;
            const uint8_t *a=ref+(size_t)y*W,*b=k->frame[f]+(size_t)sy*W+d.x;float *o=out+(size_t)y*W;uint8_t *m=count+(size_t)y*W;
            for(int x=x0;x<x1;x++) {
                float diff=(float)b[x]-(float)a[x];
                if(diff*diff<=limit[a[x]]){o[x]+=b[x];m[x]++;}
            }
        }
    }
    for(size_t i=0;i<n;i++)out[i]=out[i]/count[i]-k->black;
    repair(out,shot/(float)k->frames,read/sqrtf((float)k->frames));      /* the fainter ones, once the noise is less */
    free(work);free(count);return 0;
}
static int burst_photo(const struct isp *p,struct burst *k,float *plane,char path[256])
{
    int error=burst_merge(k,plane);float n=(float)k->frames;
    return error?error:save_photo(p,plane,noise_shot(k->gain)/n,noise_read(k->gain)/sqrtf(n),path);
}
static bool tell(int fd,unsigned type,unsigned sequence,int status,const char *path)
{
    struct fcam_message m={.magic=FCAM_MAGIC,.type=type,.sequence=sequence,.status=status};
    if(path)snprintf(m.path,sizeof m.path,"%s",path);
    return send(fd,&m,sizeof m,MSG_NOSIGNAL)==sizeof m;
}
static int descriptor(const char *name)
{
    const char *text=getenv(name);char *end;long n=text?strtol(text,&end,10):-1;
    return text && *text && !*end && n>=0 && n<=1024?(int)n:-1;
}

/* The driver needs each buffer in one piece of 2 MB. After heavy use of the memory (the web browser's files, 2026-12-29)
 * no such pieces are left, and this kernel cannot put them together: then the file cache is given up, half a second. */
static bool buffers(int video,struct v4l2_requestbuffers *req)
{
    for(int again=0;again<2;again++) {
        req->count=NBUF;
        if(!xioctl(video,VIDIOC_REQBUFS,req) && req->count>=2)return true;
        int cache=again ? -1 : open("/proc/sys/vm/drop_caches",O_WRONLY|O_CLOEXEC);
        if(cache<0)return false;
        bool given=write(cache,"1",1)==1;close(cache);
        if(!given)return false;
    }
    return false;
}
int main(void)
{
    int control=descriptor("FLIP_CAMERA_CONTROL_FD"),pixels_fd=descriptor("FLIP_CAMERA_PIXELS_FD");
    struct stat st;
    if(control<0 || pixels_fd<0 || fstat(pixels_fd,&st) || st.st_size!=FCAM_BYTES)return 14;
    uint32_t *pixels=mmap(NULL,FCAM_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,pixels_fd,0);
    if(pixels==MAP_FAILED)return 14;
    sigset_t mask;sigemptyset(&mask);sigaddset(&mask,SIGTERM);sigaddset(&mask,SIGINT);sigaddset(&mask,SIGHUP);
    sigprocmask(SIG_BLOCK,&mask,NULL);int signals=signalfd(-1,&mask,SFD_CLOEXEC|SFD_NONBLOCK);

    int result=0,video=open_named("video","vortex-camsv");
    struct sensor s={.fd=open_named("v4l-subdev","c2599")};
    s.exposure.id=V4L2_CID_EXPOSURE;s.gain.id=V4L2_CID_ANALOGUE_GAIN;s.vblank.id=V4L2_CID_VBLANK;
    if(signals<0 || video<0 || s.fd<0 || xioctl(s.fd,VIDIOC_QUERYCTRL,&s.exposure) || xioctl(s.fd,VIDIOC_QUERYCTRL,&s.gain) ||
       s.exposure.maximum<=0 || s.gain.minimum<=0) {tell(control,FCAM_ERROR,0,ENODEV,NULL);return 14;}
    s.has_vblank=!xioctl(s.fd,VIDIOC_QUERYCTRL,&s.vblank) && s.vblank.type==V4L2_CTRL_TYPE_INTEGER;
    if(s.has_vblank) {                                  /* full frame rate to start; the exposure limit that goes with it */
        struct v4l2_control c={.id=V4L2_CID_VBLANK,.value=s.vblank.minimum};
        s.has_vblank=!xioctl(s.fd,VIDIOC_S_CTRL,&c) && !xioctl(s.fd,VIDIOC_QUERYCTRL,&s.exposure);
        s.vb=s.vblank.minimum;
    }
    s.emax_base=s.exposure.maximum;
    s.e=s.exposure.maximum;s.g=s.gain.minimum*4.0;if(s.g>s.gain.maximum)s.g=s.gain.maximum;sensor_apply(&s);

    struct v4l2_format fmt={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
    struct v4l2_requestbuffers req={.count=NBUF,.type=V4L2_BUF_TYPE_VIDEO_CAPTURE,.memory=V4L2_MEMORY_MMAP};
    void *maps[NBUF]={0};
    struct burst k={0};float *plane=malloc((size_t)W*H*sizeof *plane);
    bool memory=plane;
    for(unsigned i=0;i<BURST_MAX;i++)memory=(k.frame[i]=malloc((size_t)W*H)) && memory;
    if(!memory || xioctl(video,VIDIOC_G_FMT,&fmt) || fmt.fmt.pix.pixelformat!=V4L2_PIX_FMT_SRGGB8 ||
       fmt.fmt.pix.width!=W || fmt.fmt.pix.height!=H || fmt.fmt.pix.bytesperline!=W ||
       !buffers(video,&req)) {tell(control,FCAM_ERROR,0,ENODEV,NULL);return 14;}
    for(unsigned i=0;i<req.count && !result;i++) {
        struct v4l2_buffer b={.index=i,.type=V4L2_BUF_TYPE_VIDEO_CAPTURE,.memory=V4L2_MEMORY_MMAP};
        if(xioctl(video,VIDIOC_QUERYBUF,&b) || b.length<W*H){result=EIO;break;}
        maps[i]=mmap(NULL,b.length,PROT_READ,MAP_SHARED,video,b.m.offset);
        if(maps[i]==MAP_FAILED){maps[i]=NULL;result=EIO;break;}
        if(xioctl(video,VIDIOC_QBUF,&b))result=EIO;
    }
    enum v4l2_buf_type type=V4L2_BUF_TYPE_VIDEO_CAPTURE;
    if(!result && xioctl(video,VIDIOC_STREAMON,&type))result=EIO;
    if(result){tell(control,FCAM_ERROR,0,result,NULL);return 14;}

    struct isp isp;isp_init(&isp);
    unsigned frame=0,preview_seq=0,shutter=0,last_shutter=0,since_ae=0;
    bool waiting=false,ready=false,closing=false,stop=false;long long ack_deadline=0,frame_deadline=now_ms()+3000;
    while(!stop) {
        struct pollfd fds[3]={{video,POLLIN,0},{control,POLLIN,0},{signals,POLLIN,0}};
        long long wake=frame_deadline;if(waiting && ack_deadline<wake)wake=ack_deadline;
        int timeout=(int)(wake-now_ms());if(timeout<0)timeout=0;
        int n=poll(fds,3,timeout);if(n<0 && errno==EINTR)continue;
        if(n<0){result=errno;break;}
        long long now=now_ms();
        if(now>=frame_deadline){result=ETIMEDOUT;break;}                 /* the camera stopped delivering */
        if(waiting && now>=ack_deadline){result=ETIMEDOUT;break;}
        if(fds[2].revents & POLLIN){struct signalfd_siginfo i;while(read(signals,&i,sizeof i)==sizeof i);if(shutter)closing=true;else break;}
        if(fds[1].revents & POLLIN) {
            struct fcam_message m;ssize_t got=recv(control,&m,sizeof m,MSG_DONTWAIT|MSG_TRUNC);
            if(got==0){if(shutter)closing=true;else break;}
            else if(got>0) {
                if(got!=sizeof m || m.magic!=FCAM_MAGIC){result=EPROTO;break;}
                if(m.type==FCAM_CLOSE){if(!shutter)break;closing=true;}
                else if(m.type==FCAM_ACK && m.sequence==preview_seq)waiting=false;
                else if(m.type==FCAM_SHUTTER && m.sequence>last_shutter && !shutter){last_shutter=shutter=m.sequence;isp.turned=m.status==FCAM_TURNED;}
            }
        } else if(fds[1].revents & (POLLHUP|POLLERR)){if(shutter)closing=true;else break;}
        if(!(fds[0].revents & POLLIN))continue;
        struct v4l2_buffer b={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE,.memory=V4L2_MEMORY_MMAP};
        if(xioctl(video,VIDIOC_DQBUF,&b)){if(errno==EAGAIN)continue;result=EIO;break;}
        frame_deadline=now+3000;frame++;
        const uint8_t *raw=maps[b.index];bool shoot=false;
        if(shutter && frame>2) {
            if(!k.frames){k.gain=s.g/s.gain.minimum;k.black=isp.black;k.want=burst_frames(k.gain);}
            fetch(k.frame[k.frames++],raw,(size_t)W*H);shoot=k.frames>=k.want;
        }
        if(!waiting && !shutter) {
            bool judge=++since_ae>=AE_EVERY;struct stats st=preview(&isp,raw,pixels,judge);
            if(judge) {
                since_ae=0;sensor_expose(&s,st.g,st.clipped);balance(&isp,&st);
                isp.black=black_level(s.g/s.gain.minimum);      /* the gain set now shows a frame or two later */
                isp.shadow=shadow_level(s.g/s.gain.minimum);
            }
            if(!ready){ready=true;if(!tell(control,FCAM_READY,0,0,NULL)){result=EPIPE;xioctl(video,VIDIOC_QBUF,&b);break;}}
            preview_seq=frame;waiting=true;ack_deadline=now+ACK_MS;
            if(!tell(control,FCAM_FRAME,preview_seq,0,NULL)){result=EPIPE;xioctl(video,VIDIOC_QBUF,&b);break;}
        }
        if(xioctl(video,VIDIOC_QBUF,&b)){result=EIO;break;}
        if(shoot) {
            char path[256]={0};int saved=burst_photo(&isp,&k,plane,path);k.frames=0;
            if(!tell(control,FCAM_SAVED,shutter,saved,saved?NULL:path)){result=EPIPE;break;}
            shutter=0;if(closing)stop=true;
            if(waiting)ack_deadline=now_ms()+ACK_MS;
            frame_deadline=now_ms()+3000;
        }
    }
    if(shutter)tell(control,FCAM_SAVED,shutter,result?result:ECHILD,NULL);
    if(result)tell(control,FCAM_ERROR,frame,result,NULL);
    xioctl(video,VIDIOC_STREAMOFF,&type);
    if(s.has_vblank){struct v4l2_control c={.id=V4L2_CID_VBLANK,.value=s.vblank.minimum};xioctl(s.fd,VIDIOC_S_CTRL,&c);}
    for(unsigned i=0;i<NBUF;i++)if(maps[i])munmap(maps[i],W*H);
    close(video);close(s.fd);munmap(pixels,FCAM_BYTES);free(plane);for(unsigned i=0;i<BURST_MAX;i++)free(k.frame[i]);
    return result?14:0;
}
