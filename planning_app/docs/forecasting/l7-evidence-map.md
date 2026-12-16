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
| EDA and method rationale | [Project approach](approach.md#project-1-baseline-and-eda-evidence); [AI Tools guide](README.md#browser-eda-workflow) | Distinguishes statistical SARIMAX from supervised gradient-boosting ML and a seasonal baseline. The ML candidate is the direct applied-ML evidence for K1; SARIMAX should not be presented as a machine-learning algorithm. Retrospective findings do not establish historical as-of accuracy or a final year-round model choice. |
| Benchmarks and model experiments | [Experiment guidance](README.md#browser-model-experiments); [weekly review script](../../scripts/weekly_intake_review.py); [model comparison script](../../scripts/weekly_model_comparison.py); [live model interpretation](approach.md#simplified-forecasting-workflow-7-december-2026) | The live gradient-boosting result is for one fixed, basic feature/settings configuration, not the full model family. Recent-lag variants were explored separately but do not establish that one lag is best at every lead. DEV-13 was inspected and reused for SARIMAX order selection, so it is development evidence rather than an untouched final test. Production issues and monitors five model variants; that is evaluation, not proof of business benefit or approved operational adoption. |
| Application and testing | [Forecasting routes](../../app/forecasting/routes.py); [experiment tests](../../tests/test_forecast_experiments.py); [production issue and monitoring guide](README.md#automatic-monday-issue) | Demonstrates tested software behaviour and a live issue/monitoring workflow. Initial prospective evidence is short; user acceptance and measured business impact remain to be established. |
| SOI source review and comparison | [Project approach](approach.md#why-project-1-uses-epicor-order-date); [CSV review procedure](approach.md#repeatable-soi-csv-review); [monthly comparison](README.md#compare-a-copied-soi-worksheet-with-planning); [source review](../../scripts/soi_report_review.py) and [comparison](../../scripts/soi_planning_comparison.py); [review tests](../../tests/test_soi_report_review.py) and [comparison tests](../../tests/test_soi_planning_comparison.py) | Records the Finance-pivot check, the missing-release investigation, and recovery after the closed-import date fix. The comparison repeats weekly nonvoid VA05 GBP checks, not published Finance or individual-release reconciliation. Independent count/quantity validation and historical completeness remain unresolved. Source files and detailed results are local. |
| Closed-import date handling | [Importer](../../app/core/epicor_importers.py); [sync tests](../../tests/test_epicor_sync.py); [investigation](approach.md#why-project-1-uses-epicor-order-date) | ISO date parameters address the observed ambiguity; earlier batches and future open-to-closed retention still require coverage checks. |
| Tuning, seasonality and business events | [Tuning guidance](README.md#december-2026-tuning-experiment); [seasonal rationale](approach.md#seasonal-forecasts-and-known-shutdowns); [event calendar](../../app/forecasting/business_events.py); [experiment code](../../scripts/weekly_model_tuning.py); [tests](../../tests/test_weekly_model_tuning.py) | Separates parameter selection from development evaluation. Optional shutdown and promotion features are hindsight-informed exploratory signals; historical event coverage, availability at past cutoffs and missing year-end actuals remain unresolved. Customer/group forecasts are not issued in the live cohort. |
| Configurable multi-year rolling evaluation | [Workflow and controls](README.md#configurable-rolling-tuning); [rationale](approach.md#moving-beyond-the-fixed-december-experiment); [configuration](../../app/forecasting/tuning_config.py); [rolling engine](../../scripts/rolling_model_tuning.py); [temporal and scoring tests](../../tests/test_rolling_model_tuning.py) | Selects parameters before each evaluation year, with configurable history, horizon, cadence, grids and budget. Compares seasonal baselines and event-aware models on common targets, reporting yearly, shutdown and lead breakdowns. Retrospective and hindsight-informed, not an untouched final holdout, causal estimate or demonstrated business benefit. |
| Model research and challenger selection | [Research rationale and evaluation protocol](approach.md#active-model-research-alongside-live-forecasting); [configuration and shortlist workflow](README.md#configurable-rolling-tuning); [experiment tests](../../tests/test_forecast_experiments.py) | Keeps locked operational comparators separate from named research configurations. Records the tuning recipe, selected settings, source result and shortlist rationale. A new capture does not reset the holdout: the tests check overlap across extracts, and the report must account for prior analyses outside the log. Preselect a challenger before confirmation rather than choosing a winner on those weeks. |
| LIVE research versus operational issuance | [Worker deployment and verification](README.md#live-research-worker); [research service and queue](../../app/forecasting/experiments.py); [Monday issuance](README.md#automatic-monday-issue) | DEV verifies the implementation; planning managers can use the deployed workflow for research on LIVE extracts. Local integration tests in production mode verify queueing, worker execution and shortlisting without issuing forecasts. This is not a LIVE deployment record, stakeholder acceptance, or proof of a challenger forecast's prospective accuracy. |
| Structural demand and shutdown-coverage review | [Review guide](README.md#customer-changes-and-shutdown-coverage); [rationale](approach.md#investigating-structural-demand-changes); [review logic](../../app/forecasting/customer_review.py); [tests](../../tests/test_customer_review.py) | Compares captured customer sets around user-supplied change dates and explains saved-run exclusions. Descriptive GBP evidence, not proof of unit changes, causality, complete source coverage or implemented group forecasts. Commercial context stays local. |
| Customer-level versus company-level architecture | [Comparison controls](README.md#top-five-customer-forecasting-comparison); [rationale](approach.md#testing-customer-level-forecasts-without-future-selection); [target-series contract](data-contract.md#optional-customer-target-series); [attribution](../../app/forecasting/customer_forecasting.py); [engine and tests](../../tests/test_rolling_model_tuning.py) | Freezes top-five IDs before tuning, retains remaining/unattributed value and compares independently tuned stream forecasts summed on common company targets. Tests future-selection leakage, exact actual reconciliation, additive baseline identity, zero/missing semantics, cost and component failures. This establishes experimental software behaviour, not improved forecasting, causal effects or historical as-of accuracy. |

## Evidence still needed

Further evidence is needed for stakeholder validation, an approved
order-count/quantity comparator, more prospective observations, and measured
planning benefit. The production issue and monitoring workflow is operating;
retain its records and report the limited observation window without
overstating what it establishes. Record user feedback, governance decisions
and any model changes as this work progresses.

After deploying the research worker, retain the first LIVE smoke-test record:
extract reference, queued and completed run, worker status and an unchanged
issued forecast log. For a model change, retain the preselected challenger
and comparator, record any reused evaluation weeks, and separately monitor
forecasts recorded before actuals arrive. These are different evidence from
the local software tests and the retrospective model scores.
