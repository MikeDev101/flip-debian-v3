// Self-test of listen.js without any call: two local peer connections; the sender plays known keypad tones
// (with silence between) and noise; the receiving side is played through an <audio> element like Voice does.
const done = arguments[arguments.length - 1];
(async () => {
  const sequence = arguments[0], noise = arguments[1];
  const ctx = new AudioContext(); await ctx.resume();
  const dest = ctx.createMediaStreamDestination();
  const freqs = {"1":[697,1209],"2":[697,1336],"3":[697,1477],"4":[770,1209],"5":[770,1336],"6":[770,1477],
                 "7":[852,1209],"8":[852,1336],"9":[852,1477],"*":[941,1209],"0":[941,1336],"#":[941,1477]};
  if (noise) { const b = ctx.createBuffer(1, ctx.sampleRate * 2, ctx.sampleRate), d = b.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * noise;
    const s = ctx.createBufferSource(); s.buffer = b; s.loop = true; s.connect(dest); s.start(); }
  let t = ctx.currentTime + 0.8;
  for (const ch of sequence) {
    if (ch === "_") { t += 0.3; continue; }
    if (ch === "~") {                                  // a plain 1 kHz tone (speech-like energy that is not a key)
      const o = ctx.createOscillator(); o.frequency.value = 1000; const g = ctx.createGain(); g.gain.value = 0.3;
      o.connect(g); g.connect(dest); o.start(t); o.stop(t + 0.3); t += 0.45; continue; }
    for (const f of freqs[ch]) { const o = ctx.createOscillator(); o.frequency.value = f; const g = ctx.createGain(); g.gain.value = 0.2;
      o.connect(g); g.connect(dest); o.start(t); o.stop(t + 0.12); }
    t += 0.22;
  }
  const a = new RTCPeerConnection(), b = new RTCPeerConnection();
  a.onicecandidate = e => e.candidate && b.addIceCandidate(e.candidate);
  b.onicecandidate = e => e.candidate && a.addIceCandidate(e.candidate);
  const player = document.createElement("audio"); player.autoplay = true; document.body.appendChild(player);
  b.ontrack = e => { player.srcObject = e.streams[0]; };
  dest.stream.getTracks().forEach(tr => a.addTrack(tr, dest.stream));
  await a.setLocalDescription(await a.createOffer()); await b.setRemoteDescription(a.localDescription);
  await b.setLocalDescription(await b.createAnswer()); await a.setRemoteDescription(b.localDescription);
  setTimeout(() => done(window.__farEnd.report()), (t - ctx.currentTime + 1.2) * 1000);
})().catch(e => done({ error: String(e) }));
