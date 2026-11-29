#include "flip-camera-pixels.h"
static unsigned clamp(int value) {return value<0?0:value>255?255:(unsigned)value;}
int fcam_yuv420_rotate90(const struct fcam_plane planes[3],unsigned width,unsigned height,
                        uint32_t *output,size_t capacity)
{
    if (!planes || !output || !width || !height || width>4096 || height>4096 ||
        (width&1) || (height&1) || capacity<(size_t)width*height) return -1;
    for (unsigned p=0;p<3;p++) {
        size_t cols=p?width/2:width,rows=p?height/2:height;
        const struct fcam_plane *plane=&planes[p];
        if (!plane->data || !plane->pixel_stride || plane->pixel_stride>16 ||
            plane->row_stride<(cols-1)*plane->pixel_stride+1 || plane->row_stride>65536 ||
            plane->size<(rows-1)*plane->row_stride+(cols-1)*plane->pixel_stride+1) return -1;
    }
    for (unsigned y=0;y<height;y++) for (unsigned x=0;x<width;x++) {
        int luma=planes[0].data[y*planes[0].row_stride+x*planes[0].pixel_stride];
        int cb=(int)planes[1].data[(y/2)*planes[1].row_stride+(x/2)*planes[1].pixel_stride]-128;
        int cr=(int)planes[2].data[(y/2)*planes[2].row_stride+(x/2)*planes[2].pixel_stride]-128;
        unsigned r=clamp(luma+(359*cr+128)/256);
        unsigned g=clamp(luma-(88*cb+183*cr+128)/256);
        unsigned b=clamp(luma+(454*cb+128)/256);
        output[(size_t)x*height+(height-1-y)]=0xff000000u|(r<<16)|(g<<8)|b;
    }
    return 0;
}
