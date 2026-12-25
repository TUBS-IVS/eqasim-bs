"""Vehicle trajectories inside the city, from link-enter events, and the light points of the moving vehicles."""

from __future__ import annotations

from dataclasses import dataclass

import numba as nb
import numpy as np

SPEED_WITHOUT_NEXT_EVENT_M_S = 9.0  # a vehicle that leaves the box after this link
LONGEST_LINK_TIME_S = 900.0
KIND_LEAVES_TRAFFIC, KIND_ENTERS_LINK, CLASS_TRUCK = 4, 1, 1  # tens and units of the event code, see extract/events.py
MINUTES = 1800


@dataclass
class Trajectories:
    t0: np.ndarray  # seconds of day when the vehicle enters the link
    t1: np.ndarray  # and leaves it; never later than the t0 of the vehicle's next record
    link: np.ndarray
    follow: np.ndarray  # the vehicle's next record, or -1
    truck: np.ndarray
    xy: np.ndarray  # start and end point per link
    record: np.ndarray  # records sorted by minute: record[pointer[m]:pointer[m + 1]] drive in minute m
    pointer: np.ndarray
    share_assumed: float  # fallback: movements without a later event in the box end at an assumed speed


def trajectories(events, region) -> Trajectories:
    order = np.lexsort((np.arange(len(events["ev_t"])), events["ev_veh"]))
    t, link, vehicle, kind = (events[k][order] for k in ("ev_t", "ev_link", "ev_veh", "ev_kind"))
    t = t.astype(np.float64)
    same = np.r_[vehicle[1:] == vehicle[:-1], False]
    xy = region["l_xy"].astype(np.float64)
    length = np.hypot(xy[:, 2] - xy[:, 0], xy[:, 3] - xy[:, 1])
    _, node = np.unique(np.r_[region["l_fr"], region["l_to"]], return_inverse=True)
    from_node, to_node = node[: len(length)], node[len(length) :]
    next_link, next_t, next_kind = np.r_[link[1:], -1], np.r_[t[1:], np.inf], np.r_[kind[1:], 0]
    drives_on = (next_kind // 10 == KIND_ENTERS_LINK) & (from_node[next_link] == to_node[link])
    parks = (next_kind // 10 == KIND_LEAVES_TRAFFIC) & (next_link == link)
    joined = same & (drives_on | parks)
    assumed = t + np.maximum(length[link] / SPEED_WITHOUT_NEXT_EVENT_M_S, 1.0)
    end = np.where(joined, next_t, np.minimum(assumed, np.where(same, next_t, np.inf)))
    follow = np.where(joined & (next_kind // 10 == KIND_ENTERS_LINK), np.arange(len(t)) + 1, -1)
    moves = np.nonzero(kind // 10 != KIND_LEAVES_TRAFFIC)[0]
    renumber = np.full(len(t), -1, np.int64)
    renumber[moves] = np.arange(len(moves))
    follow = np.where(follow[moves] >= 0, renumber[np.maximum(follow[moves], 0)], -1)
    t0 = t[moves]
    t1 = np.minimum(end[moves], t0 + LONGEST_LINK_TIME_S)
    record, pointer = _by_minute(t0, t1)
    share_assumed = float((~joined[moves]).mean())
    return Trajectories(t0, t1, link[moves], follow, kind[moves] % 10 == CLASS_TRUCK, xy, record, pointer, share_assumed)


def _by_minute(t0: np.ndarray, t1: np.ndarray):
    first, last = (t0 // 60).astype(int), (t1 // 60).astype(int)
    spans = np.minimum(last - first + 1, int(LONGEST_LINK_TIME_S // 60) + 1)
    record = np.repeat(np.arange(len(t0)), spans)
    minute = np.repeat(first, spans) + np.arange(len(record)) - np.repeat(np.cumsum(spans) - spans, spans)
    keep = minute < MINUTES
    record, minute = record[keep], minute[keep]
    order = np.argsort(minute, kind="stable")
    return record[order], np.searchsorted(minute[order], np.arange(MINUTES + 1))


def driving(moves: Trajectories, t: float) -> np.ndarray:
    """Records of the vehicles that drive at second ``t``, one per vehicle: a record ends where the next one begins."""
    minute = int(t // 60)
    record = moves.record[moves.pointer[minute] : moves.pointer[minute + 1]]
    return record[(moves.t0[record] <= t) & (t < moves.t1[record])]


@nb.njit(cache=False)
def _advance(record, time, t0, t1, link, follow, xy, lane_offset_m, out, alive):
    for i in range(len(record)):
        r, t = record[i], time[i]
        alive[i] = True
        while t > t1[r]:
            if follow[r] < 0:
                alive[i] = False
                break
            r = follow[r]
        l = link[r]
        share = min(max((t - t0[r]) / max(t1[r] - t0[r], 1e-9), 0.0), 1.0)  # two events in one second: no duration
        ex, ey = xy[l, 2] - xy[l, 0], xy[l, 3] - xy[l, 1]
        n = (ex * ex + ey * ey) ** 0.5 + 1e-9
        out[i, 0] = xy[l, 0] + share * ex + lane_offset_m * ey / n
        out[i, 1] = xy[l, 1] + share * ey - lane_offset_m * ex / n
        out[i, 2] = ex / n
        out[i, 3] = ey / n


def positions(moves: Trajectories, record: np.ndarray, time: np.ndarray, lane_offset_m: float = 2.6):
    """x, y and driving direction of vehicles at the given times, following each vehicle from link to link."""
    out, alive = np.zeros((len(record), 4)), np.zeros(len(record), bool)
    _advance(record, time, moves.t0, moves.t1, moves.link, moves.follow, moves.xy, lane_offset_m, out, alive)
    return out, alive
