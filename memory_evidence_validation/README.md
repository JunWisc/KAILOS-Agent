# Memory evidence validation

This evaluation extends the deterministic memory tests in Section VIII-E of the manuscript. It reuses the original 10-query and 40-query synthetic fixtures and adds nine scan-boundary cases. Both archived application versions are used without modification; the completion-filter patch is not applied. The evaluation is post-hoc and is not an independent or blinded test.

## Evidence audit

The original query-level pass criteria are retained. Each returned item is checked against the labeled note IDs, tag namespace, explicit date and place constraints, lexical topic coverage, source field and text, and returned metadata. Topic-free typed queries are also checked for field eligibility. Expected no-match queries must return no evidence. The expected date, place, and topic terms are extracted from the fixed English fixtures independently of the application parser. The lexical check uses the coverage threshold described in the manuscript, applied to explicit fixture terms before application stop-word normalization. It does not establish semantic relevance. Scope-only historical queries may return supporting fields other than summaries.

During development of the audit, two evaluator rules were corrected: the phrase `calibration were in` was parsed as the topic `calibration`, and scope-only historical queries were allowed to return other supporting fields. The application archives, original fixtures, and query-level pass criteria were unchanged. Empty responses are not counted as passing evidence items; missing expected matches are reported separately.

## Scan-boundary cases

The recent-note scan is tested at ranks 149, 150, and 151; the explicitly scoped scan at ranks 1999, 2000, and 2001; and scoped retention at ranks 149, 150, and 151 among scope-matching notes following 20 newer out-of-scope notes. Ranks are newest-first, with one older distractor per case. The scoped scan limit is set to 2000. The note loader is wrapped to record the scan limit and scanned note IDs without changing its output.

Both versions are evaluated against the documented guarded policy. A pass requires the expected status, target evidence (or empty evidence), scan limit, scan count, and filtered note count. A miss outside the prescribed bound is an expected outcome. Baseline failures indicate nonconformance to the guarded policy, not necessarily defects relative to the baseline's original design.

## Recorded results

The `results` directory contains the Windows run using Python 3.10.11. The original results are retained, including the execution metadata and logs. The same script was also checked in a Linux environment during development; the query, item, and boundary records and aggregate results agree across the two runs. The Windows run is the reported result.

| Measure | Archived baseline | Archived guarded |
| --- | ---: | ---: |
| 10-query passes | 6/10 | 9/10 |
| 40-query passes | 20/40 | 32/40 |
| Returned evidence items | 72 | 96 |
| Items failing the audit | 10 | 0 |
| Items outside labeled note IDs | 5 | 0 |
| Expected no-match preserved | 6/11 | 11/11 |
| Expected matches with empty evidence | 13 | 9 |
| Boundary policy passes | 3/9 | 9/9 |
| Boundary status/evidence passes | 5/9 | 9/9 |

Five additional baseline audit failures concern lexical coverage in items from labeled relevant notes. They should not be interpreted as semantic relevance failures. The nine guarded misses are the existing paraphrase failures. This audit measures conformance to the specified scope and evidence rules, not semantic precision, item-level recall, or deployment reliability.

## Reproduction

From the extracted Supplement root, use Python 3.10 or later in the evaluation environment:

```powershell
python .\memory_evidence_validation\run_evaluation.py --output-dir .\memory_evidence_validation\results_reproduced
```

The output directory must not already exist. The runner verifies the two archived source hashes, stages the original evaluators in temporary directories, and uses the existing offline hooks with model parsing and synthesis disabled. It does not require a running server, MongoDB instance, wearable device, or external provider. `--supplement` can be used to specify the extracted Supplement root explicitly.

The results include the following files:

- `comparison.json`: aggregate statistics for both versions.
- `baseline_detail.json` and `guarded_detail.json`: structured query, item, and boundary records.
- `*_queries.csv`, `*_items.csv`, and `*_boundaries.csv`: corresponding tabular records.
- `*_summary.json`: per-version aggregate statistics.
- `boundary_cases.json`: fixed case specifications.
- `run_metadata.json` and `*_execution.log`: interpreter information, input hashes, and execution output.

The local checksum manifest covers the script, README, and recorded results.
