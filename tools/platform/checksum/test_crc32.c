#include "flip_crc32.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define MAX_VECTOR (1024*1024)
static unsigned checks;
#define CHECK(test) do { checks++; if(!(test)){fprintf(stderr,"CRC CHECK failed line%d: %s\n",__LINE__,#test);return 1;} } while(0)
static int word(FILE *file,uint32_t *value)
{
    unsigned char b[4];if(fread(b,1,4,file)!=4)return -1;
    *value=(uint32_t)b[0]|((uint32_t)b[1]<<8)|((uint32_t)b[2]<<16)|((uint32_t)b[3]<<24);return 0;
}
int main(int argc,char **argv)
{
    if(argc!=2)return 64;
    CHECK(flip_crc32(0,"123456789",9)==UINT32_C(0xcbf43926));
    CHECK(flip_crc32(0,NULL,0)==0);
    CHECK(flip_crc32(UINT32_C(0x12345678),NULL,0)==UINT32_C(0x12345678));
    CHECK(flip_crc32(UINT32_MAX,"",0)==UINT32_MAX);
    FILE *file=fopen(argv[1],"rb");if(!file)return 65;
    unsigned char magic[8];uint32_t count;
    if(fread(magic,1,8,file)!=8||memcmp(magic,"FCRC32\1\0",8)||word(file,&count)||!count||count>1000){fclose(file);return 66;}
    for(uint32_t vector=0;vector<count;vector++) {
        uint32_t seed,length,expected;
        if(word(file,&seed)||word(file,&length)||word(file,&expected)||length>MAX_VECTOR){fclose(file);return 66;}
        unsigned char *bytes=malloc(length?length:1);
        if(!bytes){fclose(file);return 67;}
        if(fread(bytes,1,length,file)!=length){free(bytes);fclose(file);return 66;}
        uint32_t whole=flip_crc32(seed,bytes,length);CHECK(whole==expected);
        uint32_t chunked=seed;
        for(size_t offset=0;offset<length;) {
            size_t step=(offset*13+11)%257+1;if(step>length-offset)step=length-offset;
            chunked=flip_crc32(chunked,bytes+offset,step);
            CHECK(flip_crc32(chunked,NULL,0)==chunked);offset+=step;
        }
        CHECK(chunked==expected);
        uint32_t by_byte=seed;
        for(size_t i=0;i<length;i++)by_byte=flip_crc32(by_byte,bytes+i,1);
        CHECK(by_byte==expected);free(bytes);
    }
    CHECK(fgetc(file)==EOF&&!ferror(file));CHECK(!fclose(file));
    printf("crc32: %u independent vectors, %u checks, 0 failed\n",count,checks);return 0;
}
