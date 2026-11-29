#!/usr/bin/env python3
"""Refresh the tracked gallery of real phone framebuffer captures."""
import collections
import argparse
import json
import re
import pathlib

root = pathlib.Path(__file__).resolve().parents[1] / "screenshots"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--current", nargs=2, metavar=("SCREEN", "CAPTURE"))
args = parser.parse_args()
registry = root / "current.json"
current = json.loads(registry.read_text()) if registry.exists() else {}
milestone_file = root / "milestones.json"
milestones = json.loads(milestone_file.read_text()) if milestone_file.exists() else {}
if args.current:
    screen, capture = args.current
    if not re.fullmatch(r"[a-z0-9-]+", screen) or not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[A-Za-z0-9_.-]+", capture):
        parser.error("invalid screen or capture identifier")
    if not (root / (capture + "-main.png")).exists():
        parser.error("capture not found")
    previous = current.get(screen)
    if previous and previous != capture and previous not in milestones:
        for side in ("main", "outer"):
            (root / (previous + "-" + side + ".png")).unlink(missing_ok=True)
        # Keep the tracked UI reports pointing at the replacement frames.
        for document in [root.parent / "README.md", root.parent / "STATUS.md", *(root.parent / "docs").rglob("*.md")]:
            original = document.read_text()
            revised = original.replace(previous + "-main.png", capture + "-main.png").replace(previous + "-outer.png", capture + "-outer.png")
            if revised != original:
                document.write_text(revised)
    current[screen] = capture
    registry.write_text(json.dumps(current, indent=2) + "\n")

groups = collections.defaultdict(dict)
for path in root.glob("*.png"):
    for screen in ("main", "outer"):
        if path.stem.endswith("-" + screen):
            groups[path.stem[: -len(screen) - 1]][screen] = path.name
lines = ["# Phone screenshots", "", "Actual framebuffer captures from the phone. "
         "Main display: 240 × 320. Outer display: 128 × 128. "
         "Current screens and meaningful milestones only. Newest captures appear first.", "",
         "The physical outer panel was confirmed working by the user after the "
         "controller wake and SPI refresh fix on 2026-11-15. Images below are "
         "framebuffer captures; host previews are kept separately in docs/ui.", "",
         "Camera save/error and call-volume poses use isolated fixtures with synthetic data "
         "on the real framebuffer; they prove presentation, not a real call or photo outcome. "
         "Native lifecycle/outcome acceptance is recorded separately in STATUS.md. "
         "An outer frame captured while the lid is open can be the last inactive cover frame; "
         "it is not proof that the closed panel's live clock is current.", ""]
# Curated text of a day (captions, tables written by hand or by tools/acceptance/phone-journey --publish) is data,
# curated.json {"YYYY-MM-DD": "markdown under the day's heading"}: this script is the README's only writer, so a
# regeneration never drops it. A capture a day's curated text already shows gets no block of its own.
curated_file = root / "curated.json"
curated = json.loads(curated_file.read_text()) if curated_file.exists() else {}


def day_of(key):
    return f"{key[:4]}-{key[4:6]}-{key[6:8]}"


for day in sorted({day_of(key) for key in groups} | set(curated), reverse=True):
    body = curated.get(day, "")
    lines += [f"## {day}", ""]
    if body:
        lines += body.rstrip("\n").split("\n") + [""]
    for key in sorted(groups, reverse=True):
        if day_of(key) != day or any(name in body for name in groups[key].values()):
            continue
        time = f"{key[9:11]}:{key[11:13]}:{key[13:15]}"
        label = key[16:].replace("-", " ")
        if key in milestones:
            label += " — milestone: " + milestones[key]
        lines += [f"### {time} · {label}", "", "| Main | Outer |", "| --- | --- |"]
        pics = groups[key]
        lines += ["| " + " | ".join(f"![{s} display]({pics[s]})" if s in pics else "—"
                                    for s in ("main", "outer")) + " |", ""]
(root / "README.md").write_text("\n".join(lines))
