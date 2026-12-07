# Deployment-path evidence validation

This directory contains the additional service-path evaluation described in Sections VII-B, VIII-A, VIII-C and IX-B of the manuscript. The experiments were conducted on the deployment-validation branch on December 4, 2026, separately from the archived baseline, guarded and freshness-hardened evaluations.

## Protocol

The runner extracts the original API's PDR/context functions and calls the existing task admission, location logging and task completion functions through isolated local FastAPI services backed by MongoDB. Synthetic PDR responses carry controlled observation timestamps. The logger is invoked by the test rather than by the production scheduler. No wearable hardware, full production API process or model provider is used.

The five default-setting cases use a 60-s minimum logging interval, a 120-s logger age limit and a 10-s completion-evidence age limit. The collection task requires three accepted samples and at least 10 s of elapsed session time. Three logging waves are separated by 61 s. The two stress cases set the logging interval to zero; they are not tests of the default operating configuration. Timestamp age is controlled at response time; network transport delay is not measured or injected.

## Recorded results

| Case | Stored records | Accepted before | Accepted after | Decision before | Decision after |
|---|---:|---:|---:|---|---|
| D01 Fresh distinct | 3 | 3 | 3 | Complete | Complete |
| D02 Age 30 s | 3 | 0 | 0 | Follow-up | Follow-up |
| D03 Age 90 s | 3 | 0 | 0 | Follow-up | Follow-up |
| D04 Age 130 s | 0 | 0 | 0 | Follow-up | Follow-up |
| D05 Repeated, default interval | 2 | 1 | 1 | Follow-up | Follow-up |
| S01 Distinct, zero interval | 3 | 3 | 3 | Complete | Complete |
| S02 Repeated, zero interval | 3 | 3 | 1 | Complete | Follow-up |

Complete denotes `completed_with_evidence`; follow-up denotes `needs_follow_up`. Stored-record counts are unchanged between runs. In S02, all three stored records shared one observation timestamp. The revised task service accepted one and excluded two as `duplicate_state_timestamp`. S01 preserved completion with three distinct timestamps. The other five cases retained their previous outcomes. All seven cases matched their respective post-revision expectations; the original S02 result matched the original record-count policy but showed a shortfall under a distinct-timestamp policy. The latter is the motivation for the revision, rather than a retrospective violation of the archived contract.

The task-service revision also rejects negative and nonfinite stored ages. Among records passing the existing checks, finite positive observation timestamps are normalized according to the seconds/milliseconds convention and counted once per session. Invalid non-null timestamps are excluded. Records with absent or null timestamps retain legacy eligibility and are counted separately in the evidence-filter diagnostics. Timestamp equality is the observation-identity convention of these fixtures; the revision does not guarantee physical observation uniqueness when timing metadata are absent or unreliable.

The subsequent offline replay preserved 60/60 selected historical outcomes (primary 10, holdout 8, full-guard ablation 24, memory 10, active outage 5, movement provenance 3) and passed 14/14 boundary cases. Preservation means agreement with the historical case outcome, including the existing unsuccessful memory query; it does not mean that every historical case succeeded. The full ablation matrix, 40-query benchmark, item-level memory audit and wearable field sessions were not rerun here. The suites may contain overlapping probes and are developer-designed, not independent estimates of reliability.

## Source and run identity

| Run | Run ID | Git HEAD recorded by runner | Task-service SHA-256 prefix |
|---|---|---|---|
| Before revision | 20261204T070629_c12e2c0b | 2c95daf2b0cb53468de95669b45aa0ea1a5c37bb | 6221c682 |
| After revision | 20261204T074310_31aac30c | abbe623bdc6c03c64852c9018a35bf47b924bbe1 | 2f968d21 |
| Regression replay | 20261204T075311_420591 | abbe623bdc6c03c64852c9018a35bf47b924bbe1 | 2f968d21 |

The two source ZIPs contain the same 38 selected application files, with only `kailos/agents/task/personal_task_agent_service.py` differing between variants. They were assembled from the supplied branch export and revised task-service file, restoring Windows line endings where necessary to match the recorded hashes. For distribution, `api_server.py` and `kailos/location/tag_sharing_service.py` in both snapshots have been redacted to replace an embedded API credential, an operational IPv4 address and an operational service hostname with placeholders. No task-service file, evaluation criterion, fixture or recorded outcome was changed. The published task-service SHA-256 prefixes remain as in the table above. The original run metadata retains the historical source and script hashes; these are not assertions of byte identity for the redacted files or release runners. The remaining 31 files in the before-revision snapshot were not individually fingerprinted by the original HTTP run. These are evaluation source subsets, not full deployment checkouts. Git HEAD identifies the historical working-tree context; it does not identify the redacted export.

`source/task_service_revision.patch` is an LF-format diff for inspection. For release replay, extract the redacted snapshots in fresh directories. The HTTP runners check the distributed 38-file manifests and use loopback fixtures; no operational Git checkout is needed or supported by these release runners. The offline regression runner verifies the unchanged frozen fixture archive and uses fixed normalized release hashes for the two redacted files; all other frozen source hashes remain binding. The redacted release has not been used to generate the original recorded results. The original archived baseline and guarded snapshots and the earlier freshness patch elsewhere in the Supplement are unchanged.

## Reproduction

Use a compatible application Python environment. The recorded runs used Windows, Python 3.10.11 and MongoDB 8.2.3. The HTTP runners require FastAPI, Uvicorn, HTTPX, Requests, PyMongo and the relevant application dependencies. The offline replay also requires the application dependencies used by the frozen evaluation scripts. A complete package-version lock was not recorded for these runs.

Start a separate MongoDB instance bound to `127.0.0.1:27018` with a dedicated data directory. Do not use the production database. Ensure localhost ports 18327 and 18329 are free. Each HTTP run creates its own uniquely named test database, leaves its test records there, and stops its local HTTP wrappers at exit. The runners do not start the operational API process or production scheduler.

From this directory, extract the two source snapshots to separate workspaces. For example, in PowerShell:

```powershell
$here = (Get-Location).Path
$before = Join-Path $here 'repro_before'
$after = Join-Path $here 'repro_after'
Expand-Archive -Path '.\source\before_revision.zip' -DestinationPath $before
Expand-Archive -Path '.\source\after_revision.zip' -DestinationPath $after
python .\run_evaluation.py --project-root $before
python .\run_evaluation_hardened.py --project-root $after
python .\run_regression_hardened.py --project-root $after
```

The HTTP runners write new results to the corresponding workspace under `deployment_validation/results/` or `deployment_validation/results_hardened/`. The regression runner writes to a new run directory under `results_regression/` next to the runner. Use `--output-dir` to choose an unused destination if necessary. The offline runner does not require MongoDB, live HTTP services or a wearable; it verifies the source content and runs the frozen fixtures in a temporary workspace with network access blocked in workers. A source or outcome mismatch should be investigated, not bypassed. Reproduced run IDs and timestamps will differ. Compare outcomes rather than exact wall-clock times.

The HTTP results are supplied as the original six JSON/CSV files for each run. `case_comparison.csv` is derived from their case tables. The regression directory contains the original files from the submitted Windows result ZIP, including per-case comparisons and worker outputs. `regression_fixtures.zip` retains the original frozen input archive. The local checksum manifest covers every file in this directory except itself.

These experiments test aged and repeated states in the isolated service path. They do not validate physical sensing accuracy, arbitrary packet delays or reordering, cross-device clock synchronization, concurrent monitor/stop requests, production scheduling, or restart recovery.
