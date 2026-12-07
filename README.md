# KAILOS Agent

Research artifacts for the manuscript:

**An Integrated Spatially Grounded AI Agent Architecture for Context-Aware Intelligent Systems**

## Overview

KAILOS Agent is an integrated spatially grounded AI agent
architecture for context-aware intelligent systems.

This repository provides selected research artifacts for
the Grounding-to-Action Contract, including source snapshots,
evaluation scripts, controlled experimental fixtures,
and recorded evaluation results.

## Repository Structure

| Directory | Description |
|---|---|
| source | Archived baseline and guarded source snapshots |
| diffs | Source-level implementation differences |
| evaluation | Core evaluation scripts |
| results | Baseline and guarded evaluation results |
| contract_ablation | Contract component ablation |
| contract_boundary_challenge | Boundary-condition and freshness validation |
| memory_evidence_validation | Memory evidence validation |
| memory_holdout_40 | Fixed 40-query memory benchmark |
| deployment_validation | Deployment-path validation and regression tests |

## Reproduction

See `BASELINE_REPRODUCTION.md` and the README files
within individual experiment directories.

## Artifact Integrity

The SHA-256 manifest (`SHA256SUMS_ALL.txt`) covers
the files distributed in this repository, excluding
the manifest itself.

## Scope

This repository contains a selected subset of the
manuscript's supplementary research artifacts.

Field-session records, operational traces, latency replay
archives, and real-world deployment records are excluded
from this public distribution.

Operational credentials and server endpoints have been
redacted. Historical experimental results are preserved.

## Authors

- Junhae Lee
- Seungwoo Chae
- Dongsoo Han
