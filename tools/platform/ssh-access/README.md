# Bringing a running phone's root access to the build's policy

A from-scratch image gets its root access from `build/provision-rootfs-access.py` (run by
`build/configure-rootfs.sh`): root only with a key, only over USB (`Match Address 172.16.42.0/24 LocalAddress
172.16.42.1`), no password login, the root password locked. A deploy does not re-provision access, so a phone
installed before that step kept the development configuration (root password over USB, matched on the client's
address only, which a spoofed USB source arriving over Wi-Fi also satisfies). The silent regression check
`tools/acceptance/regress/checks/42-access.silent` reports the difference.

`provision-phone.sh` (host) runs `access.sh apply` on the phone with the build's own provisioning code:

1. refuses unless the phone runs the main root and root has an authorized key;
2. copies the access files (`/etc/passwd`, `shadow`, `shadow-`, `security/opasswd`, `ssh/sshd_config`) to a 0700
   stage in /run, provisions the copies with the phone's own key, and checks them before anything changes: the key
   is unchanged and `sshd -T` of the new configuration still lets root in with a key over USB;
3. installs each file through a rename, makes sshd re-read its configuration (existing sessions stay), and leaves a
   guard that puts the old files back after 90 s unless a **new** key login from the host confirms;
4. the host confirms, checks that password login is refused ("Permission denied (publickey)") and runs the check.

Every refusal changes nothing and leaves no stage; the stage (it holds the old password hash) is removed either
way. Host tests: `tests/test_ssh_access_phone.py`. Run on our phone 2026-11-22: 4 PASS.

After it, the USB serial console has no login (no root password); the GUI Terminal and the recovery console use
`login -f` and are unaffected (journeys `terminal` and `terminal_fallback` pass).
