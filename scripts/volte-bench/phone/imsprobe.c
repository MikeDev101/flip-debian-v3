/* Phone-side checks: imsprobe ports | imsprobe version | [T=seconds] imsprobe at CMD...
   Runs of 6+ digits and everything after '@' are masked in AT output. */
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static void mask(const char *s){
    size_t n=strlen(s);
    for(size_t i=0;i<n;){ size_t j=i; while(j<n&&isdigit((unsigned char)s[j])) j++;
        if(j-i>=6){printf("<%zu digits>",j-i);i=j;} else if(j>i){fwrite(s+i,1,j-i,stdout);i=j;} else putchar(s[i++]); }
    putchar('\n'); fflush(stdout);
}
static int at(int fd,const char*c){
    char b[600]; int n=snprintf(b,sizeof b,"%s\r",c);
    if(write(fd,b,n)!=n){perror("write");return 1;}
    printf("> %s\n",c); fflush(stdout);
    char want[64]; size_t w=0; const char*p=c+2; while(*p&&*p!='?'&&*p!='='&&w<62) want[w++]=*p++; want[w]=0;
    char line[1024]; size_t u=0; struct pollfd pf={.fd=fd,.events=POLLIN};
    for(int t=0;t<(getenv("T")?atoi(getenv("T"))*5:50);t++){ if(poll(&pf,1,200)<=0) continue;
        ssize_t r=read(fd,b,sizeof b); if(r<=0) continue;
        for(ssize_t i=0;i<r;i++){ if(b[i]!='\r'&&b[i]!='\n'){if(u<sizeof line-1)line[u++]=b[i];continue;}
            if(!u)continue; line[u]=0;u=0;
            int end=!strcmp(line,"OK")||strstr(line,"ERROR");
            if(end||(w&&!strncmp(line,want,w))) mask(line);
            if(end) return line[0]!='O'; } }
    puts("(no final answer)"); return 1;
}
int main(int c,char**v){
    if(c<2) return 2;
    if(!strcmp(v[1],"ports")){
        const char*p[]={"ccci_imsc","ccci_imsm","ccci_imsa","ccci_imsv","ccci_imsem","ccci_imsdc","ccci_mdx_sta","ccci_md1_sta","ttyC0","ttyC1"};
        for(unsigned i=0;i<sizeof p/sizeof*p;i++){char n[64];snprintf(n,64,"/dev/%s",p[i]);int f=open(n,O_RDWR|O_NONBLOCK);
            printf("%-18s %s\n",n,f<0?strerror(errno):"opens");if(f>=0)close(f);} return 0; }
    if(!strcmp(v[1],"version")){
        int f=open("/dev/ccci_imsm",O_RDWR|O_NONBLOCK); if(f<0){perror("imsm");return 1;}
        unsigned char h[8]={0x54,0x24,0,0x10,4},b[16]={[7]=4,[6]=2}; 
        b[6]=0x02; b[7]=0x04;
        if(write(f,h,8)!=8||write(f,b,16)!=16){perror("write");return 1;}
        struct pollfd pf={.fd=f,.events=POLLIN}; int got=0;
        for(int t=0;t<20;t++){ if(poll(&pf,1,500)<=0)continue; unsigned char d[4096]; ssize_t r=read(f,d,sizeof d); if(r<=0)continue; got=1;
            printf("read %zd:",r); for(ssize_t i=0;i<r&&i<64;i++)printf(" %02x",d[i]); puts(r>64?" ...":""); }
        if(!got)puts("no answer in 10 s"); return !got; }
    int f=open(getenv("PORT")?getenv("PORT"):"/dev/ttyC0",O_RDWR|O_NONBLOCK); if(f<0){perror("at");return 1;}
    char d[256]; while(read(f,d,sizeof d)>0);
    int e=0; for(int i=2;i<c;i++) e+=at(f,v[i]); return e!=0;
}
