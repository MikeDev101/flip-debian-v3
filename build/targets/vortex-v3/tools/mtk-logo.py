#!/usr/bin/env python3

import argparse
import struct
import zlib
from pathlib import Path

from PIL import Image

HEADER_SIZE = 512
PARTITION_SIZE = 8388608
SCREEN_SIZE = (240, 320)


def unpack(data):
	magic, length = struct.unpack_from("<II", data)

	assert magic == 0x58881688
	assert data[8:12] == b"logo"

	payload = data[HEADER_SIZE:HEADER_SIZE + length]
	count, total = struct.unpack_from("<II", payload)

	assert total == length
	assert len(payload) == length
	assert 0 < count <= 1024

	offsets = list(struct.unpack_from(
		f"<{count}I", payload, 8
	))

	assert offsets[0] == 8 + count * 4
	assert offsets == sorted(set(offsets))
	assert offsets[-1] < total

	ends = offsets[1:] + [total]

	assets = [
		payload[start:end]
		for start, end in zip(offsets, ends)
	]

	for asset in assets:
		zlib.decompress(asset)

	return assets


def extract(data, output):
	output.mkdir(parents=True, exist_ok=True)

	for i, asset in enumerate(unpack(data)):
		raw = zlib.decompress(asset)

		(output / f"{i:02d}.raw").write_bytes(raw)
		(output / f"{i:02d}.zlib").write_bytes(asset)

		print(
			f"{i:02d}: {len(asset)} compressed, "
			f"{len(raw)} decoded"
		)

		if len(raw) == 307200:
			img = Image.frombytes(
				"RGBA", SCREEN_SIZE, raw,
				"raw", "BGRA"
			)

			img.save(output / f"{i:02d}.png")


def repack(data, replacements):
	assets = unpack(data)

	for index, path in replacements.items():
		original = zlib.decompress(assets[index])

		img = Image.open(path).convert("RGBA")
		assert img.size == SCREEN_SIZE

		raw = img.tobytes("raw", "BGRA")
		assert len(raw) == len(original)

		assets[index] = zlib.compress(raw, 9)

	offsets = []
	pos = 8 + len(assets) * 4

	for asset in assets:
		offsets.append(pos)
		pos += len(asset)

	payload = struct.pack("<II", len(assets), pos)
	payload += struct.pack(f"<{len(assets)}I", *offsets)
	payload += b"".join(assets)

	header = bytearray(data[:HEADER_SIZE])
	struct.pack_into("<I", header, 4, len(payload))

	result = bytes(header) + payload

	assert len(result) <= len(data)

	old_length = struct.unpack_from("<I", data, 4)[0]
	old_end = HEADER_SIZE + old_length

	trailing = data[old_end:]

	if replacements and any(b not in (0, 255) for b in trailing):
		raise ValueError(
			"Unrecognized trailing metadata; "
			"modified image generation blocked"
		)

	result += data[len(result):]

	assert unpack(result) == assets

	return result


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("image", type=Path)
	parser.add_argument("--extract", type=Path)
	parser.add_argument("--output", type=Path)
	parser.add_argument("--replace", action="append", default=[])
	args = parser.parse_args()

	data = args.image.read_bytes()
	assert len(data) == PARTITION_SIZE

	if args.extract:
		extract(data, args.extract)

	if args.output:
		replacements = {}

		for item in args.replace:
			index, path = item.split("=", 1)
			replacements[int(index)] = Path(path)

		result = repack(data, replacements)
		args.output.write_bytes(result)

		print(f"Saved {args.output}: {len(result)} bytes")


if __name__ == "__main__":
	main()
