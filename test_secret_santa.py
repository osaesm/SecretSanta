#!/usr/bin/env python3
"""Unit and API tests for the Secret Santa solver and HTTP server."""

from __future__ import annotations

import json
import random
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib import error, request

import secret_santa
import server


def assert_is_single_cycle(testcase: unittest.TestCase, mapping: dict[str, str], matrix: list[list[bool]], names: list[str]) -> None:
    n = len(names)
    testcase.assertEqual(len(mapping), n)
    idx = {name: i for i, name in enumerate(names)}
    seen = set()
    curr = names[0]
    for _ in range(n):
        testcase.assertNotIn(curr, seen, f"Cycle revisited {curr} early (not monocyclic): {mapping}")
        seen.add(curr)
        nxt = mapping[curr]
        testcase.assertNotEqual(curr, nxt, f"Self-gift assigned to {curr}")
        testcase.assertTrue(matrix[idx[curr]][idx[nxt]], f"Disallowed edge {curr} -> {nxt} used")
        curr = nxt
    testcase.assertEqual(curr, names[0], f"Cycle did not close back to {names[0]}: {mapping}")
    testcase.assertEqual(len(seen), n)


class TestSecretSantaSolver(unittest.TestCase):
    def test_complete_graph_produces_monocyclic_assignment(self) -> None:
        names = ["Alex", "Devon", "Elena", "Maya", "Sam"]
        n = len(names)
        matrix = [[i != j for j in range(n)] for i in range(n)]
        result = secret_santa.assign_secret_santas(matrix, names=names, rng=random.Random(42))
        assert_is_single_cycle(self, result["mapping"], matrix, names)
        self.assertEqual(len(result["cycle"]), n + 1)
        self.assertEqual(result["cycle"][0], result["cycle"][-1])

    def test_matrix_with_numeric_zero_one_and_no_names(self) -> None:
        # Forced unique 4-cycle: 1 -> 2 -> 3 -> 4 -> 1
        matrix = [
            [0, 1, 0, 0],
            [0, 0, 1, 0],
            [0, 0, 0, 1],
            [1, 0, 0, 0],
        ]
        result = secret_santa.assign_secret_santas(matrix, rng=random.Random(7))
        self.assertEqual(result["mapping"], {"1": "2", "2": "3", "3": "4", "4": "1"})

    def test_rejects_disjoint_cycles_not_monocyclic(self) -> None:
        # Two disjoint 2-cycles: (0 <-> 1) and (2 <-> 3).
        # A normal derangement exists, but NO single cycle exists!
        matrix = [
            [0, 1, 0, 0],
            [1, 0, 0, 0],
            [0, 0, 0, 1],
            [0, 0, 1, 0],
        ]
        with self.assertRaises(secret_santa.NoValidAssignmentError) as ctx:
            secret_santa.assign_secret_santas(matrix, names=["A", "B", "C", "D"])
        self.assertEqual(ctx.exception.code, "not_strongly_connected")

    def test_impossible_when_graph_strongly_connected_but_no_hamiltonian_cycle(self) -> None:
        # Bowtie graph: A <-> B <-> C, plus A <-> D? Actually use classic articulation vertex B:
        # A -> B, B -> A, C -> B, B -> C (strongly connected, every vertex has in>=1 & out>=1,
        # but NO Hamiltonian cycle exists because B must be visited twice!)
        matrix = [
            [0, 1, 0],  # A -> B
            [1, 0, 1],  # B -> A, C
            [0, 1, 0],  # C -> B
        ]
        with self.assertRaises(secret_santa.NoValidAssignmentError) as ctx:
            secret_santa.assign_secret_santas(matrix, names=["A", "B", "C"])
        self.assertEqual(ctx.exception.code, "no_hamiltonian_cycle")

    def test_previous_years_avoids_repeats(self) -> None:
        names = ["A", "B", "C"]
        matrix = [[i != j for j in range(3)] for i in range(3)]
        # Previous year: A -> B -> C -> A. Only other 3-cycle is A -> C -> B -> A.
        prev = [{"A": "B", "B": "C", "C": "A"}]
        result = secret_santa.assign_secret_santas(
            matrix,
            names=names,
            previous_years=prev,
            rng=random.Random(1),
        )
        self.assertEqual(result["mapping"], {"A": "C", "C": "B", "B": "A"})

    def test_previous_years_conflict_flagged(self) -> None:
        names = ["A", "B", "C"]
        matrix = [[i != j for j in range(3)] for i in range(3)]
        prev = [
            {"A": "B", "B": "C", "C": "A"},
            {"A": "C", "C": "B", "B": "A"},
        ]
        with self.assertRaises(secret_santa.NoValidAssignmentError) as ctx:
            secret_santa.assign_secret_santas(matrix, names=names, previous_years=prev)
        self.assertEqual(ctx.exception.code, "previous_years_conflict")

    def test_previous_years_1_based_pairs(self) -> None:
        matrix = [[i != j for j in range(3)] for i in range(3)]
        prev = [[[1, 2], [2, 3], [3, 1]]]
        result = secret_santa.assign_secret_santas(matrix, previous_years=prev)
        self.assertEqual(result["mapping"], {"1": "3", "3": "2", "2": "1"})

    def test_previous_years_with_former_participant_ignored(self) -> None:
        names = ["Alice", "Bob", "Carol"]
        matrix = [[i != j for j in range(3)] for i in range(3)]
        prev = [{"Alice": "FormerMember", "FormerMember": "Bob", "Bob": "Carol", "Carol": "Alice"}]
        result = secret_santa.assign_secret_santas(matrix, names=names, previous_years=prev)
        assert_is_single_cycle(self, result["mapping"], matrix, names)
        self.assertNotEqual(result["mapping"]["Bob"], "Carol")
        self.assertNotEqual(result["mapping"]["Carol"], "Alice")

    def test_larger_graph_performance_and_correctness(self) -> None:
        n = 25
        names = [f"P{i:02d}" for i in range(1, n + 1)]
        rng = random.Random(123)
        # Ensure one planted cycle plus sparse extra edges.
        matrix = [[False] * n for _ in range(n)]
        order = list(range(n))
        rng.shuffle(order)
        for k in range(n):
            matrix[order[k]][order[(k + 1) % n]] = True
        for i in range(n):
            for j in range(n):
                if i != j and rng.random() < 0.2:
                    matrix[i][j] = True
        result = secret_santa.assign_secret_santas(matrix, names=names, rng=rng)
        assert_is_single_cycle(self, result["mapping"], matrix, names)

    def test_edge_cases_and_validation(self) -> None:
        with self.assertRaises(secret_santa.NoValidAssignmentError):
            secret_santa.assign_secret_santas([])
        with self.assertRaises(secret_santa.NoValidAssignmentError):
            secret_santa.assign_secret_santas([[0]])
        with self.assertRaises(ValueError):
            secret_santa.validate_matrix([[1, 0], [0, 0]])  # Diagonal True
        with self.assertRaises(ValueError):
            secret_santa.validate_matrix([[0, 1], [1]])  # Non-square
        with self.assertRaises(ValueError):
            secret_santa.validate_matrix([[0, 2], [1, 0]])  # Invalid int
        with self.assertRaises(ValueError):
            secret_santa.normalize_names(2, ["Alex", "alex"])  # Duplicate name
        with self.assertRaises(ValueError):
            secret_santa.normalize_names(2, ["Alex Smith", "alex  smith"])  # Whitespace/case duplicate

    def test_two_participants_allowed(self) -> None:
        result = secret_santa.assign_secret_santas([[0, 1], [1, 0]], names=["A", "B"])
        self.assertEqual(result["mapping"], {"A": "B", "B": "A"})

    def test_email_payload_and_dry_run_logging(self) -> None:
        result = secret_santa.assign_secret_santas(
            [[0, 1], [1, 0]],
            names=["Alice", "Bob"],
            emails={"Alice": "alice@example.com", "Bob": "bob@example.com"},
        )
        messages = secret_santa.build_email_messages(result["assignments"], year=2026)
        self.assertEqual(len(messages), 2)
        with self.assertLogs("secret_santa", level="INFO") as log_ctx:
            delivery = secret_santa.deliver_emails(messages, dry_run=True)
        self.assertEqual(delivery["mode"], "logged")
        self.assertEqual(delivery["logged_count"], 2)
        self.assertEqual(delivery["sent_count"], 0)
        joined = "\n".join(log_ctx.output)
        self.assertIn("alice@example.com", joined)
        self.assertIn("Bob", joined)
        self.assertIn("bob@example.com", joined)
        self.assertIn("Alice", joined)


class TestSecretSantaServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.history_path = Path(self.tmpdir.name) / "history.json"
        handler_cls = server.make_handler(history_path=self.history_path)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.httpd.server_port
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ct = resp.headers.get("Content-Type", "")
                return resp.status, json.loads(raw) if "application/json" in ct else raw
        except error.HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw)

    def test_serves_frontend_and_assign_flow(self) -> None:
        status, html = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Secret Santa", html)

        payload = {
            "participants": [
                {"name": "Alice", "email": "alice@example.com"},
                {"name": "Bob", "email": "bob@example.com"},
                {"name": "Carol", "email": "carol@example.com"},
            ],
            "matrix": [
                [False, True, True],
                [True, False, True],
                [True, True, False],
            ],
            "dry_run": True,
            "save_to_history": True,
            "year": 2026,
        }
        status, data = self._req("POST", "/api/assign", payload)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertNotIn("cycle", data)
        self.assertEqual(data["delivery"]["mode"], "logged")
        self.assertEqual(data["delivery"]["logged_count"], 3)
        self.assertEqual(len(data["history"]), 1)

        # Second draw automatically avoids repeating the first year!
        first_mapping = {a["giver"]: a["recipient"] for a in data["assignments"]}
        payload["save_to_history"] = True
        status2, data2 = self._req("POST", "/api/assign", payload)
        self.assertEqual(status2, 200)
        second_mapping = {a["giver"]: a["recipient"] for a in data2["assignments"]}
        for g, r in first_mapping.items():
            self.assertNotEqual(second_mapping[g], r)

        # Third draw with 3 participants has no remaining non-repeating cycles -> flagged 422!
        payload["save_to_history"] = False
        status3, data3 = self._req("POST", "/api/assign", payload)
        self.assertEqual(status3, 422)
        self.assertTrue(data3["flagged"])
        self.assertEqual(data3["code"], "previous_years_conflict")

        # Clear history works
        status4, data4 = self._req("DELETE", "/api/history")
        self.assertEqual(status4, 200)
        self.assertEqual(data4["history"], [])

    def test_validates_missing_or_bad_emails(self) -> None:
        status, data = self._req(
            "POST",
            "/api/assign",
            {
                "participants": [
                    {"name": "Alice", "email": "not-an-email"},
                    {"name": "Bob", "email": "bob@example.com"},
                ],
                "matrix": [[False, True], [True, False]],
            },
        )
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

    def test_rejects_duplicate_names_api(self) -> None:
        status, data = self._req(
            "POST",
            "/api/assign",
            {
                "participants": [
                    {"name": "Alice Smith", "email": "alice1@example.com"},
                    {"name": "alice  smith", "email": "alice2@example.com"},
                ],
                "matrix": [[False, True], [True, False]],
            },
        )
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("Duplicate", data["error"])


if __name__ == "__main__":
    unittest.main()
