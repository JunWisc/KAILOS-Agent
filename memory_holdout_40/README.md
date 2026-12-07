# Additional 40-query deterministic Memory Retrieval holdout

This directory contains the reproducible evaluation kit and recorded Windows
results for the fixed synthetic 40-query memory retrieval holdout described
in the manuscript. It is separate from the original 10-query memory benchmark
and uses archived baseline and guarded retrieval functions.

## Design and results

- 40 fixed synthetic labeled queries, grouped into 8 topic, 8 typed
  action/decision/feedback, 8 historical, 8 no-match, and 8 semantic paraphrase
  probes. This is distinct from the existing 10-query benchmark.
- 195 synthetic notes in the in-memory database: 30 substantive notes
  (22 recent, 8 older) plus 165 deterministic filler notes. The historical
  notes are outside the default recent-150 prefix.
- Archived unmodified production Baseline and Guarded retrieval functions,
  with the same questions, fixtures, pass criteria, and note ordering.
  LLM query parsing, LLM answer synthesis, and graph-sync side effects are
  disabled; this is not end-to-end or real-user retrieval testing.
- Baseline: 20/40 passes; Guarded: 32/40 passes (+12, 0 regressions).
  Topic: 8/8 vs 8/8; typed: 8/8 vs 8/8; historical: 0/8 vs 8/8;
  no-match: 4/8 vs 8/8; paraphrase: 0/8 vs 0/8.
- The counts are fixture-specific contract-conformance passes, not a
  general retrieval-accuracy estimate or generated-answer faithfulness.
  In particular, lexical paraphrase remains unresolved.

## Calendar correction and output provenance

The initial exploratory evaluator set `local_weekday_en` to `Friday` for every
synthetic note. The corrected evaluator in this directory derives the weekday
from `local_date`. Original 30 note definitions and 40 labeled questions were
not changed. The corrected baseline and guarded execution was rerun in the
Windows Python 3.10.11 environment shown in `results/run_metadata.json`.
The resulting case-level CSV/JSON, comparison, metadata, and execution logs
are included under `results/`. The individual pass/fail outcomes are unchanged
from the first run. All 144 returned evidence entries bearing a date and
weekday were checked and match the calendar.

## Reproduce without overwriting the archived results

Extract the Supplement ZIP, open PowerShell in this directory (the directory
containing `run_memory_holdout.py`), and use a compatible Python environment:

```powershell
python .\run_memory_holdout.py --output-dir .\results_reproduced
```

The runner extracts copies of the two archived application snapshots into
temporary directories, stages only the offline evaluator, and invokes the
original retrieval functions. It does not need a live KAILOS TAG, running
backend, cloud provider, or database. Results are written into a separate
output directory so that the recorded `results/` files are not overwritten.

## Files

- `run_memory_holdout.py`: independent baseline/guarded orchestration runner.
- `research/evaluation/memory_holdout_evaluation.py`: deterministic evaluator
  (with corrected weekday generation).
- `research/evaluation/memory_holdout_notes.json`: 30 substantive note fixtures.
- `research/evaluation/memory_holdout_cases.json`: 40 fixed queries and labels.
- `research/evaluation/in_memory_mongo.py`: offline in-memory database fixture.
- `snapshots/*.zip`: identical copies of the existing Supplement's baseline
  and guarded source archives, retained here for one-command reproducibility.
- `results/*.csv`, `results/*.json`, `results/*.log`: corrected observed output.
- `SHA256SUMS.txt`: digests of this additional directory's files only.
