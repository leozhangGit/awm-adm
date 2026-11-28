"""Invalid private files fail without silently creating another project identity."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from awm_adm_plugin.client import Problem
from awm_adm_plugin.journal import Journal


class PrivateStateTests(unittest.TestCase):
    def test_corrupt_or_linked_state_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            journal = Journal(root / "state")
            identity, key = journal.identity(project)
            journal.root.mkdir()
            saved = journal.root / (key + ".json")
            original = json.dumps(
                {
                    "profile": "awm-adm-project/1",
                    "identity": identity,
                    "work": {},
                    "binding": None,
                    "creation": None,
                }
            ).encode()
            for raw in [b"{", b"[]", json.dumps({"profile": "wrong"}).encode()]:
                saved.write_bytes(raw)
                with self.assertRaises(Problem) as error, journal.project(project):
                    pass
                self.assertEqual(error.exception.code, "invalid_state")
                self.assertEqual(saved.read_bytes(), raw)
            saved.unlink()
            other = root / "other.json"
            other.write_bytes(original)
            saved.symlink_to(other)
            with self.assertRaises(Problem) as error, journal.project(project):
                pass
            self.assertEqual(error.exception.code, "unsafe_state")
            self.assertEqual(other.read_bytes(), original)

    def test_legacy_conversion_preserves_large_history_binding_and_uncertainty(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            journal = Journal(root / "state")
            identity, key = journal.identity(project)
            journal.root.mkdir()
            state = {
                "profile": "awm-adm-project/1",
                "identity": identity,
                "binding": {"model_id": "retained", "installation_id": "same"},
                "creation": {"operation_id": "pending-creation"},
                "work": {
                    f"w{n}": {
                        "status": "outcome_unknown" if n == 0 else "completed",
                        "kind": "ask",
                        "body": {"text": "x" * 7000},
                    }
                    for n in range(1024)
                },
                "mode_operations": {"m": {"status": "dispatching", "epoch": 7}},
            }
            original = json.dumps(state).encode()
            (journal.root / (key + ".json")).write_bytes(original)
            with journal.project(project) as (value, save):
                self.assertEqual(dict(value["work"]), state["work"])
                self.assertEqual(value["binding"], state["binding"])
                self.assertEqual(value["creation"], state["creation"])
                value["work"]["added"] = {
                    "status": "completed",
                    "kind": "teach",
                    "body": {"text": "x" * 1_500_000},
                }
                save()
            self.assertEqual((journal.root / (key + ".json.legacy")).read_bytes(), original)
            with journal.project(project) as (value, _):
                self.assertEqual(len(value["work"]), 1025)
                self.assertEqual(value["work"]["w0"]["status"], "outcome_unknown")
                self.assertEqual(value["mode_operations"]["m"]["epoch"], 7)
                self.assertEqual(len(value["work"].cache), 1)
                page = value["work"].page()
                self.assertFalse(page["complete"])
                self.assertEqual(page["total"], 1025)
                seen = {k for k, _ in page["items"]}
                while page["next_cursor"]:
                    page = value["work"].page(page["next_cursor"])
                    seen.update(k for k, _ in page["items"])
                self.assertEqual(len(seen), 1025)
            self.assertGreater((journal.root / (key + ".db")).stat().st_size, 8_388_608)

    def test_corrupt_indexed_record_does_not_create_an_empty_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            journal = Journal(root / "state")
            with journal.project(project) as (state, save):
                state["work"]["one"] = {"status": "pending"}
                save()
            path = next(journal.root.glob("*.db"))
            with sqlite3.connect(path) as db:
                db.execute("UPDATE records SET body=? WHERE id='one'", (b'{"status":"completed"}',))
            with journal.project(project) as (state, _):
                with self.assertRaises(Problem) as error:
                    state["work"]["one"]
                self.assertEqual(error.exception.code, "invalid_state")
