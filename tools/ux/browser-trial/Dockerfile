FROM --platform=linux/arm64 debian:trixie
RUN echo 'deb http://deb.debian.org/debian-security trixie-security main' > /etc/apt/sources.list.d/sec.list; apt-get update && apt-get install -y --no-install-recommends firefox-esr cage grim wtype libgles2 libegl1 libgl1-mesa-dri fonts-dejavu-core ca-certificates procps python3 python3-gi gir1.2-webkit2-4.1 gir1.2-gtk-3.0 dbus wlr-randr curl
RUN useradd -m u
