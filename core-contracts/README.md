# Real AGI Core Contracts

This directory turns the paper architecture into a small executable contract
suite. It is not the full core engine. It is the first runtime boundary around
the corpus' strongest claims:

- one core can serve many verticals;
- a vertical must be known to the portfolio registry before its traces are used;
- learning candidates must come from labeled consequences, not from raw text;
- synthetic runs can test the system, but they cannot be promoted as real
  experience;
- an approved lesson needs explicit attribution confidence.

## Files

- `portfolio.json` is the registry of vertical slugs and load-bearing
  invariants.
- `fixtures/*.trace.json` are sample consequence traces.
- `../tools/core_harness.py` validates the registry and traces and emits a
  JSON/Markdown report.

## Run

```bash
python tools/core_harness.py --root core-contracts --out ../../outputs
```

The command is dependency-free and uses only the Python standard library.

