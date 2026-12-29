"""Routing state machine and K ladder (core/routing.py): pure functions, no I/O."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR = a temp folder, never ./data)
from core import routing  # noqa: E402
from core.routing import ACTIVE, BUILDING, DEGRADED, LAYA_ONLY, LEARNING, REPAIRING, KeyState  # noqa: E402
from core.settings import DEFAULTS  # noqa: E402

S = dict(DEFAULTS)


def active(k=25):
    return KeyState(state=ACTIVE, k=k, parser_version=1, jobs=1)


class TestRoute(unittest.TestCase):
    def test_laya_states_route_to_laya(self):
        for st in (LEARNING, BUILDING, REPAIRING, LAYA_ONLY):
            ks = KeyState(state=st)
            self.assertEqual([routing.route(ks) for _ in range(30)], ["laya"] * 30, st)
            self.assertEqual(ks.n_requests, 30)
            self.assertEqual(ks.n_since_check, 0)

    def test_every_kth_request_is_a_check(self):
        ks = active(k=10)
        routes = [routing.route(ks) for _ in range(30)]
        self.assertEqual([i + 1 for i, r in enumerate(routes) if r == "both"], [10, 20, 30])
        self.assertEqual(routes.count("parser"), 27)

    def test_degraded_is_still_parser(self):
        ks = KeyState(state=DEGRADED, k=10, parser_version=1)
        self.assertEqual(routing.route(ks), "parser")


class TestLadder(unittest.TestCase):
    def test_next_rung(self):
        L = [10, 25, 50, 100, 200]
        self.assertEqual(routing.next_rung(10, L), 25)
        self.assertEqual(routing.next_rung(25, L), 50)
        self.assertEqual(routing.next_rung(100, L), 200)
        self.assertEqual(routing.next_rung(200, L), 200)  # cap

    def test_three_good_checks_move_k_up(self):
        ks = active(k=25)
        self.assertIsNone(routing.on_check(ks, 1.0, S))
        self.assertIsNone(routing.on_check(ks, 0.97, S))
        self.assertEqual(ks.k, 25)
        routing.on_check(ks, 0.95, S)  # 0.95 counts as good (>=)
        self.assertEqual(ks.k, 50)
        self.assertEqual(ks.good_streak, 0)

    def test_climb_to_cap(self):
        ks = active(k=10)
        for _ in range(3 * 10):
            routing.on_check(ks, 1.0, S)
        self.assertEqual(ks.k, 200)

    def test_mid_check_resets_good_streak(self):
        ks = active(k=25)
        routing.on_check(ks, 1.0, S)
        routing.on_check(ks, 1.0, S)
        routing.on_check(ks, 0.9, S)  # between LOW and HIGH
        routing.on_check(ks, 1.0, S)
        self.assertEqual(ks.k, 25)
        self.assertEqual(ks.state, ACTIVE)

    def test_low_check_degrades_to_k10(self):
        ks = active(k=100)
        self.assertIsNone(routing.on_check(ks, 0.7, S))
        self.assertEqual((ks.state, ks.k, ks.bad_streak), (DEGRADED, 10, 1))
        self.assertEqual(routing.route(ks), "parser")  # still served by the parser

    def test_degraded_recovers_on_good_check(self):
        ks = active(k=100)
        routing.on_check(ks, 0.7, S)
        routing.on_check(ks, 0.99, S)
        self.assertEqual((ks.state, ks.k), (ACTIVE, 10))

    def test_two_low_in_a_row_repair(self):
        ks = active(k=50)
        self.assertIsNone(routing.on_check(ks, 0.7, S))
        self.assertEqual(routing.on_check(ks, 0.75, S), "repair")
        self.assertEqual(ks.state, REPAIRING)
        self.assertEqual(routing.route(ks), "laya")  # Laya serves until the repair is validated
        self.assertEqual(ks.jobs, 2)

    def test_two_low_not_in_a_row_no_repair(self):
        ks = active(k=50)
        routing.on_check(ks, 0.7, S)
        routing.on_check(ks, 0.9, S)
        self.assertIsNone(routing.on_check(ks, 0.7, S))
        self.assertEqual(ks.state, DEGRADED)

    def test_break_once_repair(self):
        ks = active(k=200)
        self.assertEqual(routing.on_check(ks, 0.3, S), "repair")
        self.assertEqual((ks.state, ks.k), (REPAIRING, 10))

    def test_events_recorded(self):
        ks = active(k=25)
        for _ in range(3):
            routing.on_check(ks, 1.0, S)
        self.assertIn(("k", 25, 50, "overlap 1.00"), ks.events)


class TestJobs(unittest.TestCase):
    def test_stack_full_starts_create(self):
        ks = KeyState()
        for n in range(1, 10):
            ks.samples_seen = n
            self.assertIsNone(routing.wants_job(ks, n, S))
        ks.samples_seen = 10
        self.assertEqual(routing.wants_job(ks, 10, S), "create")
        self.assertEqual((ks.state, ks.jobs), (BUILDING, 1))
        self.assertIsNone(routing.wants_job(ks, 11, S))  # one job at a time

    def test_build_ok_goes_active_with_k_start(self):
        ks = KeyState(state=BUILDING, jobs=1, k=10)
        routing.on_job_done(ks, True, "create", 1, S)
        self.assertEqual((ks.state, ks.k, ks.parser_version), (ACTIVE, 25, 1))

    def test_repair_ok_uses_k_after_repair(self):
        ks = KeyState(state=REPAIRING, jobs=2, k=10, parser_version=1)
        routing.on_job_done(ks, True, "repair", 2, S)
        self.assertEqual((ks.state, ks.k, ks.parser_version), (ACTIVE, S["K_AFTER_REPAIR"], 2))

    def test_failed_job_waits_for_fresh_samples(self):
        ks = KeyState(state=BUILDING, jobs=1, samples_seen=10)
        routing.on_job_done(ks, False, "create", 0, S)
        self.assertEqual((ks.state, ks.retry_at), (LEARNING, 20))
        ks.samples_seen = 15
        self.assertIsNone(routing.wants_job(ks, 15, S))
        ks.samples_seen = 20
        self.assertEqual(routing.wants_job(ks, 20, S), "create")

    def test_failed_repair_retries_as_repair(self):
        ks = KeyState(state=REPAIRING, jobs=2, samples_seen=30, parser_version=1)
        routing.on_job_done(ks, False, "repair", 0, S)
        ks.samples_seen = 40
        self.assertEqual(routing.wants_job(ks, 20, S), "repair")
        self.assertEqual(ks.state, REPAIRING)

    def test_repair_deferred_until_stack_refills(self):
        ks = active(k=50)
        self.assertEqual(routing.on_check(ks, 0.1, S), "repair")
        routing.defer_repair(ks)  # e.g. only 2 samples held after a restart
        self.assertEqual((ks.state, ks.jobs, ks.pending_repair), (REPAIRING, 1, True))
        self.assertEqual(routing.route(ks), "laya")
        self.assertIsNone(routing.wants_job(ks, 5, S))
        self.assertEqual(routing.wants_job(ks, 10, S), "repair")
        self.assertEqual((ks.jobs, ks.pending_repair), (2, False))
        self.assertIsNone(routing.wants_job(ks, 11, S))

    def test_job_budget(self):
        ks = KeyState(jobs=S["MAX_JOBS_PER_KEY"], samples_seen=50)
        self.assertIsNone(routing.wants_job(ks, 20, S))
        self.assertEqual(ks.state, LAYA_ONLY)
        ks2 = active()
        ks2.jobs = S["MAX_JOBS_PER_KEY"]
        self.assertIsNone(routing.on_check(ks2, 0.1, S))
        self.assertEqual(ks2.state, LAYA_ONLY)


if __name__ == "__main__":
    unittest.main()
