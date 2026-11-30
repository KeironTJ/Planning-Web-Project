# AI Level 7 project evidence index

## Scope and use

This file is a navigation aid for project artifacts, not assessment evidence.
It uses the locally supplied KSB tracker to identify the project-report
criteria, but does not judge attainment. It contains no personal reflection
and does not infer an individual's contribution from code.

## Method 1 KSBs

The local tracker lists these KSBs for Assessment Method 1:

- **Knowledge:** K1, K3, K5, K6, K13, K14, K23, K26, K28
- **Skills:** S2, S3, S4, S5, S7, S9, S10, S11, S15, S17, S18, S22, S24,
  S25, S27
- **Behaviours:** B2, B6

## Artifact locations

| Evidence area | Project artifacts | Boundary |
| --- | --- | --- |
| Data definitions and source limitations | [Data contract](data-contract.md); [data-readiness implementation](../../app/forecasting/data_quality.py) | Describes the technical rules and known gaps; it does not approve the data. |
| EDA and method rationale | [Project approach](approach.md#project-1-baseline-and-eda-evidence); [AI Tools guide](README.md#browser-eda-workflow) | Contains development findings, not proof of historical as-of accuracy or a final model choice. |
| Benchmarks and model experiments | [Experiment guidance](README.md#browser-model-experiments); [weekly review script](../../scripts/weekly_intake_review.py); [model comparison script](../../scripts/weekly_model_comparison.py) | Comparisons use development extracts; no model is issued or selected for planning use. |
| Application and testing | [Forecasting routes](../../app/forecasting/routes.py); [experiment tests](../../tests/test_forecast_experiments.py) | Demonstrates software behaviour, not individual authorship, user acceptance, or business impact. |
| SOI reconciliation | [Project approach](approach.md#why-project-1-uses-epicor-order-date) | Records the 12-of-13 weekly GBP comparison and week 39 residual. Source workbooks were supplied locally and are not in the repository. |

## Evidence not established by these artifacts

The repository cannot establish the apprentice's individual contribution,
stakeholder discussions, presentation performance, or personal reflection.
It also does not yet contain an approved order-count/quantity comparator,
prospective evaluation, measured planning benefit, or issued-forecast
monitoring. These require their own source evidence and the apprentice's
account; this index does not fill those gaps.
