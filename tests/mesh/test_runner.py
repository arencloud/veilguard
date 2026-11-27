"""Cleanup must never delete an unowned resource or ignore a failed read."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "mesh_runner", Path(__file__).resolve().parents[2] / "scripts/test-mesh.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class FakeLab:
    OWNER = "veilguard.dev/lab"
    STATE = {"id": "synthetic", "namespaces": {"sidecar": "synthetic-lab"}}

    def __init__(self, foreign=False, unreadable=False):
        self.foreign = foreign
        self.unreadable = unreadable
        self.deleted = []

    def owned(self, kind):
        if self.foreign:
            raise AssertionError("Ownership mismatch")

    def kube(self, operation, kind, name, *args, **kwargs):
        if operation == "delete":
            self.deleted.append(kind)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if self.unreadable:
            return SimpleNamespace(returncode=1, stdout="", stderr="Forbidden")
        if kind in self.deleted:
            return SimpleNamespace(returncode=1, stdout="", stderr="NotFound")
        owner = "foreign" if self.foreign else self.STATE["id"]
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"metadata": {"labels": {self.OWNER: owner}}}),
            stderr="",
        )


class OwnershipBoundary(unittest.TestCase):
    def test_foreign_admission_resource_is_never_deleted(self):
        lab = FakeLab(foreign=True)
        with self.assertRaises(AssertionError):
            runner.cleanup(lab)
        self.assertEqual(lab.deleted, [])

    def test_failed_read_is_not_treated_as_absence(self):
        lab = FakeLab(unreadable=True)
        with self.assertRaises(RuntimeError):
            runner.cleanup(lab)
        self.assertEqual(lab.deleted, [])

    def test_binding_removed_before_parameters_and_shared_baseline_checked(self):
        lab = FakeLab()
        with (
            patch.object(runner, "unchanged") as unchanged,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            runner.cleanup(lab)
        self.assertEqual(
            lab.deleted,
            [
                "validatingadmissionpolicybinding",
                "validatingadmissionpolicy",
                "namespace",
            ],
        )
        unchanged.assert_called_once_with(lab)


if __name__ == "__main__":
    unittest.main()
