		// For a trial on the PC (FLIP_WEB_ACCOUNT=1 ui.sh): an account that is signed in, without one. Goes into flip.cfg's startAccount.
		let state = "signed_in";
		UIState.get = () => ({ status: state, email: state === "signed_in" ? "mara@example.org" : undefined }); UIState.refresh = async () => {};
		const devices = [{ id: "aa", name: "Mara's laptop", lastAccessTime: 5, takes: true }, { id: "bb", name: "Old television", lastAccessTime: 9 }, { id: "me", isCurrentDevice: true, name: "Flip phone" }];
		Object.defineProperty(fxAccounts, "device", { value: { recentDeviceList: devices, refreshDeviceList: async () => true } });
		Object.defineProperty(fxAccounts, "commands", { value: { sendTab: { isDeviceCompatible: d => !!d.takes, send: async (to, tab) => { dump(`SENT ${JSON.stringify([to, tab])}\n`); return { succeeded: to, failed: [] }; } } } });
		SyncedTabs.syncTabs = async () => true;
		SyncedTabs.getTabClients = async () => [{ name: "Mara's laptop", tabs: [{ title: "Test page", url: "http://127.0.0.1:8000/page.html" }, { title: "", url: "https://bread.example/" }] }];
		chrome.gSync.disconnect = async how => { dump(`SIGNED OUT ${JSON.stringify(how)}\n`); state = "not_configured"; Services.obs.notifyObservers(null, UIState.ON_UPDATE); };
