/* Stock head/GNSS cellular backoff and Wi-Fi profiles, on existing events. */
#include "../../tools/telephony/sar/wifi_sar.h"
static int sar_offhook,sar_bearer;
static int sar_earpiece,sar_gnss,sar_wifi;
static int sar_wifi_epoch;
static void response(void *,int,void *,size_t);

/* Caller holds mutex. Unknown/malformed lists retain the safer prior state. */
static void sar_data(const void *data,size_t size,int authoritative)
{
    if ((size && !data) || size%sizeof(struct data_result)) return;
    const struct data_result *list=data;int active=0;
    for (size_t i=0;i<size/sizeof *list;i++)
        if (!list[i].status && (list[i].active==1 || list[i].active==2)) active=1;
    if (authoritative || active) sar_bearer=active;
}

static void *sar_wifi_work(void *argument)
{
    struct request *r=argument;int error=0;
#ifdef FLIP_RILD_HOST_TEST
    if (getenv("FLIP_TEST_SAR_WIFI_DELAY")) usleep(100000);
    char line[96];snprintf(line,sizeof line,"TEST Wi-Fi SAR %s",wifi_sar_name(r->call_approval[1]));event(line);
    if (getenv("FLIP_TEST_SAR_WIFI_ERROR")) error=2;
#else
    if (wifi_sar_apply("wlan0",r->call_approval[1],NULL)) error=2;
#endif
    response(r,error,NULL,0);return NULL;
}
