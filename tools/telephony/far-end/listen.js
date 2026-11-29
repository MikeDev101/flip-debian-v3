// Installed into the Voice page: taps every remote audio stream the page plays (srcObject on a media element, or a
// track arriving on an RTCPeerConnection) and decodes keypad tones (DTMF) and the level of what the far end hears.
// window.__farEnd.report() -> {streams, seconds, level_dbfs:[per 100 ms], digits:"..."}; reset() clears.
(function () {
  if (window.__farEnd) return;
  const LOW = [697, 770, 852, 941], HIGH = [1209, 1336, 1477, 1633];
  const KEYS = ["123A", "456B", "789C", "*0#D"];
  // Each stream has its own decoder: blocks of several live streams interleave (a call renegotiated, early media), and
  // one shared run would be reset by the other streams' silence, so no key would ever be counted (2026-11-23: an
  // answered waiting call had 3 streams and decoded nothing). Levels go into 100 ms slots, the loudest stream's.
  const state = { streams: 0, started: 0, levels: [], digits: "", decoders: [], seen: new Set() };
  let context = null;
  function goertzel(samples, rate, freq) {
    const k = 2 * Math.cos(2 * Math.PI * freq / rate); let a = 0, b = 0;
    for (let i = 0; i < samples.length; i++) { const c = samples[i] + k * a - b; b = a; a = c; }
    return (a * a + b * b - k * a * b) / (samples.length * samples.length);
  }
  function tap(stream) {
    if (!stream || state.seen.has(stream.id) || !stream.getAudioTracks().length) return;
    state.seen.add(stream.id); state.streams++;
    context = context || new AudioContext();
    context.resume();
    const source = context.createMediaStreamSource(stream);
    const node = context.createScriptProcessor(1024, 1, 1);   // ~21 ms blocks at 48 kHz
    const mute = context.createGain(); mute.gain.value = 0;
    source.connect(node); node.connect(mute); mute.connect(context.destination);
    let sum = 0, count = 0;
    const decoder = { current: null, run: 0, gap: 0 };
    state.decoders.push(decoder);
    if (!state.started) state.started = performance.now();
    node.onaudioprocess = (event) => {
      const x = event.inputBuffer.getChannelData(0), rate = context.sampleRate;
      for (let i = 0; i < x.length; i++) { sum += x[i] * x[i]; }
      count += x.length;
      if (count >= rate / 10) {
        const slot = Math.floor((performance.now() - state.started) / 100), level = Math.round(10 * Math.log10(sum / count + 1e-12));
        while (state.levels.length <= slot) state.levels.push(null);
        if (state.levels[slot] === null || level > state.levels[slot]) state.levels[slot] = level;
        sum = 0; count = 0;
      }
      const total = x.reduce((s, v) => s + v * v, 0) / x.length + 1e-12;
      const lows = LOW.map(f => goertzel(x, rate, f)), highs = HIGH.map(f => goertzel(x, rate, f));
      const li = lows.indexOf(Math.max(...lows)), hi = highs.indexOf(Math.max(...highs));
      // a key tone: one low and one high frequency together carry most of the energy, each clearly above its neighbours
      const pair = lows[li] + highs[hi];
      const otherLow = Math.max(...lows.filter((_, i) => i !== li)), otherHigh = Math.max(...highs.filter((_, i) => i !== hi));
      const isKey = total > 1e-6 && pair * 2 > total * 0.5 && lows[li] > 8 * otherLow && highs[hi] > 8 * otherHigh
                    && lows[li] > highs[hi] / 8 && highs[hi] > lows[li] / 8;
      const key = isKey ? KEYS[li][hi] : null;
      if (key && key === decoder.current) { decoder.run++; decoder.gap = 0; if (decoder.run === 2) state.digits += key; }
      else if (key) { decoder.current = key; decoder.run = 1; decoder.gap = 0; }
      else if (++decoder.gap >= 2) { decoder.current = null; decoder.run = 0; }
    };
    state.nodes = (state.nodes || []).concat([source, node]);
  }
  const descriptor = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "srcObject");
  Object.defineProperty(HTMLMediaElement.prototype, "srcObject", {
    configurable: true, get() { return descriptor.get.call(this); },
    set(value) { try { tap(value); } catch (e) { state.error = String(e); } return descriptor.set.call(this, value); } });
  const Original = window.RTCPeerConnection;
  if (Original) {
    window.RTCPeerConnection = function (...args) {
      const pc = new Original(...args);
      pc.addEventListener("track", (event) => { try { tap(event.streams[0] || new MediaStream([event.track])); } catch (e) { state.error = String(e); } });
      return pc;
    };
    window.RTCPeerConnection.prototype = Original.prototype;
    Object.setPrototypeOf(window.RTCPeerConnection, Original);
  }
  window.__farEnd = {
    report: () => ({ streams: state.streams, seconds: state.started ? (performance.now() - state.started) / 1000 : 0,
                     level_dbfs: state.levels.slice(), digits: state.digits, error: state.error || null }),
    reset: () => { state.levels = []; state.digits = ""; state.started = performance.now();
                   for (const d of state.decoders) { d.current = null; d.run = 0; d.gap = 0; } },
    tap,
  };
})();
