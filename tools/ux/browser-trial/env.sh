#!/bin/bash
# run.sh ENGINE URL NAME
export HOME=/home/u XDG_RUNTIME_DIR=/tmp/x WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 LIBGL_ALWAYS_SOFTWARE=1 MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland WLR_NO_HARDWARE_CURSORS=1
mkdir -p -m700 $XDG_RUNTIME_DIR; mkdir -p /tmp/p/chrome
cat > /tmp/p/user.js <<'J'
user_pref("layout.css.devPixelsPerPx","0.75");
user_pref("general.useragent.override","Mozilla/5.0 (Android 14; Mobile; rv:153.0) Gecko/153.0 Firefox/153.0");
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets",true);
user_pref("dom.ipc.processCount",1); user_pref("fission.autostart",false); user_pref("dom.ipc.processPrelaunch.enabled",false);
user_pref("browser.shell.checkDefaultBrowser",false); user_pref("datareporting.policy.dataSubmissionEnabled",false);
user_pref("browser.aboutwelcome.enabled",false); user_pref("browser.startup.homepage_override.mstone","ignore"); user_pref("termsofuse.bypassNotification",true);
user_pref("browser.ml.enable",false); user_pref("extensions.pocket.enabled",false); user_pref("browser.safebrowsing.downloads.enabled",false); user_pref("services.settings.server","data:,"); user_pref("media.gmp-manager.updateEnabled",false); user_pref("network.captive-portal-service.enabled",false); user_pref("network.connectivity-service.enabled",false); user_pref("toolkit.telemetry.enabled",false); user_pref("browser.newtabpage.enabled",false); user_pref("browser.sessionstore.resume_from_crash",false); user_pref("media.rdd-process.enabled",false); user_pref("media.utility-process.enabled",false); user_pref("network.process.enabled",false);
user_pref("app.normandy.enabled",false); user_pref("gfx.webrender.software",true); user_pref("browser.startup.preXulSkeletonUI",false);
J
echo ':root,body{min-width:0!important;min-height:0!important} #navigator-toolbox{visibility:collapse!important}' > /tmp/p/chrome/userChrome.css
case $1 in
 firefox) C="firefox-esr --profile /tmp/p --kiosk $2";;
 webkit) C="python3 /t/gtk.py $2";;
esac
