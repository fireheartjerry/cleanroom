# Cleanroom • A language for finite exports

A help desk wants to compare wait times. Its ticket rows also contain email addresses and notes. A list of columns to remove breaks the moment another column appears. Cleanroom starts with **no output columns**. Every value that leaves has to come from a declared finite set.

Python 3.10+ · standard library · synthetic fixtures · no remote services

## Run in one minute

From this directory, run the following with Python 3.10 or newer (on Windows, use `py -3`).

```sh
python3 -m unittest -v
cd examples
python3 ../cleanroom.py explain release.clean desk.json
python3 ../cleanroom.py run release.clean desk.json queue.jsonl
```

The trusted schema declares two issue labels and a wait of 0–39 minutes inclusive. The policy:

```text
emit issue as topic
bucket minutes by 10 as wait
limit 8
```

Two topics × four wait bands = eight possible output rows **by value**, not eight records. The number of input rows is independent. The three sample tickets yield:

```jsonl
{"topic":"wifi","wait":"0..9"}
{"topic":"print","wait":"10..19"}
{"topic":"wifi","wait":"30..39"}
```

### Break the contract

Still inside `examples/`, try each command separately. Each exits 2 and writes a diagnostic to stderr with **zero bytes of stdout**.

```sh
python3 ../cleanroom.py run leak.clean desk.json queue.jsonl
python3 ../cleanroom.py run finer.clean desk.json queue.jsonl
python3 ../cleanroom.py run release.clean desk.json drift.jsonl
```

1. `leak.clean` tries to pass through free text. Only closed enums can be emitted.
2. `finer.clean` changes the interval to 5 minutes. Now 16 labels are possible, exceeding the same declared limit. Restore the width to 10 and recompile.
3. The fourth row of `drift.jsonl` contains a string instead of a number. No partial batch escapes. Correct it to an integer within the domain and run again.

## Language

```text
program    := projection+ limit
projection := "emit" NAME "as" NAME
            | "bucket" NAME "by" POSITIVE "as" NAME
limit      := "limit" POSITIVE
```

One statement per line. Whitespace separates tokens. Blank lines and comments beginning with `#` are ignored. Identifiers are lowercase ASCII letters, digits or underscore, starting with a letter (1–32 characters). Positive integers have no leading zeroes. Reusing an input or an output name is rejected. Output key order follows policy order.

A schema is a JSON object with 1–64 named fields. Each type must be exactly one of:

| Declaration | Accepted input | Allowed projection |
| --- | --- | --- |
| `"text"` | String | None |
| `{"enum":["print","wifi"]}` | One of 1–64 unique identifier labels | `emit` |
| `{"integer":[0,39]}` | Integer in the inclusive span | `bucket` |

No JSON booleans, floats or string coercion for integers. Bucket width and absolute endpoint values are at most 10⁹. Bands start at the declared minimum, use inclusive endpoints and clip the last band to the maximum. A width of one is possible; it is **not** a privacy protection.

## Compiler path

```text
 policy ───► parse ───► typed plan ───► domain budget ─────► explain
                          ▲                  │
 trusted schema ──────────┘                  ▼
 input JSONL ─────────────────► validate and buffer ───────► stdout
                                 │
                          failure: stderr only
```

The static pass multiplies the cardinalities of independent output domains, not observations in the data. The maximum allowed policy limit is 1,000,000. A bucket spanning [L,H] at width W contributes `1 + floor((H−L)/W)`. Restrictions on source reuse avoid treating two derivations of the same field as unrelated projections. The product bounds possible labels; actual records can be correlated.

The runtime checks exact input shape, duplicate JSON keys, and types **including omitted fields**. It consumes one nonempty JSON object per line. Maximum 10,000 rows and 4 MiB per file, UTF‑8. Validation failures never write projected rows or copy record values into diagnostics. CLI argument errors, downstream I/O failures and operating-system crashes are outside that guarantee. Shell redirection can truncate an existing file before launch: use a fresh destination and check the exit code before adopting it.

## Scope and verification

This is a teaching prototype, not an anonymizer. A trusted reviewer must approve the schema, policy, labels and budget. Labels, row ordering, rare combinations, repeated exports and row counts can reveal information. No differential privacy, identity detection, aggregation or inference prevention is provided. Use only the supplied synthetic data or other fictional records while evaluating it.

Tests independently enumerate 250 seeded integer partitions (including negatives and partial tails), compare all 80 combinations of the example topic and wait with mutations to dropped fields, and invoke the executable on success and failure. The implementation lives in `cleanroom.py`; tests are in `test_cleanroom.py`. Demo records were invented for this project. OpenAI coding assistance was used for implementation, tests and documentation.
