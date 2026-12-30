#!/usr/bin/env python3
"""Host fault injection of the actual driver's power/stream function bodies.
Usage: test-c2599-lifecycle.py PATH_TO_C2599_C
Kernel APIs are replaced with resource counters and injected failures; this does
not validate sensor registers, electrical timing, DMA, or physical hardware.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).read_text()

def function(name):
    start = source.index('static int ' + name + '(')
    return source[start:source.index('\n}\n', start) + 3]

power_on = function('c2599_power_on')
power_off = function('c2599_power_off')
enable = function('c2599_enable_streams')
disable = function('c2599_disable_streams')
fixture = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define C2599_REG_RESET 0x0103
#define C2599_REG_STREAM 0x0100
struct device { int unused; };
struct v4l2_subdev { int unused; };
struct v4l2_subdev_state { int unused; };
struct regulator { int index, enabled; };
struct supply { struct regulator *consumer; };
struct gpio { int value; };
struct v4l2_ctrl { int val; };
struct c2599 {
 struct device *dev;
 struct gpio *powerdown, *reset;
 struct supply supplies[3];
 void *mclk, *regmap;
 int ctrls;
 struct v4l2_ctrl *gain;
};
static struct device dev;
static struct c2599 c;
static struct regulator rails[3];
static struct gpio pdn, rst;
static struct v4l2_ctrl gain;
static int fail_rail, fail_clock, fail_resume, fail_regs, fail_ctrls, fail_stream, fail_gain;
static int clock_refs, pm_refs, streaming, order[32], norder;
static int c2599_init[2];
static void *dev_get_drvdata(struct device *d) { return &c; }
static struct c2599 *to_c2599(void *sd) { return &c; }
static void gpiod_set_value_cansleep(struct gpio *g, int v) { g->value=v; }
static void usleep_range(int a, int b) {}
static int regulator_enable(struct regulator *r) {
 order[norder++]=r->index;
 if(r->index==fail_rail)return -EIO;
 r->enabled++;return 0;
}
static int regulator_disable(struct regulator *r) {
 order[norder++]=10+r->index;assert(r->enabled==1);r->enabled--;return 0;
}
static int regulator_bulk_disable(unsigned n, struct supply *s) {
 while(n--)regulator_disable(s[n].consumer);return 0;
}
static int clk_prepare_enable(void *clk) { if(fail_clock)return -EIO;clock_refs++;return 0; }
static void clk_disable_unprepare(void *clk) { assert(clock_refs==1);clock_refs--; }
'''
fixture += power_on + '\n' + power_off
fixture += r'''
static int pm_runtime_resume_and_get(struct device *d) {
 if(fail_resume)return -EAGAIN;
 int r=c2599_power_on(d);if(r)return r;pm_refs++;return 0;
}
static int pm_runtime_put_sync_suspend(struct device *d) {
 assert(pm_refs==1);pm_refs--;return c2599_power_off(d);
}
static int pm_runtime_put(struct device *d) { return pm_runtime_put_sync_suspend(d); }
static int cci_write(void *map, int reg, int val, int *err) {
 int r=(reg==C2599_REG_STREAM && val==1 && fail_stream)?-EIO:0;
 if(err && *err)return *err;
 if(err)*err=r;
 if(!r && reg==C2599_REG_STREAM)streaming=val;
 return r;
}
static int cci_multi_reg_write(void *map, void *table, unsigned n, int *err) {
 if(!*err && fail_regs)*err=-EREMOTEIO;return *err;
}
static int __v4l2_ctrl_handler_setup(void *handler) { return fail_ctrls?-EINVAL:0; }
static int c2599_set_gain(struct c2599 *sensor, int value) { return fail_gain?-EIO:0; }
'''
fixture += enable + '\n' + disable
fixture += r'''
static void setup(void) {
 memset(&c,0,sizeof c);memset(rails,0,sizeof rails);
 c.dev=&dev;c.powerdown=&pdn;c.reset=&rst;c.gain=&gain;
 for(int i=0;i<3;i++){rails[i].index=i;c.supplies[i].consumer=&rails[i];}
 fail_rail=-1;fail_clock=fail_resume=fail_regs=fail_ctrls=fail_stream=fail_gain=0;
 clock_refs=pm_refs=streaming=norder=0;
}
static void balanced(void) {
 assert(clock_refs==0 && pm_refs==0 && streaming==0);
 for(int i=0;i<3;i++)assert(rails[i].enabled==0);
}
int main(void) {
 setup();assert(!c2599_power_on(&dev));assert(norder==3);
 assert(order[0]==0 && order[1]==1 && order[2]==2);
 assert(!pdn.value && !rst.value);assert(!c2599_power_off(&dev));balanced();
 for(int failed=0;failed<3;failed++) {
  setup();fail_rail=failed;assert(c2599_power_on(&dev)==-EIO);balanced();
  assert(pdn.value==1 && rst.value==1);
  for(int i=0;i<failed;i++)assert(order[failed+1+i]==10+failed-1-i);
 }
 setup();fail_clock=1;assert(c2599_power_on(&dev)==-EIO);balanced();
 for(int failed=0;failed<5;failed++) {
  setup();
  if(failed==0)fail_resume=1;
  if(failed==1)fail_regs=1;
  if(failed==2)fail_ctrls=1;
  if(failed==3)fail_stream=1;
  if(failed==4)fail_gain=1;
  assert(c2599_enable_streams(NULL,NULL,0,1)<0);balanced();
 }
 setup();assert(!c2599_enable_streams(NULL,NULL,0,1));
 assert(pm_refs==1 && streaming==1);assert(!c2599_disable_streams(NULL,NULL,0,1));balanced();
 puts("PASS: ordered rails, every rail/clock failure, PM/control/stream/gain failure, normal stream stop");
}
'''
with tempfile.TemporaryDirectory(prefix='c2599-lifecycle-') as work:
    cfile = Path(work) / 'fixture.c'
    binary = Path(work) / 'test'
    cfile.write_text(fixture)
    subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                    '-Wno-misleading-indentation', '-o', str(binary), str(cfile)], check=True)
    subprocess.run([str(binary)], check=True)
