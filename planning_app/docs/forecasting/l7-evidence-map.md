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
| SOI source review and comparison | [Project approach](approach.md#why-project-1-uses-epicor-order-date); [CSV review procedure](approach.md#repeatable-soi-csv-review); [monthly comparison](README.md#compare-a-copied-soi-worksheet-with-planning); [source review](../../scripts/soi_report_review.py) and [comparison](../../scripts/soi_planning_comparison.py); [review tests](../../tests/test_soi_report_review.py) and [comparison tests](../../tests/test_soi_planning_comparison.py) | Records the Finance-pivot check, the missing-release investigation, and recovery after the closed-import date fix. The comparison repeats weekly nonvoid VA05 GBP checks, not published Finance or individual-release reconciliation. Independent count/quantity validation and historical completeness remain unresolved. Source files and detailed results are local. |
| Closed-import date handling | [Importer](../../app/core/epicor_importers.py); [sync tests](../../tests/test_epicor_sync.py); [investigation](approach.md#why-project-1-uses-epicor-order-date) | ISO date parameters address the observed ambiguity; earlier batches and future open-to-closed retention still require coverage checks. |

## Evidence not established by these artifacts

The repository cannot establish the apprentice's individual contribution,
stakeholder discussions, presentation performance, or personal reflection.
It also does not yet contain an approved order-count/quantity comparator,
prospective evaluation, measured planning benefit, or issued-forecast
monitoring. These require their own source evidence and the apprentice's
account; this index does not fill those gaps.
