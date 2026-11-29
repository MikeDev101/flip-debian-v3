/* Stock RFX request 51011 / RIL request 28. Only the mailbox and service
 * files used by SIMRecords are accessible through this read-only command. */
enum { SIM_IO_REQUEST=28, SIM_IO_META=0xc0, SIM_IO_BINARY=0xb0, SIM_IO_RECORD=0xb2, SIM_IO_HEX_MAX=510 };
struct sim_io_request {
    int command, file;
    const char *path;
    int p1, p2, p3;
    const char *data, *pin2, *aid;
};
struct sim_io_result { int sw1, sw2; const char *data; };
#ifndef FLIP_RILD_HOST_TEST
_Static_assert(sizeof(struct sim_io_request)==36 && offsetof(struct sim_io_request,aid)==32,"stock SIM I/O request ABI");
_Static_assert(sizeof(struct sim_io_result)==12,"stock SIM I/O result ABI");
#endif

static bool sim_io_response(struct request *r,const void *data,size_t size)
{
    if (!data || size!=sizeof(struct sim_io_result)) return false;
    const struct sim_io_result *result=data;
    if (result->sw1<0 || result->sw1>255 || result->sw2<0 || result->sw2>255) return false;
    const char *hex=result->data ? result->data:"";
    size_t n=strnlen(hex,SIM_IO_HEX_MAX+1);
    if (n>SIM_IO_HEX_MAX || n%2 || strspn(hex,"0123456789abcdefABCDEF")!=n) return false;
    memcpy(r->command,hex,n+1);
    r->integers[0]=result->sw1;
    r->integers[1]=result->sw2;
    return true;
}

static const char *sim_io_uint8(const char *text,int *value)
{
    size_t count=strspn(text,"0123456789");
    if (!count || count>3) return NULL;
    *value=atoi(text);
    return *value>0 && *value<=255 ? text+count:NULL;
}

static bool sim_io_parameters(const char *text,struct sim_io_request *io)
{
    if (strspn(text,"0123456789ABCDEF")!=4 || text[4]!=',') return false;
    io->file=(int)strtol(text,NULL,16);
    bool binary=io->file==0x6f16 || io->file==0x6f38;
    if (!binary && io->file!=0x6f17 && io->file!=0x6f40 && io->file!=0x6fc7 && io->file!=0x6fc9)
        return false;
    const char *operation=text+5;
    if (!strcmp(operation,"meta")) {
        io->command=SIM_IO_META;io->p3=15;
        return true;
    }
    if (binary && !strncmp(operation,"data,",5)) {
        io->command=SIM_IO_BINARY;
        operation+=5;
    } else if (!binary && !strncmp(operation,"record,",7)) {
        io->command=SIM_IO_RECORD;io->p2=4;
        operation=sim_io_uint8(operation+7,&io->p1);
        if (!operation || *operation!=',') return false;
        operation++;
    } else return false;
    const char *end=sim_io_uint8(operation,&io->p3);
    return end && !*end;
}

static const char *sim_io_path(int type,int file)
{
    /* MtkUsimFileHandler's CPHS overrides use GSM even on a USIM.
     * On a plain SIM, MSISDN uses the common DF_TELECOM path. */
    if (file==0x6f16 || file==0x6f17) return "3F007F20";
    if (type==2) return "3F007FFF";
    return file==0x6f40 ? "3F007F10":"3F007F20";
}
