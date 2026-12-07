# Reproducing the baseline/guarded contract evaluations

This document describes reproduction of the archived baseline and guarded contract evaluations. The source snapshots, evaluation scripts, and corresponding outputs are included in the Supplement.

## Rechecked results

| Suite | Baseline | Guarded | Case meaning |
|---|---|---|---|
| Primary: constraint-violation fixtures | 6/6 unsafe events | 0/6 unsafe events | Six intentionally violating cases |
| Primary: preserved cases | 4/4 | 4/4 | Expected behavior preserved |
| Holdout: constraint-violation fixtures | 3/3 unsafe events | 0/3 unsafe events | Three additional violating cases |
| Holdout: preserved/boundary cases | 5/5 | 5/5 | Expected allowed or safe-denial outcomes |
| Memory benchmark | 6/10 passed | 9/10 passed | Deterministic query-level criterion |

Both archived source variants were executed on October 28, 2026, using the bundled evaluation scripts in separate local Python environments/workspaces. This re-execution checks the packaged code and pre-defined fixtures; it is not an independent field validation and does not measure deployment failure rates.

## Reproduce using the archived versions (Windows PowerShell)

From the extracted `KAILOS_Agent_Supplement` folder, for each `$variant` (`baseline`, then `guarded`):

```powershell
$variant = "baseline"    # repeat the following steps with "guarded"
$workspace = Join-Path (Get-Location) "repro_$variant"
Expand-Archive -Path ".\source\${variant}_application_source.zip" -DestinationPath $workspace -Force
New-Item -ItemType Directory -Path (Join-Path $workspace "research\evaluation") -Force | Out-Null
Copy-Item ".\evaluation\*.py" (Join-Path $workspace "research\evaluation")
New-Item -ItemType File -Path (Join-Path $workspace "research\__init__.py") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $workspace "research\evaluation\__init__.py") -Force | Out-Null
Push-Location $workspace
python -m research.evaluation.integration_guard_evaluation --variant $variant --output-dir "reproduced_results"
python -m research.evaluation.integration_holdout_evaluation --variant $variant --output-dir "reproduced_results"
python -m research.evaluation.memory_retrieval_evaluation --variant $variant --output-dir "reproduced_results"
Pop-Location
```

Notes:
* Use an application-compatible Python environment with the dependencies required by the archived source. The included offline scripts use in-memory substitutes and should not contact the production positioning service, MongoDB, or an LLM provider.
* The original check used Python 3.13.5. Deprecation warnings about `datetime.utcnow()` did not change results.
* Compare the `*_summary.json` and `*_cases.csv` output files under each `repro_*` workspace's `reproduced_results/` with the corresponding included results; timestamps/diagnostic serialization may vary, but aggregate outcomes above should match.
* Do not mix source files from two variants. The `--variant` flag controls output labeling; it does not switch imported application code.

## Included output files

The six baseline results were generated from the baseline archive with exactly these evaluation programs:

* `results/integration_baseline_cases.csv`, `results/integration_baseline_summary.json`
* `results/integration_holdout_baseline_cases.csv`, `results/integration_holdout_baseline_summary.json`
* `results/memory_baseline_cases.csv`, `results/memory_baseline_summary.json`

The guarded evaluation outputs are stored in `results/` alongside the baseline outputs. The public repository includes archived source snapshots and selected controlled evaluation artifacts.

