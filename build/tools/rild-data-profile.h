/* Stock ARM32 RIL_MtkDataProfileInfo, traced in librilfusion:setDataProfile
 * 0x49512 and libmtk-ril:RfxSetDataProfileData 0x291b3c.  Request 128 takes
 * an array of pointers (4 bytes each on the device), not contiguous structs.
 * The last field is the MTK inactive timer, NOT modemCognitive. */

struct data_profile {
    int id;
    char *apn, *protocol, *roaming_protocol;
    int auth;
    char *user, *password;
    int type, max_conns_time, max_conns, wait_time, enabled;
    unsigned types, bearer;
    int mtu;
    char *mvno_type, *mvno_data;
    int inactive_timer;
};
#ifndef FLIP_RILD_HOST_TEST
_Static_assert(sizeof(struct data_profile)==72,"stock MTK data profile stride");
_Static_assert(offsetof(struct data_profile,inactive_timer)==68,"stock MTK inactive timer");
#endif
enum { DATA_PROFILE_MAX=1024, DATA_PROFILE_TEXT=256 };
struct data_profile_entry {
    struct data_profile profile;
    char strings[7][DATA_PROFILE_TEXT];
};
struct data_profiles {
    struct data_profile *pointers[DATA_PROFILE_MAX];
    unsigned count;
    struct data_profile_entry entries[];
};

/* fgets cannot distinguish an embedded NUL from the end of a credential.
 * Reject every truncated/control-bearing record before issuing any request. */
static int data_profile_line(FILE *file,char value[DATA_PROFILE_TEXT])
{
    unsigned used=0;int c;
    while ((c=fgetc(file))!=EOF && c!='\n') {
        if (c<32 || c==127 || used==DATA_PROFILE_TEXT-1) return -1;
        value[used++]=(char)c;
    }
    value[used]=0;
    return c=='\n' ? 0:-1;
}

static int data_profile_number(const char *value,long long minimum,long long maximum,long long *result)
{
    if (!*value || (*value=='-' && !value[1])) return -1;
    const char *digits=value+(*value=='-');
    if (strspn(digits,"0123456789")!=strlen(digits)) return -1;
    char *end;errno=0;long long number=strtoll(value,&end,10);
    if (errno || *end || number<minimum || number>maximum) return -1;
    *result=number;return 0;
}

static FILE *data_profile_open(const char *path,off_t maximum)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return NULL;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=geteuid() ||
        (st.st_mode&077)!=0 || st.st_size>maximum) {
        close(fd);return NULL;
    }
    FILE *file=fdopen(fd,"r");
    if (!file) {close(fd);return NULL;}
    return file;
}

static struct data_profiles *data_profiles_read(const char *path)
{
    FILE *file=data_profile_open(path,DATA_PROFILE_MAX*18*DATA_PROFILE_TEXT+32);
    if (!file) return NULL;
    struct data_profiles *data=NULL;
    char value[DATA_PROFILE_TEXT];long long n;
    if (data_profile_line(file,value) || data_profile_number(value,1,DATA_PROFILE_MAX,&n)) goto invalid;
    data=calloc(1,sizeof *data+(size_t)n*sizeof data->entries[0]);
    if (!data) goto invalid;
    data->count=(unsigned)n;
    for (unsigned i=0;i<data->count;i++) {
        struct data_profile *p=&data->entries[i].profile;unsigned string=0;
        data->pointers[i]=p;
        for (unsigned field=0;field<18;field++) {
            if (data_profile_line(file,value)) goto invalid;
            if (field==1 || field==2 || field==3 || field==5 || field==6 || field==15 || field==16) {
                char *copy=data->entries[i].strings[string++];strcpy(copy,value);
                if ((field==2 || field==3) && strcmp(copy,"IP") && strcmp(copy,"IPV6") && strcmp(copy,"IPV4V6")) goto invalid;
                if (field==15 && strcmp(copy,"") && strcmp(copy,"imsi") && strcmp(copy,"spn") && strcmp(copy,"gid")) goto invalid;
                switch(field) {
                case 1:p->apn=copy;break;case 2:p->protocol=copy;break;case 3:p->roaming_protocol=copy;break;
                case 5:p->user=copy;break;case 6:p->password=copy;break;case 15:p->mvno_type=copy;break;case 16:p->mvno_data=copy;break;
                }
                continue;
            }
            long long maximum=(field==12 || field==13) ? 4294967295LL:INT_MAX;
            if (field==4) maximum=3;else if (field==7) maximum=2;else if (field==11) maximum=1;
            if (data_profile_number(value,field==0 ? -1:0,maximum,&n)) goto invalid;
            switch(field) {
            case 0:p->id=(int)n;break;case 4:p->auth=(int)n;break;case 7:p->type=(int)n;break;
            case 8:p->max_conns_time=(int)n;break;case 9:p->max_conns=(int)n;break;case 10:p->wait_time=(int)n;break;
            case 11:p->enabled=(int)n;break;case 12:p->types=(unsigned)n;break;case 13:p->bearer=(unsigned)n;break;
            case 14:p->mtu=(int)n;break;case 17:p->inactive_timer=(int)n;break;
            }
        }
    }
    if (fgetc(file)!=EOF || ferror(file)) goto invalid;
    fclose(file);return data;
invalid:
    free(data);fclose(file);return NULL;
}

static int sync_data_profiles(int fd)
{
    char path[160];
#ifdef FLIP_RILD_HOST_TEST
    snprintf(path,sizeof path,"%s.profiles.args",socket_path);
#else
    snprintf(path,sizeof path,"/run/flip-data-profiles.args");
#endif
    struct data_profiles *data=data_profiles_read(path);
    if (!data) {
        const char error[]="ERROR invalid data profiles\n";flip_write_all(fd,error,sizeof error-1);return 1;
    }
    struct request r={.kind=COMMAND,.fd=fd};
    r.serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED);
    ril->request(128,data->pointers,data->count*sizeof data->pointers[0],&r,0);
    int result=wait_response(&r,70);
    /* RfxSetDataProfileData deep-copies all input before request() returns. */
    free(data);return result;
}

/* RfxIaApnData, stock ctor 0x156994: exactly52 ARM32 bytes. It copies
 * these first six fields and clears the remaining seven words. Do not
 * substitute the72-byte bulk profile, or invent meanings for that tail. */
struct initial_attach {
    char *apn, *protocol, *roaming_protocol;
    int auth;
    char *user, *password;
    int reserved[7];
};
#ifndef FLIP_RILD_HOST_TEST
_Static_assert(sizeof(struct initial_attach)==52,"stock initial attach ABI");
_Static_assert(offsetof(struct initial_attach,auth)==12,"stock initial attach auth");
_Static_assert(offsetof(struct initial_attach,reserved)==24,"stock initial attach tail");
#endif

static int sync_initial_attach(int fd)
{
    char path[160],values[6][DATA_PROFILE_TEXT];
#ifdef FLIP_RILD_HOST_TEST
    snprintf(path,sizeof path,"%s.ia.args",socket_path);
#else
    snprintf(path,sizeof path,"/run/flip-initial-attach.args");
#endif
    FILE *file=data_profile_open(path,sizeof values);
    int valid=file!=NULL;long long auth=0;
    for (unsigned i=0;valid && i<6;i++)
        if (data_profile_line(file,values[i])) valid=0;
    if (valid) {
        valid=!data_profile_number(values[3],0,3,&auth);
        for (unsigned i=1;i<=2;i++)
            if (strcmp(values[i],"IP") && strcmp(values[i],"IPV6") && strcmp(values[i],"IPV4V6")) valid=0;
        if (fgetc(file)!=EOF || ferror(file)) valid=0;
    }
    if (file) fclose(file);
    if (!valid) {
        const char error[]="ERROR invalid initial attach profile\n";flip_write_all(fd,error,sizeof error-1);return 1;
    }
    struct initial_attach data={.apn=values[0],.protocol=values[1],.roaming_protocol=values[2],
        .auth=(int)auth,.user=values[4],.password=values[5]};
    struct request r={.kind=COMMAND,.fd=fd};
    r.serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED);
    ril->request(111,&data,sizeof data,&r,0);
    /* Like bulk profiles, RfxIaApnData deep-copies before request returns. */
    return wait_response(&r,70);
}
