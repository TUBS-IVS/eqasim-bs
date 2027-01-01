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
    assert fake.kwargs[1] == {"allow_no_route_at_all": True}   # the prefetch has found a route, so the router works


def test_no_route_at_all_is_a_broken_run_until_a_call_has_found_one():
    """One route shows that the router works. Until then a call in which nobody gets a route is a broken run; from then on
    it is a normal outcome, because the later calls ask for those who are left (ADR-0196 decision 2)."""
    fake = FakeRouter(answer=lambda key: None if key[4] > 0 else "walk")
    cached = PrefetchRouter(fake, label="test")
    with pytest.raises(ValueError, match="no trips row at all"):
        cached(_tasks("a", 3, offset=10.0))
    with pytest.raises(ValueError, match="no trips row at all"):
        cached.prefetch(_tasks("a", 3, offset=10.0))
    trips, _ = cached(_tasks("w", 2))                           # departures 0 and 3600: only the first has a route
    assert trips["identifier"].tolist() == ["w0"]
    assert cached(_tasks("a", 3, offset=10.0))[0].empty         # a direct call
    with cached.prefetched(_tasks("b", 3, offset=30.0)):        # the superset of a search loop
        assert cached(_tasks("c", 3, offset=30.0))[0].empty     # a round answered from it
        assert cached(_tasks("d", 3, offset=50.0))[0].empty     # a round outside of it
    assert [k["allow_no_route_at_all"] for k in fake.kwargs] == [False] * 3 + [True] * 3


def test_a_later_batch_without_any_route_keeps_the_earlier_answers(monkeypatch, tmp_path):
    """The last stay of a search may have no route at any departure asked for. The Java tool then leaves files of zero
    bytes; the search goes on with "no connection", and the earlier answers stay."""
    def java(_context, _command, arguments):
        args = dict(zip(arguments[::2], arguments[1::2]))
        trips, legs = FakeRouter(answer=lambda key: None if key[4] >= 7200.0 else ("pt", 1, ["s1", "s2"]))(
            pd.read_csv(args["--input-path"]), allow_no_route_at_all=True)
        for frame, path in ((trips, args["--output-trips-path"]), (legs, args["--output-legs-path"])):
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(frame.to_csv(index=False) if len(frame) else "")

    monkeypatch.setattr(connections.eqasim, "run", java)
    route = functools.partial(connections.route_batch, None, config_path="c", threads=1, work_dir=str(tmp_path))
    router = PrefetchRouter(route, label="test")

    def connected(tasks):
        trips, legs = router(tasks)
        return connections.connection_mask(trips, legs, inside_stop_ids={"s1", "s2"}, walk_max_m=5000.0,
                                           task_ids=tasks["identifier"], latest_arrival_s=104400.0).tolist()

    planned = _tasks("a", 2)                                     # departures 0 and 3600: both have a route
    left = _tasks("z", 2, offset=7200.0)                         # no route at any departure
    assert connected(planned) == [True, True]
    with router.prefetched(left):
        assert connected(left) == [False, False]
    assert connected(planned) == [True, True]
    assert router.calls == 2
    with pytest.raises(ValueError, match="no trips row at all"):  # the first call of a router: a broken run
        PrefetchRouter(route, label="test")(left)
