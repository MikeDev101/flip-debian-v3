#include "signal_level.h"

#include <limits.h>
#include <stdio.h>
#include <string.h>

void sig_defaults(sig_cfg *c)
{
	static const sig_cfg d = {.rsrp={-128,-118,-108,-98},.rsrq={-20,-17,-14,-11},.rssnr={-3,1,5,13},.params=1};
	*c = d;
}

int sig_load(sig_cfg *c, const char *path)
{
	sig_defaults(c);
	FILE *f = path ? fopen(path, "re") : NULL;
	if (!f) return -1;
	char key[32];
	int v[4];
	char line[160];
	while (fgets(line, sizeof line, f)) {
		int n = sscanf(line, "%31s %d %d %d %d", key, &v[0], &v[1], &v[2], &v[3]);
        if (n < 2) continue;
		int *dst = !strcmp(key, "lte_rsrp") ? c->rsrp : !strcmp(key, "lte_rsrq") ? c->rsrq
			 : !strcmp(key, "lte_rssnr") ? c->rssnr : NULL;
		if (dst && n == 5 && v[0] <= v[1] && v[1] <= v[2] && v[2] <= v[3]) memcpy(dst, v, sizeof v);
		else if (!strcmp(key, "lte_params") && n >= 2 && v[0] > 0 && v[0] < 8) c->params = v[0];
		else if (!strcmp(key,"lte_rsrp_only") && (v[0]==0 || v[0]==1)) c->rsrp_only=v[0];
		else if (!strcmp(key,"lte_boost") && v[0]>=0 && v[0]<=30) c->boost=v[0];
		else if (!strcmp(key,"lte_range") && n>=3 && v[0]>=0 && v[0]<=v[1] && v[1]<=262143 && c->range_count<32) {
			c->ranges[c->range_count][0]=v[0];c->ranges[c->range_count++][1]=v[1];
		}
	}
	fclose(f);
	return 0;
}

/* CellSignalStrengthLte.updateLevelWithMeasure */
static int level_of(int m, const int t[4])
{
	if (m == INT_MAX) return INT_MAX;
	return m >= t[3] ? 4 : m >= t[2] ? 3 : m >= t[1] ? 2 : m >= t[0] ? 1 : 0;
}

int sig_lte_level_earfcn(const sig_cfg *c, int ss, int rsrp, int rsrq, int rssnr,int earfcn)
{
	/* HAL -> framework conversion and range checks (CellSignalStrengthLte constructor, HAL 1.0 path) */
	int p = rsrp != INT_MAX && rsrp >= 43 && rsrp <= 140 ? -rsrp : INT_MAX;
	for (int i=0;p!=INT_MAX && i<c->range_count;i++) if (earfcn>=c->ranges[i][0] && earfcn<=c->ranges[i][1]) {p+=c->boost;break;}
	/* Stock updateLevel applies a second range check after the channel boost. */
	if (p < -140 || p > -44) p=INT_MAX;
	int q = rsrq != INT_MAX && rsrq >= 3 && rsrq <= 34 ? -rsrq : INT_MAX;
	int r = rssnr != INT_MAX && rssnr >= -200 && rssnr <= 300 ? rssnr / 10 : INT_MAX;
	int level = INT_MAX;
	if (c->rsrp_only && p!=INT_MAX) return level_of(p,c->rsrp);
	if (c->params & 1) { int l = level_of(p, c->rsrp); if (l < level) level = l; }
	if (c->params & 2) { int l = level_of(q, c->rsrq); if (l < level) level = l; }
	if (c->params & 4) { int l = level_of(r, c->rssnr); if (l < level) level = l; }
	if (level != INT_MAX) return level;
	/* nothing usable: RSSI from the ASU value (stock fallback thresholds) */
	if (ss < 0 || ss > 31) return 0;
	int rssi = -113 + 2 * ss;
	return rssi >= -89 ? 4 : rssi >= -97 ? 3 : rssi >= -103 ? 2 : rssi >= -113 ? 1 : 0;
}
int sig_lte_level(const sig_cfg *c,int ss,int rsrp,int rsrq,int rssnr)
{
	return sig_lte_level_earfcn(c,ss,rsrp,rsrq,rssnr,INT_MAX);
}
