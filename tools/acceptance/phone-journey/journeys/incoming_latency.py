"""How long an incoming call takes to reach the screen, on the phone (screen review D6: measured on the host only,
0.7 s, where events come from a file). The far end calls the silenced phone three times, unanswered; each time
tools/acceptance/incoming-latency/measure.py, run on the phone, times from the radio adapter publishing the
incoming call to the main display changing. The three missed calls are then deleted through Call history's Select
and the call log compared with before. Budget (key to screen): 50 ms is the interface's own; a call
arriving is held to 300 ms here, the time a person starts to notice a delay. Needs tools/telephony/far-end."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import statistics
import subprocess
import time

import journey as j

MEASURE = j.TOOLS / "acceptance/incoming-latency/measure.py"
CALLS, BUDGET_MS = 3, 300


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    before = phone.call_log()
    latencies = []
    try:
        with phone.silent():
            for n in range(CALLS):
                phone.home()
                timer = subprocess.Popen([str(j.TOOLS / "flip"), "run", str(MEASURE), "--", "python3 -B ./measure.py 120"],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                time.sleep(3)                                      # listening before the far end dials
                phone.missed_call()
                out, _ = timer.communicate(timeout=180)
                answer = json.loads(out.strip().splitlines()[-1]) if out.strip() else {"error": "no answer from the timer"}
                if "latency_ms" not in answer:
                    raise j.JourneyError(f"call {n + 1}: {answer.get('error')}")
                # what the screen changed to: the incoming call's page (its softkeys), read and removed
                raw = phone.ssh("cat /run/flip-latency-shown.raw; rm -f /run/flip-latency-shown.raw", binary=True)
                shown = j.Image.frombytes("RGBA", (256, len(raw) // 1024), raw, "raw", "BGRA").convert("RGB").crop((0, 0, 240, len(raw) // 1024))
                text = j.read(shown)
                if not (j.shows(text, "Answer") or j.shows(text, "Incoming") or j.shows(text, "Decline")):
                    raise j.JourneyError(f"call {n + 1}: what changed on the screen is not the incoming call's page")
                latencies.append(answer["latency_ms"])
                note = " (the screen had already changed when the poll saw the call)" if answer.get("within_one_poll") else ""
                phone.steps.append(f"call {n + 1}: the incoming call's page {answer['latency_ms']} ms after the adapter published it{note}")
    finally:
        made = [row for row in phone.call_log() if row not in before]
        if made and phone.call_log()[len(made):] == before:
            phone.call_history_select()
            phone.delete_ticked(1, "Delete calls?", "1 call" if len(made) == 1 else f"{len(made)} calls")
        if phone.call_log() != before:
            raise j.JourneyError("the call log is not what it was before the journey")
        phone.steps.append("the journey's missed calls deleted; the call log as before")
        phone.home()
    median = statistics.median(latencies)
    phone.steps.append(f"median {median} ms over {len(latencies)} calls (budget {BUDGET_MS} ms)")
    if median > BUDGET_MS:
        raise j.JourneyError(f"an incoming call reaches the screen in {median} ms (median), over {BUDGET_MS} ms")
