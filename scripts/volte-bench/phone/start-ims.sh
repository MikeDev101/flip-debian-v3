#!/bin/sh
# Run on the V3 under the 4.14 kernel after start-modem.sh. Starts the stock VoLTE daemons from /run/ims in a mount namespace of their own.
# /run/ims/system and ims-run come from the computer; the vendor files are the phone's, mounted read-only by start-modem.sh.
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022  # volte_imcb gives up root
d=/run/ims
cd "$d"
[ "$(stat -f -c %T "$d")" = tmpfs ]
mkdir -p vendor dev/socket dev/radio proc sys data/vendor bench/prop tmp
chmod 755 . vendor dev dev/socket proc sys data data/vendor bench tmp
prop() { printf %s "$2" > "bench/prop/$1"; }
prop ro.vendor.md_prop_ver 1; prop ro.build.type eng; prop ro.crypto.state unencrypted; prop ro.vendor.num_md_protocol 2
prop persist.vendor.ims_support 1; prop persist.vendor.volte_support 1; prop persist.vendor.mims_support 1
prop ro.vendor.md_mims_support 1; prop persist.vendor.mtk_wfc_support 0; prop vendor.service.nvram_init Ready
prop vendor.volte_md_status ready
rm -f dev/socket/* dev/radio/* bench/log bench/trace
: > bench/trace; chmod 666 bench/trace; chmod 777 bench/prop dev/radio data/vendor
exec unshare -m sh -eu -c '
mount --make-rprivate /
mount --bind /run/vortex-stock-vendor vendor
mount -t proc proc proc
mount --rbind /sys sys
rm -f dev/ptmx; mknod -m 666 dev/ptmx c 5 2; mkdir -p dev/pts; mount --bind /dev/pts dev/pts
for n in null zero urandom random ccci_imsc ccci_imsm ccci_imsa ccci_imsv ccci_imsem ccci_imsdc ccci_mdx_sta ccci_md1_sta ccci_monitor; do
    rm -f "dev/$n"; mknod -m 666 "dev/$n" c $((0x$(stat -c %t "/dev/$n"))) $((0x$(stat -c %T "/dev/$n")))
done
exec ./ims-run "$PWD" volte_stack volte_ua volte_imcb volte_imsm_93'
