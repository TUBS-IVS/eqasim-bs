"""One pass over the MATSim events: traffic counts per link and quarter hour, and vehicle movements inside a box.

usage: python -I - <matsim_output directory> <centre x> <centre y> <half width in metres>   (npz on standard output)

Coordinates are EPSG:25832. The events file of a full run has tens of gigabytes, so it is streamed through a compiled
scanner that reads the attributes at their byte positions instead of parsing XML.
"""

import csv
import gzip
import io
import json
import os
import subprocess
import sys
import time

import numba as nb
import numpy as np

SECONDS_PER_BIN, BINS = 900, 120  # quarter hours, 00:00 to 30:00
CLASSES = ("car", "truck", "bus", "tram", "rail", "other")
MAXIMUM_MOVEMENTS = 60_000_000
CHUNK = 1 << 26

# counters returned with the table
BYTES_USED, UNKNOWN_LINK, FIRST_CLASS, AFTER_LAST_BIN, NOT_STORED = 0, 1, 2, 10, 11


def log(*values):
    print(*values, file=sys.stderr, flush=True)


def read_links(path, centre_x, centre_y, half_width_m):
    """Link ids in file order and whether both ends of a link are close to the centre."""
    ids, inside = [], []
    with gzip.open(path, "rt", newline="") as handle:
        rows = csv.reader(handle, delimiter=";")
        geometry = next(rows).index("geometry")
        for row in rows:
            points = row[geometry][row[geometry].index("(") + 1 : row[geometry].rindex(")")].split(",")
            (x0, y0), (x1, y1) = (map(float, points[i].split()[:2]) for i in (0, -1))
            ids.append(row[0])
            inside.append(
                min(abs(x0 - centre_x), abs(x1 - centre_x)) < half_width_m
                and min(abs(y0 - centre_y), abs(y1 - centre_y)) < half_width_m
            )
    return ids, np.array(inside, np.bool_)


@nb.njit(nogil=True)
def scan(buffer, size, row_of_link, inside, counts, time_s, link, vehicle, kind, stored, stats):
    """Read complete lines of ``<event time="..." type="..." link="..." vehicle="..." .../>``.

    Codes in ``kind``: tens = event (1 enters a link, 3 enters traffic, 4 leaves traffic), units = vehicle class.
    ``vehicle`` is a 32-bit hash of the vehicle id: movements only need to tell vehicles apart.
    """
    at = 0
    while True:
        end = at
        while end < size and buffer[end] != 10:
            end += 1
        if end >= size:
            break
        if end - at > 40 and buffer[at] == 9 and buffer[at + 1] == 60 and buffer[at + 2] == 101:  # "\t<e"vent
            p, seconds = at + 14, 0
            while 48 <= buffer[p] <= 57:
                seconds = seconds * 10 + (buffer[p] - 48)
                p += 1
            while buffer[p] != 34:
                p += 1
            p += 8  # first letter of the type
            event = 0
            if buffer[p] == 101 and buffer[p + 1] == 110 and buffer[p + 7] == 32:  # "entered link"
                event = 1
            elif buffer[p] == 118:  # "vehicle enters / leaves traffic"
                event = 3 if buffer[p + 8] == 101 else 4
            if event:
                q = p + 8
                while not (
                    buffer[q] == 108
                    and buffer[q + 1] == 105
                    and buffer[q + 2] == 110
                    and buffer[q + 3] == 107
                    and buffer[q + 4] == 61
                ):
                    q += 1  # link=
                q += 6
                number, numeric = 0, True
                while buffer[q] != 34:
                    if 48 <= buffer[q] <= 57:
                        number = number * 10 + (buffer[q] - 48)
                    else:
                        numeric = False
                    q += 1
                if not numeric or number >= row_of_link.size or row_of_link[number] < 0:
                    stats[UNKNOWN_LINK] += 1
                else:
                    row = row_of_link[number]
                    while not (buffer[q] == 118 and buffer[q + 1] == 101 and buffer[q + 2] == 104 and buffer[q + 7] == 61):
                        q += 1  # vehicle=
                    q += 9
                    key, colon = np.uint32(2166136261), 0  # FNV-1a
                    while buffer[q] != 34:
                        key = np.uint32((np.uint32(key ^ np.uint32(buffer[q])) * np.uint32(16777619)) & 0xFFFFFFFF)
                        if buffer[q] == 58 and colon == 0:
                            colon = q
                        q += 1
                    last = buffer[q - 1]
                    if colon:  # "<person>:car", "<person>:routing" (#846), "<carrier>:truck"
                        letter = buffer[colon + 1]
                        group = 0 if letter in (99, 114) else (1 if letter == 116 else 5)
                    else:  # "..._bus", "..._tram", "..._rail"
                        group = 2 if last == 115 else (3 if last == 109 else (4 if last == 108 else 5))
                    if event == 1:
                        stats[FIRST_CLASS + group] += 1
                        if seconds // SECONDS_PER_BIN < counts.shape[1]:
                            counts[row, seconds // SECONDS_PER_BIN, group] += 1
                        else:
                            stats[AFTER_LAST_BIN] += 1
                    if inside[row]:
                        if stored < time_s.size:
                            time_s[stored], link[stored], vehicle[stored], kind[stored] = seconds, row, key, event * 10 + group
                            stored += 1
                        else:
                            stats[NOT_STORED] += 1
        at = end + 1
    stats[BYTES_USED] = at
    return stored


def main(directory, centre_x, centre_y, half_width_m):
    links, events = (os.path.join(directory, name) for name in ("output_links.csv.gz", "output_events.xml.gz"))
    ids, inside = read_links(links, centre_x, centre_y, half_width_m)
    numeric = [int(i) if i.isdigit() else -1 for i in ids]
    row_of_link = np.full(max(numeric) + 1, -1, np.int32)
    for row, number in enumerate(numeric):
        if number >= 0:
            row_of_link[number] = row
    log("links", len(ids), "with a non-numeric id", sum(n < 0 for n in numeric), "in the box", int(inside.sum()))

    counts = np.zeros((len(ids), BINS, len(CLASSES)), np.uint16)
    time_s, link = np.zeros(MAXIMUM_MOVEMENTS, np.uint32), np.zeros(MAXIMUM_MOVEMENTS, np.int32)
    vehicle, kind = np.zeros(MAXIMUM_MOVEMENTS, np.uint32), np.zeros(MAXIMUM_MOVEMENTS, np.uint8)
    stats, stored, filled, total, began = np.zeros(16, np.int64), 0, 0, 0, time.time()
    buffer = np.zeros(CHUNK + (1 << 16), np.uint8)
    view = memoryview(buffer)
    process = subprocess.Popen(["gzip", "-dc", events], stdout=subprocess.PIPE, bufsize=0)
    while True:
        got = process.stdout.readinto(view[filled:CHUNK])
        filled += got
        total += got
        if filled > CHUNK // 2 or not got:
            stored = scan(buffer, filled, row_of_link, inside, counts, time_s, link, vehicle, kind, stored, stats)
            used = int(stats[BYTES_USED])
            buffer[: filled - used] = buffer[used:filled].copy()
            filled -= used
        if not got:
            break
    if process.wait() != 0:
        raise RuntimeError(f"gzip failed on {events}")
    log(f"{total / 1e9:.1f} GB in {time.time() - began:.0f} s; movements in the box {stored}; counters {stats.tolist()}")
    if stats[UNKNOWN_LINK] or stats[NOT_STORED]:
        raise ValueError(f"{stats[UNKNOWN_LINK]} events on unknown links, {stats[NOT_STORED]} movements beyond the storage limit")
    if counts.max() == np.iinfo(counts.dtype).max:
        raise OverflowError("A traffic count reached the limit of its number type")
    used = np.nonzero(counts)
    out = io.BytesIO()
    np.savez_compressed(
        out,
        link_ids=np.array(ids),
        city=inside,
        c_link=used[0].astype(np.int32),
        c_bin=used[1].astype(np.uint8),
        c_cls=used[2].astype(np.uint8),
        c_n=counts[used],
        ev_t=time_s[:stored],
        ev_link=link[:stored],
        ev_veh=vehicle[:stored],
        ev_kind=kind[:stored],
        stats=stats,
        sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in (links, events)]),
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(sys.argv[1], *map(float, sys.argv[2:5]))
