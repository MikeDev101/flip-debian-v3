# Screen lock credential

`flip-lock` keeps the phone's screen lock (stock TctSettings "Screen lock": PIN or Password) and checks a try
against it; the lock screen and Settings use it as a job. Usage, storage and the wrong-try waits are in the docstring
of `flip_lock.py`; tests: `test_flip_lock.py` (host, with the shared atomic writer built for the host).

What the whole feature needs beyond this backend: lock on wake and lid open, emergency call reachable,
notifications per the stock setting, the outer display private while locked.

Stock mapping: TctSettings `security_fragment.xml` (Screen lock, Encrypt phone, Certificates, SIM card lock) and
`security_settings_picker.xml` (None, Swipe, Pattern, PIN, Password; nothing hidden in code or by the product
overlay). Wrong-try waits: AOSP `system/gatekeeper` `ComputeRetryTimeout`. PIN 4-16 digits, password 4-16
printable characters with a letter (stock LockPatternUtils). PBKDF2-HMAC-SHA256, 16-byte salt, 200000 iterations
(0.36 s on the 4058G, measured).
