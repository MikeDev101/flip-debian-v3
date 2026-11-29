#!/usr/bin/env python3
"""Build the phone's frequency-ranked English keypad dictionary.

Requires wordfreq==3.1.1 on the build host only. The resulting data is
CC BY-SA 4.0; attribution and upstream notices accompany it on the phone.
"""
import pathlib
from wordfreq import top_n_list

root = pathlib.Path(__file__).resolve().parents[1]
dest = root / "build/rootfs-overlay/usr/share/flip/t9-en.tsv"
keys = str.maketrans("abcdefghijklmnopqrstuvwxyz", "22233344455566677778889999")
words = [w for w in top_n_list("en", 100000)
         if w.isascii() and w.isalpha() and 1 <= len(w) <= 24][:60000]
entries = sorted((w.translate(keys), rank, w) for rank, w in enumerate(words))
dest.parent.mkdir(parents=True, exist_ok=True)
with dest.open("w") as f:
    f.write("# English T9 data derived from wordfreq 3.1.1, Robyn Speer\n")
    f.write("# CC BY-SA 4.0; see t9-NOTICE.txt. Columns: keypad, rank, word\n")
    for digits, rank, word in entries:
        f.write(f"{digits}\t{rank}\t{word}\n")
print(f"{len(entries)} words -> {dest}")
