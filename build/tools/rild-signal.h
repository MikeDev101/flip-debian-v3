/* Preserve raw diagnostics, publish the stock LTE level directly. */
#include "../../tools/telephony/signal/signal_level.h"
#include "../../tools/telephony/signal/data_registration.h"
static sig_cfg signal_config;
static int lte_asu=99,lte_rsrp=INT_MAX,lte_rsrq=INT_MAX,lte_rssnr=INT_MAX;
static int signal_bars,signal_rat=-1;
static int signal_earfcn=INT_MAX;
static int signal_request_dirty;
static const char *signal_config_path(void)
{
    const char *p=getenv("FLIP_SIGNAL_CONFIG");return p ? p:"/run/flip/signal.conf";
}
static void signal_reset(void)
{
    lte_asu=99;lte_rsrp=lte_rsrq=lte_rssnr=INT_MAX;signal_earfcn=INT_MAX;signal_bars=0;
}
static int signal_level_for(int rat)
{
    if (rat==7 || rat==9) return sig_lte_level_earfcn(&signal_config,lte_asu>=0 && lte_asu<=31 ? lte_asu:strength,lte_rsrp,lte_rsrq,lte_rssnr,signal_earfcn);
    return strength==99 || strength<3 ? 0:strength<8 ? 1:strength<15 ? 2:strength<22 ? 3:4;
}
static int signal_query(int fd)
{
    char line[512];pthread_mutex_lock(&mutex);
    int n=snprintf(line,sizeof line,"{\"level\":%d,\"rat\":%d,\"asu\":%d,\"rsrp\":%d,\"rsrq\":%d,\"rssnr\":%d,"
        "\"rsrp_thresholds\":[%d,%d,%d,%d],\"params\":%d,\"earfcn\":%d,\"boost_db\":%d}\nOK\n",signal_bars,signal_rat,lte_asu,lte_rsrp,lte_rsrq,lte_rssnr,
        signal_config.rsrp[0],signal_config.rsrp[1],signal_config.rsrp[2],signal_config.rsrp[3],signal_config.params,signal_earfcn,signal_config.boost);
    pthread_mutex_unlock(&mutex);return fd<0 || flip_write_all(fd,line,(size_t)n);
}
