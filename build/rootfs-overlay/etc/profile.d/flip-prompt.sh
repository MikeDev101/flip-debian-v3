# A terminal made for the small screen (docs/ui/terminal.md), in flipterm only (ssh keeps Debian's): it starts in
# the home folder with a clear screen (the login banner would take its whole first screen; it is still in
# /etc/motd), and a short prompt, the working directory's last part and "#", leaves a 30-column line for the
# command (`pwd` says the whole path).
if [ -n "$FLIPTERM" ] && [ -n "${BASH_VERSION-}" ]; then
	# `login -p` keeps the session's environment, where HOME is "/": the account's own home instead
	home=$(getent passwd "$(id -un)" | cut -d: -f6)
	[ -z "$home" ] || export HOME="$home"
	unset home
	cd "$HOME" 2>/dev/null
	printf '\033[H\033[2J'
	PS1='\W\$ '
fi
