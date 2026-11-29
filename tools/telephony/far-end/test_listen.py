"""listen.js, the far end's keypad-tone decoder, run under Node with a stand-in audio graph: a key tone on one stream
while other streams play silence, their blocks interleaved as the browser delivers them. With one shared decoder the
other streams' silence reset every run and no key was counted (an answered waiting call: 3 streams, nothing decoded,
2026-11-23). Also one stream alone, two keys in order, and the levels kept in 100 ms slots."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

LISTEN = Path(__file__).with_name("listen.js")
HARNESS = r"""
const fs = require("fs"), vm = require("vm");
let now = 0;
const nodes = [];
class AudioContext {
  constructor() { this.sampleRate = 48000; this.destination = {}; }
  resume() {}
  createMediaStreamSource(stream) { return { stream, connect() {} }; }
  createScriptProcessor() { const n = { connect() {}, onaudioprocess: null }; nodes.push(n); return n; }
  createGain() { return { gain: {}, connect() {} }; }
}
function HTMLMediaElement() {}
Object.defineProperty(HTMLMediaElement.prototype, "srcObject", { configurable: true, get() { return null; }, set(v) {} });
const sandbox = { window: {}, HTMLMediaElement, AudioContext, performance: { now: () => now }, Math, Set, Object, String };
sandbox.window.RTCPeerConnection = undefined;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const farEnd = sandbox.window.__farEnd;
const spec = JSON.parse(process.argv[3]);      // {streams: N, plan: [[stream, key or null, blocks], ...]}
for (let i = 0; i < spec.streams; i++) farEnd.tap({ id: "s" + i, getAudioTracks: () => [1] });
const LOW = {1: 697, 2: 697, 3: 697, 4: 770, 5: 770, 6: 770, 7: 852, 8: 852, 9: 852, 0: 941};
const HIGH = {1: 1209, 2: 1336, 3: 1477, 4: 1209, 5: 1336, 6: 1477, 7: 1209, 8: 1336, 9: 1477, 0: 1336};
let phase = 0;
function block(key) {
  const x = new Float32Array(1024);
  for (let i = 0; i < x.length; i++, phase++)
    x[i] = key === null ? 0 : 0.25 * Math.sin(2 * Math.PI * LOW[key] * phase / 48000) + 0.25 * Math.sin(2 * Math.PI * HIGH[key] * phase / 48000);
  return { inputBuffer: { getChannelData: () => x } };
}
for (const [blocks, keys] of spec.plan) {          // each step: every stream gets one block, in turn
  for (let b = 0; b < blocks; b++) {
    for (let s = 0; s < spec.streams; s++) nodes[s].onaudioprocess(block(keys[s]));
    now += 1024 / 48;
  }
}
console.log(JSON.stringify(farEnd.report()));
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class Listen(unittest.TestCase):
    def run_plan(self, streams, plan):
        out = subprocess.run(["node", "-e", HARNESS, "x", str(LISTEN), json.dumps({"streams": streams, "plan": plan})],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_one_stream_two_keys(self):
        report = self.run_plan(1, [[10, [None]], [8, [5]], [10, [None]], [8, [8]], [10, [None]]])
        self.assertEqual(report["digits"], "58")

    def test_a_key_on_one_of_three_interleaved_streams(self):
        report = self.run_plan(3, [[10, [None, None, None]], [8, [None, 5, None]], [10, [None, None, None]]])
        self.assertEqual(report["digits"], "5")
        self.assertEqual(report["streams"], 3)

    def test_levels_are_time_slots_with_the_loudest_stream(self):
        report = self.run_plan(3, [[47, [None, 5, None]]])        # 1 s of a tone on one stream, silence on two
        levels = [v for v in report["level_dbfs"] if v is not None]
        self.assertTrue(9 <= len(report["level_dbfs"]) <= 11, report["level_dbfs"])
        self.assertTrue(all(v > -20 for v in levels), levels)    # the tone's level, never the silent streams'


if __name__ == "__main__":
    unittest.main()
