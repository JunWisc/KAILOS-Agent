Contract component ablation

This folder contains the 24-probe contract ablation reported in Section VIII.D of the manuscript. It compares the archived baseline, full guarded implementation, capability-only movement admission, and six variants that selectively bypass one guard at a time. The tests exercise the original application functions in separate Python processes with fixed inputs and an in-memory database substitute. No live tag, MongoDB service, or model provider is needed.

The Windows results in results/ were produced on October 30, 2026 in the experiment/contract-ablation branch using Python 3.10.11. The aggregate comparison is in results/ablation_comparison.csv. For each variant, primary_cases.csv, holdout_cases.csv, and targeted_probes.csv record the individual test outcomes, and summary.json contains the grouped counts. These are controlled contract probes, separate from the paper's primary integration suite and holdout set.

The full guarded configuration passed all 24 targeted probes. Capability-only movement admission passed 21, and each of the six bypass configurations passed between 21 and 23. All variants preserved the expected results in four primary admissible and five holdout admissible/boundary cases. The individual bypasses are experimental interventions, not separate deployed versions of the system.

Reproduction from the included source snapshots

The original baseline and guarded source archives remain in source/, with no edits. The evaluation files under evaluation/ in the parent supplementary folder supply the shared test fixtures. The two Python files in this folder are the ablation runner and test implementation. The runner expects an OCR/Agent project directory containing api_server.py and kailos/ at its root. An isolated working copy can be prepared using the guarded source archive, without altering an existing checkout.

Place the extracted KAILOS_Agent_Supplement folder next to KAILOS_Agent_Supplement.zip. In Windows PowerShell, run the following commands from their parent directory, using an application-compatible Python environment:

$archive = (Resolve-Path '.\KAILOS_Agent_Supplement.zip').Path
$package = (Resolve-Path '.\KAILOS_Agent_Supplement').Path
$work = Join-Path (Get-Location) 'ablation_reproduction_workspace'
Expand-Archive -Path (Join-Path $package 'source\guarded_application_source.zip') -DestinationPath $work -Force
New-Item -ItemType Directory -Path (Join-Path $work 'research\evaluation') -Force | Out-Null
Copy-Item -Path (Join-Path $package 'evaluation\integration_guard_evaluation.py'), (Join-Path $package 'evaluation\integration_holdout_evaluation.py'), (Join-Path $package 'evaluation\in_memory_mongo.py') -Destination (Join-Path $work 'research\evaluation')
Copy-Item -Path (Join-Path $package 'contract_ablation\contract_ablation_evaluation.py') -Destination (Join-Path $work 'research\evaluation')
Copy-Item -Path (Join-Path $package 'contract_ablation\run_contract_ablation.py') -Destination $work
New-Item -ItemType File -Path (Join-Path $work 'research\__init__.py') -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $work 'research\evaluation\__init__.py') -Force | Out-Null
Push-Location $work
python .\run_contract_ablation.py --supplement $archive --output-dir '.\reproduced_ablation'
Pop-Location

The runner executes all nine configurations. Compare reproduced_ablation/ablation_comparison.csv with results/ablation_comparison.csv. Python warnings and incidental serialization may differ across systems. The result files included here are the original Windows outputs, not the outputs of the reproduction run.

Source provenance

The Windows run metadata in results/run_metadata.json records the hashes of the files used in that run. The task-service source on the experiment branch differs in SHA-256 from the earlier guarded snapshot in source/; the two snapshots have not been silently substituted or rewritten. A separate rerun of the eight non-baseline ablation configurations against the guarded source archive reproduced the aggregate counts from the Windows results. This cross-version check establishes agreement on the included fixtures, not byte-for-byte identity between the two application revisions.

The archived source snapshots, evaluation records, operational traces, wearable data, and latency results are preserved. The root `SHA256SUMS_ALL.txt` provides checksums for the complete package, excluding itself.
