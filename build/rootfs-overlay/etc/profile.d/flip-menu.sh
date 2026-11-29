if [ -n "$FLIPTERM" ] && [ -z "$FLIP_MENU_RAN" ] && [ "$(id -u)" = 0 ]; then
	export FLIP_MENU_RAN=1
	/usr/local/bin/flip-menu
fi
