# vvmd on this computer for its tests (test.sh): built with the sanitizers, against a real mail server and message bus.
FROM debian:trixie
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends gcc libc6-dev pkgconf patch bzip2 curl ca-certificates \
	libglib2.0-dev libcurl4-openssl-dev dovecot-imapd dbus systemd openssl python3 >/dev/null
