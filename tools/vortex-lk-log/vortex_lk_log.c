// SPDX-License-Identifier: GPL-2.0
/*
 * Read-only view of the boot loader's log area (/reserved-memory/bootloader-log, added by the Vortex V3 boot loader)
 * as /sys/kernel/debug/vortex_lk_log. For diagnosis: it shows how the boot loader loaded and unpacked the kernel.
 *
 * Build against the prepared headers of scripts/vortex-ccci-module.sh build:
 *   make -C <kernel source> O=<OUT>/kernel-headers ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- M=<copy of this folder> modules
 * then insmod it from /run on the phone (gone at reboot).
 */
#include <linux/debugfs.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_address.h>

static struct dentry *file;
static struct debugfs_blob_wrapper blob;
static void *area;

static int __init lk_log_init(void)
{
	struct device_node *parent, *np;
	struct resource res;
	int ret;

	parent = of_find_node_by_path("/reserved-memory");
	if (!parent)
		return -ENODEV;
	np = of_get_child_by_name(parent, "bootloader-log");
	of_node_put(parent);
	if (!np)
		return -ENODEV;
	ret = of_address_to_resource(np, 0, &res);
	of_node_put(np);
	if (ret)
		return ret;
	area = memremap(res.start, resource_size(&res), MEMREMAP_WB);
	if (!area)
		return -ENOMEM;
	blob.data = area;
	blob.size = resource_size(&res);
	file = debugfs_create_blob("vortex_lk_log", 0400, NULL, &blob);
	return 0;
}

static void __exit lk_log_exit(void)
{
	debugfs_remove(file);
	memunmap(area);
}

module_init(lk_log_init);
module_exit(lk_log_exit);
MODULE_DESCRIPTION("Vortex V3 boot loader log, read-only");
MODULE_LICENSE("GPL");
