import gi,sys
gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.1')
from gi.repository import Gtk,WebKit2
w=Gtk.Window(); w.set_decorated(False); v=WebKit2.WebView(); v.set_zoom_level(.75)
v.get_settings().set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)
v.get_settings().set_user_agent("Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile Safari/605.1.15")
w.add(v); w.show_all(); v.load_uri(sys.argv[1]); Gtk.main()
