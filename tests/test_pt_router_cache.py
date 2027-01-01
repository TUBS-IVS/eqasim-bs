"""Prefetch cache in front of the batch pt router (ADR-0196, audit package H)."""
import functools
import logging

import pandas as pd
import pytest

from braunschweig.data.transit import connections
from braunschweig.data.transit.connections import TASK_COLUMNS
from braunschweig.data.transit.router_cache import PrefetchRouter, task_keys
from tests.pt_router_fake import FakeRouter


def _tasks(prefix, n, offset=0.0):
    return pd.DataFrame([(f"{prefix}{i}", 1000.0 * i, 0.5, 2000.0, 3000.0 + i, 3600.0 * (i % 5) + offset)
                         for i in range(n)], columns=TASK_COLUMNS)


def _sorted(frame):
    return frame.sort_values(list(frame.columns)).reset_index(drop=True)


def test_rounds_inside_a_prefetch_get_the_direct_answers_with_one_router_call(caplog):
    """Defects: an answer read for another task (wrong key or relabel), lost legs rows, extra JVM calls."""
    fake = FakeRouter()
    cached = PrefetchRouter(fake, label="test")
    superset = pd.concat([_tasks("a", 40, offset) for offset in (0.0, 1800.0, -1800.0)], ignore_index=True)
    with caplog.at_level(logging.INFO):
        with cached.prefetched(superset):
            # two narrowed rounds with their own identifiers, one with a task content asked twice
            for offset in (1800.0, -1800.0):
                round_tasks = _tasks("r", 40, offset).iloc[::3].reset_index(drop=True)
                round_tasks = pd.concat([round_tasks, round_tasks.iloc[:1].assign(identifier="dup")],
                                        ignore_index=True)
                trips, legs = cached(round_tasks)
                direct_trips, direct_legs = FakeRouter()(round_tasks, allow_no_route_at_all=True)
                pd.testing.assert_frame_equal(_sorted(trips), _sorted(direct_trips))
                pd.testing.assert_frame_equal(_sorted(legs), _sorted(direct_legs))
    assert fake.calls == 1 and fake.batches == [120]
    assert cached.fallback_tasks == 0
    assert {k for k in task_keys(superset)} == fake.asked


def test_a_task_outside_the_prefetch_is_routed_and_counted_as_fallback(caplog):
    fake = FakeRouter()
    cached = PrefetchRouter(fake, label="test")
    with caplog.at_level(logging.INFO):
        with cached.prefetched(_tasks("a", 10)):
            trips, _ = cached(pd.concat([_tasks("a", 10), _tasks("x", 3, offset=7.0)], ignore_index=True))
    assert fake.calls == 2 and fake.batches == [10, 3]
    assert cached.fallback_tasks == 3 and cached.fallback_calls == 1
    assert any(r.levelno == logging.WARNING and "fallback" in r.getMessage() for r in caplog.records)
    # the fallback call judges no-route over the whole request, so the narrow batch is routed leniently
    assert fake.kwargs[1] == {"allow_no_route_at_all": True}


def test_no_route_at_all_is_strict_over_the_whole_request_outside_a_block_only():
    """The 'no route at all = broken run' rule judges the superset and the caller's whole request (ADR-0196
    decision 2), never a narrowed round inside a prefetched block."""
    fake = FakeRouter(answer=lambda key: None if key[4] > 0 else "walk")
    cached = PrefetchRouter(fake, label="test")
    with pytest.raises(ValueError, match="no trips row at all"):
        cached.prefetch(_tasks("a", 3, offset=10.0))           # superset without any route: strict
    cached.prefetch(_tasks("a", 3, offset=20.0), allow_no_route_at_all=True)
    with cached.prefetched(_tasks("a", 3, offset=30.0), allow_no_route_at_all=True):
        trips, _ = cached(_tasks("b", 3, offset=30.0))          # narrowed round, all cached, no route: tolerated
        assert trips.empty
    with pytest.raises(ValueError, match="no trips row at all"):
        cached(_tasks("c", 3, offset=20.0))                     # outside a block, all cached, no route: strict
    # a superset whose new part has no route but whose cached part has one is not broken (judged as a whole)
    cached.prefetch(_tasks("w", 1, offset=0.0))                 # departure 0: a route
    cached.prefetch(pd.concat([_tasks("w", 1, offset=0.0), _tasks("n", 3, offset=40.0)], ignore_index=True))
    assert fake.kwargs[-1] == {"allow_no_route_at_all": True}


def test_a_later_batch_without_any_route_keeps_the_earlier_answers(monkeypatch, tmp_path):
    """The last stay of a search may have no way back at any departure asked for. The Java tool then leaves files of zero
    bytes; the search goes on with "no connection", because the way out has a route, and the earlier answers stay."""
    def java(_context, _command, arguments):
        args = dict(zip(arguments[::2], arguments[1::2]))
        trips, legs = FakeRouter(answer=lambda key: None if key[4] >= 7200.0 else ("pt", 1, ["s1", "s2"]))(
            pd.read_csv(args["--input-path"]), allow_no_route_at_all=True)
        for frame, path in ((trips, args["--output-trips-path"]), (legs, args["--output-legs-path"])):
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(frame.to_csv(index=False) if len(frame) else "")

    monkeypatch.setattr(connections.eqasim, "run", java)
    router = PrefetchRouter(functools.partial(connections.route_batch, None, config_path="c", threads=1,
                                              work_dir=str(tmp_path)), label="test")

    def connected(tasks):
        trips, legs = router(tasks)
        return connections.connection_mask(trips, legs, inside_stop_ids={"s1", "s2"}, walk_max_m=5000.0,
                                           task_ids=tasks["identifier"], latest_arrival_s=104400.0).tolist()

    way_out = _tasks("a", 2)                                     # departures 0 and 3600: both have a route
    way_back = _tasks("z", 2, offset=7200.0)                     # no route at any departure
    assert connected(way_out) == [True, True]
    with router.prefetched(pd.concat([way_out, way_back], ignore_index=True)):  # strict, as the portal stage asks
        assert connected(way_back) == [False, False]
    assert connected(way_out) == [True, True]
    assert router.calls == 2
    with pytest.raises(ValueError, match="no trips row at all"):  # a batch without any route is a broken run
        router.prefetch(_tasks("y", 2, offset=9000.0))
