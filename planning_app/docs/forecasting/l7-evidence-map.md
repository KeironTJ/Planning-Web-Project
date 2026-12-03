# AI Level 7 project evidence index

## Scope and use

This index links project artifacts to the project-report criteria in the
locally supplied KSB tracker. It records what the work demonstrates, its
limitations and the evidence still needed.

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
| Application and testing | [Forecasting routes](../../app/forecasting/routes.py); [experiment tests](../../tests/test_forecast_experiments.py) | Demonstrates tested software behaviour. User acceptance and measured business impact remain to be established. |
| SOI source review and comparison | [Project approach](approach.md#why-project-1-uses-epicor-order-date); [CSV review procedure](approach.md#repeatable-soi-csv-review); [monthly comparison](README.md#compare-a-copied-soi-worksheet-with-planning); [source review](../../scripts/soi_report_review.py) and [comparison](../../scripts/soi_planning_comparison.py); [review tests](../../tests/test_soi_report_review.py) and [comparison tests](../../tests/test_soi_planning_comparison.py) | Records the Finance-pivot check, the missing-release investigation, and recovery after the closed-import date fix. The comparison repeats weekly nonvoid VA05 GBP checks, not published Finance or individual-release reconciliation. Independent count/quantity validation and historical completeness remain unresolved. Source files and detailed results are local. |
| Closed-import date handling | [Importer](../../app/core/epicor_importers.py); [sync tests](../../tests/test_epicor_sync.py); [investigation](approach.md#why-project-1-uses-epicor-order-date) | ISO date parameters address the observed ambiguity; earlier batches and future open-to-closed retention still require coverage checks. |
| Tuning, seasonality and business events | [Tuning guidance](README.md#december-2026-tuning-experiment); [seasonal rationale](approach.md#seasonal-forecasts-and-known-shutdowns); [event calendar](../../app/forecasting/business_events.py); [experiment code](../../scripts/weekly_model_tuning.py); [tests](../../tests/test_weekly_model_tuning.py) | Separates parameter selection from a reserved development comparison. Optional shutdown and promotion features are hindsight-informed exploratory signals; historical event coverage, availability at past cutoffs and missing year-end actuals remain unresolved. Group-level forecasts are not implemented. |
| Configurable multi-year rolling evaluation | [Workflow and controls](README.md#configurable-rolling-tuning); [rationale](approach.md#moving-beyond-the-fixed-december-experiment); [configuration](../../app/forecasting/tuning_config.py); [rolling engine](../../scripts/rolling_model_tuning.py); [temporal and scoring tests](../../tests/test_rolling_model_tuning.py) | Selects parameters before each evaluation year, with configurable history, horizon, cadence, grids and budget. Compares seasonal baselines and event-aware models on common targets, reporting yearly, shutdown and lead breakdowns. Retrospective and hindsight-informed, not an untouched final holdout, causal estimate or demonstrated business benefit. |
| Structural demand and shutdown-coverage review | [Review guide](README.md#customer-changes-and-shutdown-coverage); [rationale](approach.md#investigating-structural-demand-changes); [review logic](../../app/forecasting/customer_review.py); [tests](../../tests/test_customer_review.py) | Compares captured customer sets around user-supplied change dates and explains saved-run exclusions. Descriptive GBP evidence, not proof of unit changes, causality, complete source coverage or implemented group forecasts. Commercial context stays local. |
| Customer-level versus company-level architecture | [Comparison controls](README.md#top-five-customer-forecasting-comparison); [rationale](approach.md#testing-customer-level-forecasts-without-future-selection); [target-series contract](data-contract.md#optional-customer-target-series); [attribution](../../app/forecasting/customer_forecasting.py); [engine and tests](../../tests/test_rolling_model_tuning.py) | Freezes top-five IDs before tuning, retains remaining/unattributed value and compares independently tuned stream forecasts summed on common company targets. Tests future-selection leakage, exact actual reconciliation, additive baseline identity, zero/missing semantics, cost and component failures. This establishes experimental software behaviour, not improved forecasting, causal effects or historical as-of accuracy. |

## Evidence still needed

Further evidence is needed for stakeholder validation, an approved
order-count/quantity comparator, prospective evaluation, measured planning
benefit and issued-forecast monitoring. Retain the supporting records and
decisions as this work progresses.
