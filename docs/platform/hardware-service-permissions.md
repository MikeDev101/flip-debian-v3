# Hardware service permissions under Debian

The stock hwservicemanager cannot register even IBase outside Android: its libselinux policy lookup reports
`Unknown class hwservice_manager`, so its transport lookup returns empty and the graphics allocator cannot register
despite the correct stock VINTF declaration. Camera sessions need that allocator.

`libflip-hwservice.so` is preloaded **only into hwservicemanager** (flip-stock-radio starts it with
`android-as hwservicemanager` and the preload). It checks that the host executable is hwservicemanager. For that
process's `hwservice_manager` class only, add, find and list are authorised by the Binder driver's calling uid: root 0,
system 1000, radio 1001, media 1013, audioserver 1041 and cameraserver 1047. Every other uid or permission is denied,
and a missing Binder identity fails closed; a caller-supplied context string cannot grant access. Other classes and
processes go to the original libselinux. Kernel SELinux mode and policy are unchanged: this is not a global bypass and
not part of libpropshim's shared preload.

Host tests (real LD_PRELOAD): the uid and permission matrix, delegation, a missing Binder identity, accidental loading
into another executable. On the phone: the stock allocator registers and camera sessions open and close; the radio
keeps running on the same manager. The allocator is started lazily by the camera owner, not at boot
([camera.md](camera.md)).
