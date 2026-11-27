"""Lost exec responses must not cause duplicate recipient traffic."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from job import instance, launch


class JobRecovery(unittest.TestCase):
    def test_replacement_container_cannot_replay_the_old_job(self):
        with tempfile.TemporaryDirectory() as directory:
            token = instance(directory)
            (Path(directory) / "instance").unlink()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                launch(
                    "raise AssertionError('must not execute')",
                    "d" * 32,
                    directory,
                    expected_instance=token,
                )
            self.assertEqual(
                json.loads(output.getvalue()), {"complete": True, "exit_code": 1}
            )
            self.assertFalse((Path(directory) / ("d" * 32)).exists())

    def test_lost_response_is_recovered_without_repeating_side_effect(self):
        with tempfile.TemporaryDirectory() as directory:
            count = Path(directory) / "count"
            script = (
                "from pathlib import Path;import json;p=Path("
                + repr(str(count))
                + ");p.write_text(str(int(p.read_text())+1 if p.exists() else 1));print(json.dumps({'accepted':True}))"
            )
            first, retry = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(first):
                launch(script, "a" * 32, directory)
            # Discard the first transport response and retry the SAME job.
            with contextlib.redirect_stdout(retry):
                launch(script, "a" * 32, directory)
            self.assertEqual(count.read_text(), "1")
            self.assertEqual(json.loads(first.getvalue()), json.loads(retry.getvalue()))
            self.assertEqual(json.loads(retry.getvalue())["exit_code"], 0)
            rejected = io.StringIO()
            with contextlib.redirect_stdout(rejected):
                launch(script + "\nprint('different')", "a" * 32, directory)
            self.assertEqual(json.loads(rejected.getvalue())["exit_code"], 1)
            self.assertEqual(count.read_text(), "1")

    def test_failure_and_oversized_output_do_not_escape_the_pod_result(self):
        with tempfile.TemporaryDirectory() as directory:
            for nonce, script in (
                ("b", "raise RuntimeError('SYNTHETIC_PRIVATE_DIAGNOSTIC')"),
                ("c", "print('x'*65537)"),
            ):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    launch(script, nonce * 32, directory)
                self.assertEqual(
                    json.loads(output.getvalue()), {"complete": True, "exit_code": 1}
                )
                self.assertNotIn("SYNTHETIC_PRIVATE_DIAGNOSTIC", output.getvalue())


if __name__ == "__main__":
    unittest.main()
