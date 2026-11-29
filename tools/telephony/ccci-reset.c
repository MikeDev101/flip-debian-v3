// ccci-reset: ask the MediaTek CCCI driver to reset / stop / start modem 1.
//
//   ccci-reset [reset|stop|start|assert] [/dev/ccci_ioctl0]
//
// Kernel side (TCL tree, drivers/misc/mediatek/eccci):
//   inc/ccci_core.h        CCCI_IOC_MAGIC 'C': MD_RESET=_IO('C',0),
//                          FORCE_MD_ASSERT=_IO('C',4), SEND_STOP_MD_REQUEST=_IO('C',10),
//                          SEND_START_MD_REQUEST=_IO('C',11)
//   fsm/ccci_fsm_ioctl.c   MD_RESET -> fsm_monitor_send_message(CCCI_MD_MSG_RESET_REQUEST)
//                          i.e. the request is carried out by ccci_mdinit ("reset_start",
//                          "check_to_restart_md"), which re-reads the SBP setting
//                          (persist.vendor.mtk_usp_md_sbp_code / CXP_SBP) when it
//                          boots the modem again.
//   port/port_cfg.c        char port "ccci_ioctl0" (md1)
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define CCCI_IOC_MAGIC 'C'
#define CCCI_IOC_MD_RESET _IO(CCCI_IOC_MAGIC, 0)
#define CCCI_IOC_FORCE_MD_ASSERT _IO(CCCI_IOC_MAGIC, 4)
#define CCCI_IOC_SEND_STOP_MD_REQUEST _IO(CCCI_IOC_MAGIC, 10)
#define CCCI_IOC_SEND_START_MD_REQUEST _IO(CCCI_IOC_MAGIC, 11)

int main(int argc, char **argv)
{
	const char *what = argc > 1 ? argv[1] : "reset";
	const char *dev = argc > 2 ? argv[2] : "/dev/ccci_ioctl0";
	unsigned long req;
	if (!strcmp(what, "reset")) req = CCCI_IOC_MD_RESET;
	else if (!strcmp(what, "stop")) req = CCCI_IOC_SEND_STOP_MD_REQUEST;
	else if (!strcmp(what, "start")) req = CCCI_IOC_SEND_START_MD_REQUEST;
	else if (!strcmp(what, "assert")) req = CCCI_IOC_FORCE_MD_ASSERT;
	else { fprintf(stderr, "usage: %s reset|stop|start|assert [dev]\n", argv[0]); return 2; }
	int fd = open(dev, O_RDWR | O_CLOEXEC);
	if (fd < 0) { fprintf(stderr, "ccci-reset: open %s: %s\n", dev, strerror(errno)); return 1; }
	int r = ioctl(fd, req, 0);
	if (r < 0) { fprintf(stderr, "ccci-reset: %s on %s: %s\n", what, dev, strerror(errno)); close(fd); return 1; }
	printf("ccci-reset: %s requested on %s\n", what, dev);
	close(fd);
	return 0;
}
