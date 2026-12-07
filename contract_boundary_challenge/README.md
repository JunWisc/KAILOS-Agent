# Contract boundary challenge and regression evaluation

The 14-case challenge examines boundary conditions of the archived guarded implementation. Cases and expected outcomes are fixed in `challenge_cases.json`; the runners verify its SHA-256 checksum. The cases were designed as part of system development, not by an independent evaluator. Tests use synthetic inputs and the existing in-memory fixtures rather than a deployed HTTP/MongoDB stack, wearable device, or model calls.

## Cases and method

C01-C04 examine legacy and partial-metadata admission and record-level completion provenance. Admission invokes the task start function and checks session creation. C04 invokes the start function before evaluating synthetic logs; other completion probes use seeded sessions. C05-C07 exercise the inclusive 10-second record-age limit. C08-C09 probe negative age and NaN against an additional finite, nonnegative age requirement. C10 invokes the task monitor across an outside-target, unavailable-evidence, and inside-target sequence. C11-C13 test the explicit 360-second session-duration and three-accepted-sample criteria, not continuous tracking. C14 checks every returned evidence item for one date/place/topic query with synthetic distractors. The memory harness disables model parsing, synthesis, and graph side effects.

The default minimum session duration is 10 seconds, the minimum accepted sample count is three, and the maximum record age is 10 seconds. The explicit 360-second requirement applies to C11-C13.

## Recorded results

The Windows runs on 1 December 2026 used Python 3.10.11. The original archived guarded implementation met 12 of 14 expected outcomes, with no execution errors. C08 and C09 accepted malformed age values as completion evidence. The freshness patch adds finite and nonnegative age validation to the completion record filter while retaining the inclusive upper bound. With that patch, all 14 cases met the same expected outcomes, including the original 12 cases.

The regression replay compares selected recorded outcomes with original and patched executions: primary integration (10), holdout integration (8), full-guarded ablation targeted probes (24), memory retrieval (10), active-chat outage (5), and movement provenance (3). All 60 case-level comparisons were unchanged. This is outcome preservation, not a claim that all original cases passed; the existing memory retrieval result remains 9/10. The regression does not repeat the field runs, the entire ablation study, or the deployed cross-service evaluation. Counts from different suites are not necessarily disjoint.

`results_original/` and `results_hardened/` contain the submitted Windows case specification, CSV, summary, metadata, and standard output. The hardened directory also contains the exact source patch. Standard error files were not supplied for these two runs and are not reconstructed. `results_regression/` contains the submitted original and hardened replay outputs, comparison summary, and metadata. Original source archives and prior experiment outputs remain unchanged.

The recorded `supplement_sha256` identifies the input archive used on 1 December 2026, before this directory was added. It is not the hash of the expanded archive. The source, fixture, case, script, and patch hashes identify the actual inputs used in those runs and are retained in the metadata. The patch is applied only in a temporary workspace; the archived guarded source is not replaced.

## Reproduction

From the directory containing the expanded `KAILOS_Agent_Supplement.zip` and its extracted `KAILOS_Agent_Supplement/` folder, run the following commands in PowerShell. Use Python 3.10 or later and the application environment. If necessary, install `python-dotenv` using `python -m pip install python-dotenv`. The original harness provides a minimal ObjectId substitute when bson is unavailable.

```powershell
python .\KAILOS_Agent_Supplement\contract_boundary_challenge\run_challenge.py --supplement .\KAILOS_Agent_Supplement.zip --output-dir .\challenge_replay_original
python .\KAILOS_Agent_Supplement\contract_boundary_challenge\run_challenge_hardened.py --supplement .\KAILOS_Agent_Supplement.zip --output-dir .\challenge_replay_hardened
python .\KAILOS_Agent_Supplement\contract_boundary_challenge\run_regression.py --supplement .\KAILOS_Agent_Supplement.zip --output-dir .\regression_replay
```

The original challenge is expected to exit with code 1 because two expected outcomes are not met. The patched challenge and regression replay are expected to exit with code 0. Use new output directories for repeat runs. New run metadata will contain the hash of the archive supplied to that execution. The source and evaluation files used by the runners remain the same as in the recorded runs.
