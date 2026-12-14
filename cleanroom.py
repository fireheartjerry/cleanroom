"""Cleanroom: compile and run a finite release policy for tiny JSONL datasets."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

NAME = re.compile(r"[a-z][a-z0-9_]{0,31}", re.ASCII)
WHOLE = re.compile(r"[1-9][0-9]{0,9}", re.ASCII)
MAX_FIELDS, MAX_ROWS = 64, 10000
MAX_ABS = 1_000_000_000
MAX_CELLS = 1_000_000
MAX_FILE = 4 * 1024 * 1024


class Blocked(ValueError):
    """Diagnostics contain only fixed text and positions, never input payloads."""


def require(ok, issue):
    if not ok:
        raise Blocked(issue)


def unique(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, "duplicate JSON key")
        result[k] = v
    return result


def constant(_):
    raise Blocked("non-finite number")


def parse_json(text, where):
    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=constant)
    except (ValueError, RecursionError):
        raise Blocked(f"{where}: malformed JSON, duplicate key or non-finite value") from None


def bounded_int(v):
    return type(v) is int and abs(v) <= MAX_ABS


@dataclass(frozen=True)
class Column:
    kind: str
    values: tuple = ()
    lo: int = 0
    hi: int = 0

    def accepts(self, value):
        if self.kind == "text":
            return isinstance(value, str)
        if self.kind == "enum":
            return isinstance(value, str) and value in self.values
        return bounded_int(value) and self.lo <= value <= self.hi


def schema_from(text):
    obj = parse_json(text, "schema")
    require(isinstance(obj, dict) and 1 <= len(obj) <= MAX_FIELDS, "invalid schema size")
    schema = {}
    for i, (name, spec) in enumerate(obj.items(), 1):
        issue = f"schema field {i}: invalid declaration"
        require(NAME.fullmatch(name), issue)
        if spec == "text":
            schema[name] = Column("text")
        elif isinstance(spec, dict) and set(spec) == {"enum"}:
            values = spec["enum"]
            require(isinstance(values, list) and 1 <= len(values) <= 64, issue)
            require(all(isinstance(x, str) and NAME.fullmatch(x) for x in values), issue)
            require(len(set(values)) == len(values), issue)
            schema[name] = Column("enum", tuple(values))
        elif isinstance(spec, dict) and set(spec) == {"integer"}:
            span = spec["integer"]
            require(isinstance(span, list) and len(span) == 2 and all(map(bounded_int, span)), issue)
            require(span[0] <= span[1], issue)
            schema[name] = Column("integer", (), *span)
        else:
            raise Blocked(issue)
    return schema


@dataclass(frozen=True)
class Rule:
    line: int
    op: str
    source: str
    target: str
    width: int = 0


def parse_policy(text):
    rules = []
    limit = None
    for line, raw in enumerate(text.split("\n"), 1):
        parts = raw.partition("#")[0].split()
        prefix = f"line {line}: "
        if not parts:
            continue
        require(raw.isascii(), prefix + "use ASCII declarations")
        if limit is not None:
            raise Blocked(prefix + "limit must be last")
        match parts:
            case ["emit", src, "as", dst]:
                rule = Rule(line, "emit", src, dst)
            case ["bucket", src, "by", w, "as", dst] if WHOLE.fullmatch(w):
                require(int(w) <= MAX_ABS, prefix + "bucket too wide")
                rule = Rule(line, "bucket", src, dst, int(w))
            case ["limit", n] if WHOLE.fullmatch(n):
                limit = int(n)
                require(limit <= MAX_CELLS, prefix + "limit too large")
                continue
            case _:
                raise Blocked(prefix + "expected emit, bucket or limit; use positive integers")
        require(NAME.fullmatch(src) and NAME.fullmatch(dst), prefix + "bad identifier")
        rules.append(rule)
        require(len(rules) <= MAX_FIELDS, "too many output fields")
    require(rules and limit is not None, "need a projection followed by limit")
    return rules, limit


@dataclass(frozen=True)
class Plan:
    rules: tuple
    schema: dict
    cells: int
    limit: int

    def explain(self):
        report = ["PLAN  source -> output / possible labels"]
        for r in self.rules:
            c = self.schema[r.source]
            detail = (" | ".join(c.values) if r.op == "emit"
                      else f"width {r.width}, anchored at {c.lo}")
            report.append(f"  {r.source} -> {r.target}: {detail}")
        report.append(f"  dropped: {len(self.schema) - len(self.rules)} column(s)")
        report.append(f"  possible row labels: {self.cells} / limit {self.limit}")
        return "\n".join(report)

    def project(self, row, number):
        prefix = f"row {number}: "
        require(isinstance(row, dict) and row.keys() == self.schema.keys(),
                prefix + "schema mismatch; check missing or extra fields")
        for i, (key, col) in enumerate(self.schema.items(), 1):
            require(col.accepts(row[key]), prefix + f"field {i} outside declared type or domain")
        result = {}
        for rule in self.rules:
            col, value = self.schema[rule.source], row[rule.source]
            if rule.op == "emit":
                result[rule.target] = value
            else:
                lower = col.lo + ((value - col.lo) // rule.width) * rule.width
                result[rule.target] = f"{lower}..{min(lower + rule.width - 1, col.hi)}"
        return result

    def execute(self, text):
        output = []
        # Buffer every projected row before returning a single byte to the caller.
        for number, raw in enumerate(text.removesuffix("\n").split("\n"), 1):
            require(number <= MAX_ROWS, "row count exceeds limit")
            row = parse_json(raw, f"row {number}")
            output.append(json.dumps(self.project(row, number), separators=(",", ":")))
        return "\n".join(output) + "\n"


def compile_policy(text, schema):
    rules, limit = parse_policy(text)
    inputs, outputs = set(), set()
    cells = 1
    for r in rules:
        prefix = f"line {r.line}: "
        require(r.source in schema, prefix + "unknown input")
        require(r.source not in inputs and r.target not in outputs, prefix + "duplicate input or output")
        inputs.add(r.source)
        outputs.add(r.target)
        c = schema[r.source]
        if r.op == "emit":
            require(c.kind == "enum", prefix + "emit accepts closed enums only")
            cells *= len(c.values)
        else:
            require(c.kind == "integer", prefix + "bucket needs a bounded integer")
            cells *= 1 + (c.hi - c.lo) // r.width
    require(cells <= limit, f"possible row labels {cells} exceed limit {limit}")
    return Plan(tuple(rules), dict(schema), cells, limit)


def read_file(path):
    with Path(path).open("rb") as f:
        data = f.read(MAX_FILE + 1)
    require(len(data) <= MAX_FILE, "input exceeds 4 MiB")
    return data.decode("utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("explain", "run"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("policy")
        cmd.add_argument("schema")
        if mode == "run":
            cmd.add_argument("rows")
    a = parser.parse_args(argv)
    try:
        plan = compile_policy(read_file(a.policy), schema_from(read_file(a.schema)))
        result = (plan.explain() + "\n" if a.mode == "explain"
                  else plan.execute(read_file(a.rows)))
    except Blocked as e:
        print(f"BLOCKED  {e}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError):
        print("BLOCKED  cannot read UTF-8 input", file=sys.stderr)
        return 2
    sys.stdout.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
