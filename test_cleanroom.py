"""Independent oracle and regression cases. No internet, plugins, or PII."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

import cleanroom as cr

HERE = Path(__file__).resolve().parent
EX = HERE / "examples"
SCHEMA = (EX / "desk.json").read_text()
POLICY = (EX / "release.clean").read_text()
ROWS = (EX / "queue.jsonl").read_text()
ROW = json.loads(ROWS.splitlines()[0])


def program(policy=POLICY):
    return cr.compile_policy(policy, cr.schema_from(SCHEMA))


class Contracts(unittest.TestCase):
    def test_static_explain(self):
        p = program()
        self.assertEqual(p.cells, 8)
        self.assertIn("dropped: 2", p.explain())
        self.assertNotIn("email", p.explain())

    def test_all_anchor_and_tail_positions_against_enumeration(self):
        # Enumerate partitions rather than using the compiler's floor formula.
        generator = random.Random(41)
        for _ in range(250):
            lo = generator.randrange(-100, 10)
            hi = lo + generator.randrange(0, 130)
            w = generator.randrange(1, 100)
            schema = cr.schema_from(json.dumps({"x": {"integer": [lo, hi]}}))
            p = cr.compile_policy(f"bucket x by {w} as band\nlimit 200", schema)
            domain = list(range(lo, hi + 1))
            chunks = [domain[i:i+w] for i in range(0, len(domain), w)]
            actual = [p.project({"x": n}, 1)["band"] for n in domain]
            expected = [f"{c[0]}..{c[-1]}" for c in chunks for n in c]
            self.assertEqual(actual, expected)
            self.assertEqual(p.cells, len(set(expected)))

    def test_domain_exhaustion_and_text_noninterference(self):
        results = set()
        p = program()
        for issue in ["print", "wifi"]:
            for m in range(40):
                base = dict(ROW, issue=issue, minutes=m)
                other = dict(base, email="private@example.invalid", notes="secret\n♥")
                self.assertEqual(p.project(base, 1), p.project(other, 1))
                results.add(tuple(p.project(base, 1).values()))
        self.assertEqual(len(results), p.cells)

    def test_forbidden_forms(self):
        for s in ["emit email as e", "emit minutes as m", "bucket notes by 1 as n",
                  "bucket issue by 10 as x", "emit absent as x", "emit * as all",
                  "emit issue as x; print", "emit issue as 2", "emit issue as x\nemit issue as y",
                  "emit issue as x\nbucket minutes by 10 as x",
                  "bucket minutes by 0 as m", "bucket minutes by 5.0 as m",
                  "bucket minutes by -1 as m", "limit 3", "emit issue as x\nlimit 0"]:
            with self.subTest(s=s), self.assertRaises(cr.Blocked):
                program(s + "\nlimit 99")

    def test_required_limit_and_no_trailing_forms(self):
        for s in ("", "limit 2", "emit issue as topic", POLICY + "\nemit issue as x",
                  POLICY + "\nlimit 100", "emit issue as x\nlimit 9999999"):
            with self.assertRaises(cr.Blocked):
                program(s)

    def test_contracts_fail_closed(self):
        for s in ['[]', '{}', '{"x":"text","x":"text"}', '{"x":{"enum":[]}}',
                  '{"x":{"enum":["yes","yes"]}}', '{"x":{"enum":["a@b"]}}',
                  '{"x":{"integer":[true,9]}}', '{"x":{"integer":[1,0]}}',
                  '{"x":{"integer":[0,2],"other":1}}', '{"no space":"text"}']:
            with self.assertRaises(cr.Blocked):
                cr.schema_from(s)

    def test_invalid_json_and_row_shape(self):
        for raw in ["", "\n", "[]", "42", "true", "null", '{"issue":"wifi","issue":"print"}',
                    'NaN', 'Infinity', '[', '{"unknown":true}', ROWS + "\n", "[" * 2000]:
            with self.assertRaises(cr.Blocked):
                program().execute(raw)

    def test_invalid_values_including_dropped_field(self):
        for k, v in [("minutes", True), ("minutes", -1), ("minutes", 40), ("minutes", 5.0),
                     ("issue", "WiFi"), ("issue", []), ("email", None), ("notes", {})]:
            with self.assertRaises(cr.Blocked):
                program().execute(json.dumps(dict(ROW, **{k:v})))

    def test_trusted_relabel_and_crlf(self):
        result = program("# Ops\r\n" + POLICY + "# done").execute(ROWS.replace("\n", "\r\n"))
        self.assertEqual([json.loads(line) for line in result.splitlines()], [
            {"topic": "wifi", "wait": "0..9"}, {"topic": "print", "wait": "10..19"},
            {"topic": "wifi", "wait": "30..39"}])


class EntryPoint(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run([sys.executable, str(HERE / "cleanroom.py"), *args],
                              cwd=EX, capture_output=True, timeout=10)

    def test_valid_release(self):
        proc = self.invoke("run", "release.clean", "desk.json", "queue.jsonl")
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        self.assertEqual(len(proc.stdout.splitlines()), 3)
        self.assertNotIn(b"synthetic", proc.stdout)
        self.assertNotIn(b"@", proc.stdout)

    def test_reject_all_rows_even_at_the_end(self):
        proc = self.invoke("run", "release.clean", "desk.json", "drift.jsonl")
        self.assertEqual((proc.returncode, proc.stdout), (2, b""))
        self.assertIn(b"row 4", proc.stderr)
        self.assertNotIn(b"synthetic", proc.stderr)

    def test_compile_before_data_and_no_payload_echo(self):
        for filename, keyword in [("leak.clean", b"closed enums"), ("finer.clean", b"16")]:
            proc = self.invoke("run", filename, "desk.json", "notthere.jsonl")
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            self.assertIn(keyword, proc.stderr)
            self.assertNotIn(b"email", proc.stderr)

    def test_bad_encoding_and_oversize(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "invalid.jsonl"
            for b in (b"\xff", b" " * (cr.MAX_FILE + 1)):
                path.write_bytes(b)
                r = self.invoke("run", "release.clean", "desk.json", str(path))
                self.assertEqual((r.returncode, r.stdout), (2, b""))


if __name__ == "__main__":
    unittest.main()
