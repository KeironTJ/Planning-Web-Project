# Forecasting project approach

## Purpose

Develop two linked projects:

1. **AI intake forecasting:** predict incoming orders, order value, and volume.
2. **Intake-to-output conversion:** use Project 1's forecasts and the existing
   backlog to predict shipped value and volume over the next 12-16 weeks,
   accounting for amendments, cancellations, and shipment timing.

Complete the modelling lifecycle for Project 1 first, then Project 2. Evaluate
each separately and the combined workflow end to end.
The [overview](README.md) defines the scope; the [data contract](data-contract.md)
records source definitions and findings.

## How to read this document

The stages below describe the planned method, not completed work. Findings in
the later sections are tied to the named captures and comparisons; they do not
by themselves establish source approval or assessment attainment.

## Planned delivery stages

### 1. Define the business problem

Agree who will use the forecasts, which decisions they support, and the cost
of over- or under-forecasting. Confirm horizons, groups, and how known orders
will contribute alongside forecast new intake. Output is measured at shipment,
not invoice or production-completion date.

**Planned output:** forecast definitions and measurable acceptance criteria agreed
before final evaluation.

### 2. Prepare reliable history

For Project 1, use Planning's imported VA05 data and assign intake to
financial periods by Epicor order date. Use published SOI as a reconciliation
reference, with Shop and manual adjustments shown separately. Treat the open
month as provisional.
For Project 2, link subsequent changes, cancellations, and actual shipments
without counting changes already included in the intake figures. Reconcile
movement from opening order book to closing order book.

Save versioned datasets separately from operational tables, retaining source
parameters, extraction details, mappings, quality results, and calculation
settings.

Choose the inclusive order-date window when saving a VA05 extract. Review
its coverage and investigate discrepancies in Data Readiness before using
the saved observations for EDA. Send source corrections to authorised owners
as a worklist; save a separate extract for the same dates once corrections are
available in Planning. Choose training and evaluation windows later, not
when reviewing coverage.

**Planned output:** a reconciled dataset and data-quality report for the first
target.

### 3. Explore demand

For weekly GBP, start with coverage, gaps, zeros, trend, lag relationships
and outliers. Then profile model, size within model and Epicor customer
group on the same eligible releases. Reconcile each breakdown to weekly
GBP. Use concentration, category activity, missing or conflicting labels,
and contributors to peak weeks to decide which groups merit further study.
Distinguish missing data from genuine zero demand; do not remove a spike
solely because it is unusual.

Before fitting, record each candidate feature's coverage, stability and
availability at the forecast cutoff. Keep, defer or reject it with a reason.
Check whether earlier history supports seasonal tests; fewer than 52
observations cannot establish a full annual pattern. Freeze the target
definition, feature list and chronological evaluation plan before fitting.

For Project 2,
Examine how much intake eventually ships, how long it takes, and how amendments
and cancellations vary by customer and work content. Recent unshipped intake
must not be treated as lost or cancelled.

**Planned output:** EDA findings that justify preparation, features, and candidate
models, including whether groups need separate treatment.

### 4. Establish benchmarks

Test simple intake/output forecasts such as the latest period and the same
period last year, where history permits. Establish an intake-to-shipment
baseline using observed conversion and timing. Evaluate forward from several
historical cutoffs across the full 12-16-week output horizon.

Fit preprocessing on training data only and use information available at each
cutoff. Reserve a final holdout for evaluation after model selection.

**Planned output:** repeatable baseline results by group and horizon.

### 5. Develop and tune models

Compare a small set of statistical and machine-learning approaches supported
by the EDA. Test features and tune within an agreed budget using the same
time-based evaluation as the benchmarks.

First develop and evaluate AI intake forecasts against simple intake baselines.
Then compare intake-to-output models with a simple conversion baseline and a
direct output forecast. Evaluate shipped value and volume as well as stage
errors, including the effect of uncertain intake.
Do not assume volume converts to value at a fixed average price.

Record dataset, code and model versions, settings, features, cutoffs, runtime,
and results. Use rolling cutoffs with the same target weeks for every
candidate and baseline. Fit transformations and tune only inside the
development period. Apply the selected settings to an untouched or
prospective holdout, review errors by period and relevant group, and retain
the simpler approach unless complexity adds useful value.

**Planned output:** a justified model choice and final holdout results.

### 6. Deliver and monitor

Bring dataset selection, evaluated model selection, forecasts, uncertainty,
and exports into AI Tools. Show the data, settings and scores behind each
selectable model. Review usability with intended users.

Store issued forecasts and compare them with actuals. Agree review, retraining,
and replacement criteria; keep forecasting separate from live planning changes.

**Planned output:** a usable workflow, feedback, monitoring, and project
evaluation.

## Evaluation

| Measure | Purpose |
| --- | --- |
| MAE | Report value errors in GBP, volume errors in verified units, and order-count errors for the relevant project |
| Bias | Identify systematic over- or under-forecasting |
| WAPE | Express relative error where actual totals are nonzero |
| Interval coverage and width | Assess uncertainty where intervals are produced |

Report each project's outputs by customer group and horizon as well as overall.
Assess runtime, reproducibility, explainability, usability, and planning value alongside
accuracy. Record unsuccessful experiments too.

## Project report and evidence

This is a project working record, not the final AI Level 7 report. For each
completed check, retain the question, source and version, method, result,
decision, and limitation. Planned stages are not evidence that work is
complete. The [L7 evidence index](l7-evidence-map.md) locates project
artifacts and links them to the relevant assessment criteria.

Keep review evidence from both environments. Development notes show why
checks or workflows changed; production notes show what happened after
deployment and what still needed attention. When citing evidence in the
report, record the environment-qualified extract reference (for example
`DEV-12` or `LIVE-12`), capture date, and rules version. An extract number
on its own is not unique across environments. Link related decisions in
the report rather than copying notes between databases.

| Report area | Evidence to locate or produce |
| --- | --- |
| Business and system understanding | Planning needs, forecast definitions, Epicor mappings, and release/job/assembly relationships |
| Data preparation and governance | Profiles, UOM and cancellation rules, reconciliation, access controls, and dataset versions |
| EDA and method selection | Observed patterns, preparation decisions, technical references, and baseline/candidate rationale |
| Experiments and evaluation | Time-based splits, leakage controls, tuning, errors, uncertainty, and holdout results |
| Delivery and reflection | Tests, user feedback, business usefulness, trade-offs, limitations, and revised decisions |

The source review already shows why one-piece job planning does not make every
imported row one item, why classification is separate from forecast inclusion,
and why refreshed operational tables cannot reconstruct an earlier order book.
The [data contract](data-contract.md#local-data-checks) holds the supporting
findings rather than duplicating them here.

Use approved aggregates or anonymised examples in shared documentation.

### Why Project 1 uses Epicor order date

The first reconciliation used the customer order-received date. The
August-October SOI preparation workbooks showed that Finance uses Epicor
order date to look up the financial week, then assigns that week to a
financial month. The 2026 calendar follows a 4-4-5 pattern. Using order date
reduced the sum of absolute weekly differences by 78% in September and 25%
in October, although receipt date gave closer monthly totals in both months.
The project uses order date for period assignment and keeps receipt date
as a separate field.

Rechecking the August-October preparation pivots against the Week 45 SOI
report, the pre-final-week VA05 totals plus final-week VA05 and Shop matched
12 of 13 published weekly totals for weeks 31-43. The reconstructed week 39
total is £0.0747 higher than the report (about seven pence). This verifies
weekly GBP only; order counts, quantities/UOM, and source completeness still
need reconciliation. Keep the residual visible rather than treating this as
full data approval.

In week 40, Finance had moved a customer stock order from week 37 to week 40
for reporting. A fresh Epicor export matched the local import for all three
orders checked; the stock order's source date and GBP value had not changed.
That is why published SOI is a cross-check rather than the forecast source:
it includes Shop and manual adjustments that a refreshed VA05 extract does
not reproduce.

On 1 December, a separate one-off comparison used the 19 November `DEV-7`
Planning extract and the Week 45 report's `Intake Report Data` for weeks
31-43. Published GBP differed from Planning's net GBP by more than £1 in
all 13 weeks; week 34 also has an excluded-release exception in `DEV-7`.
This is not the 12-of-13 comparison above: that compared Finance's own
preparation pivots plus Shop with the published report.

The local comparison records published GBP, Shop, Planning's net and void GBP,
the month-end VA05 main-row total, and exception values by their reported
week. In week 40, it shows the known September correction separately and
highlights the effect of Planning's void exclusion. Neither the correction
nor the Shop subtotal alone establishes the cause of the remaining difference;
their treatment and any overlap with other reporting adjustments need checking.
The sources were captured at different times. This comparison was calculated
once and saved locally as `soi-finance-comparison-dev-7-weeks-31-43.csv`;
it is not yet a repeatable automated Finance reconciliation.

After questioning the choice of the older `DEV-7` capture, the comparison was
repeated with `DEV-10` and its adjusted derivative `DEV-11`, both based on the
26 November capture. Their week 40 net totals agree, but are lower than
`DEV-9` from 25 November. A release-key check found nonvoid week-40
releases present in `DEV-9` and the October worksheet CSV but absent
throughout `DEV-10` and `DEV-11`. These releases were also absent from the
local sales-order table at the time. This identified a coverage difference,
not why the records disappeared. It was not explained by the `DEV-10` to
`DEV-11` adjustments.

The main observations in `DEV-9` have import timestamps matching the 19
November open-order batch to within a second; they are marked open in the
October source CSV. The available audit shows a successful open-order refresh
on 26 November between the captures, with no successful closed-order import
in that interval. That refresh replaces existing open rows with the new open
response. This supports
investigating an open-to-closed import timing gap or an omitted source
response; neither explanation is established without an Epicor check.

For a like-for-like starting point, the local
`soi-va05-vs-dev11-weeks-31-43.csv` compares the copied SOI VA05 main-row
nonvoid GBP directly with the DEV-11 nonvoid GBP, without adding Finance's
Shop or published adjustments. The October rows without complete intake
fields remain separate. This weekly comparison is also a one-off calculation.

A subsequent release-key check covered all 13 weeks. It found nonvoid
source releases absent from `DEV-11`, including orders absent entirely;
most of the missing release keys were present in `DEV-9`. This does not
establish why they were absent. A local release list and weekly breakdown
retain the detail. Incomplete October source rows were not counted as missing
intake releases.

On 1 December, a closed-order import requested 1 January to 1 December 2026
but returned only rows dated 5-12 January. Read-only BAQ checks showed
that ambiguous slash dates were interpreted month-first: `02/03/2026` to
`02/04/2026` returned 3-4 February, while ISO dates returned the intended
2 March-2 April range. The closed importer now sends ISO dates, including for
scheduled and manually entered ranges. Previous successful batches do not
prove that their intended date ranges were loaded. A read-only fetch for the
intended 2026 range returned substantially more rows, including release keys
absent from `DEV-11`; it did not change Planning data. A corrected import and
new capture were then used to check recovery.

After the corrected closed import, `DEV-12` was captured on 1 December. Its
47 completed weekly totals matched independent SQL. Most source release
keys previously absent from `DEV-11` appear in `DEV-12`, some now void.
Other keys remain absent, although their orders appear with other releases.
The week-40 nonvoid VA05 difference between the source CSV and Planning
fell substantially.

The direct comparison is not yet a reconciliation. In weeks 34 and 37,
`DEV-12` includes nonvoid releases whose keys are not in the copied SOI files.
The copies do not include every workbook sheet. Checking other sheets found
two groups reported in later weeks; their values matched Planning when checked
at the appropriate order or release grain. Some releases are now void. The
review identified these as reporting adjustments. For Planning intake, retain
the Epicor order-date basis rather than automatically applying the adjustments.
This does not establish the reason for every remaining difference. Local
comparison and release-detail CSVs retain the findings.

Other differences in the copied nonvoid VA05 rows for weeks 31-43 include
releases now void in `DEV-12`, absent release keys, additional nonvoid
Planning releases and changes to matched values or quantities. These may
include further workbook adjustments or changes between snapshots and are
not automatically importer errors. A local release-level breakdown
reconstructs the weekly differences for investigation.

For weeks 31-43, the sum of absolute weekly GBP differences divided by the
published SOI total is 5.97% for `DEV-12`, compared with 12.36% for `DEV-11`.
Against the copied nonvoid VA05 rows, the equivalent figures are 2.06% and
8.62%. These are reconciliation differences, not confirmed error rates:
published SOI includes Shop and reporting adjustments, and the copied VA05
comparison excludes the incomplete October rows and omits other workbook
sheets.

The user considered the copied-VA05 difference potentially manageable and
questioned the effect of snapshot differences. As a sensitivity only,
omitting the two known timing groups from `DEV-12` reduces the measure to
0.83% against the unchanged copied-source total. This is not a revised
reconciliation or a decision to omit those releases from Planning intake: it
illustrates the impact of the known incomplete comparison. The void-status
and value changes show differences between observations, but their individual
causes and the remaining absent or additional keys have not all been established.

An `observed` weekly status and SQL agreement verify the calculation over the
saved capture, not source completeness. `DEV-12` is a reasonable provisional
basis for exploratory weekly GBP work, not evidence that earlier years are
complete or that its values reproduce historical as-of snapshots. Check
earlier-year coverage before relying on it for multi-year modelling, and check
open-to-closed retention before relying on ongoing refreshes.

### Provisional month-end count and quantity profile

The `VA05 Full Mth @ EOM` sheets in the August, September and October 2026
SOI preparation workbooks were profiled. For each month the profile kept
main/no-assembly rows (`AsmSeq` blank or 0) with a valid order date, counted
distinct order numbers and complete order-line-release keys, and summed
`Release Qty` separately by source UOM. Detailed results remain local.

The reporting quantity is `Release Qty`. Finished `UNITS` are reported in EA;
fabric cuts are typically M. Keep these units separate. `Selling Qty` matched
`Release Qty` on the date-valid main rows, but it is not the selected reporting
measure.

In the October sheet, additional rows have an order number and GBP/week
labels but no order date, line, release, UOM, or quantity. They are a September
allocation correction, not new October intake. Exclude them from October order
counts and quantity totals; retain them separately when reviewing the reported
value allocation.

All date-valid main rows in the three profiles have `Void=0`; both `Released=0`
and `Released=1` occur. The profile did not filter on `Released`. This describes
the observed rows, not a decision about release-status eligibility. The
allocation-correction rows have no void or release status.

The October WIP workbook is the intended report for that month; its `VA05 Full
Mth @ EOM` sheet supplies the October rows. The August and September SOI
preparation files were also selected as the working source basis for their
months. These are source-derived measures, not an independent check against
separate count or quantity totals. The published intake report provides no
such comparator. Release/void inclusion and an independent count/quantity
validation remain unresolved.

### Repeatable SOI CSV review

Copy the entire `VA05 Full Mth @ EOM` worksheet, including its original
headers, to a local CSV. No extra columns or row classification are required.
The [review script](../../scripts/soi_report_review.py) selects the order,
release, date, week, month, status, UOM, `Release Qty` and GBP fields it needs;
the remaining columns stay in the local source file. CSV may be UTF-8 or
Windows-1252. Dates can be `DD/MM/YYYY`, ISO `YYYY-MM-DD`, or whole Excel
serials using the **1900** date system. Serial zero is not a date. Status
flags accept `0`/`1`, `FALSE`/`TRUE` (case insensitive), or blank.

From `planning_app`, for example:

```powershell
python -m scripts.soi_report_review --input .\data\soi-2026-08.csv --output-dir .\data\soi-review-2026-08-full
```

The script uses the order date to calculate the SOI period and checks it against
the source week/month labels. Blank or zero `AsmSeq` is treated as main; other
non-negative integer sequences are counted as subassemblies, not intake.
Duplicate main release keys are excluded in full rather than counted twice.
Rows that cannot be assigned or interpreted appear in `exceptions.csv` with
their source line, labels and GBP value; their meaning is not guessed. Review
exceptions before relying on totals. In particular, the known October
allocation correction should be checked there and kept separate from intake.

`profile.csv` contains weekly and monthly counts, VA05 values and status
breakdowns. `quantity-by-uom.csv` keeps source UOMs separate. Both `Void`
scenarios and `Released` status counts are retained; the utility does not
decide eligibility. Order counts by void status can overlap when an order has
releases in more than one status. A monthly row covers only the weeks present
in the CSV, not necessarily a complete month.

The raw-source review does **not** automatically reconcile to the published
Finance report or include Shop, manual adjustments or exception values in
VA05 totals. Comparison fields are blank, not zero. To reconcile, obtain the
published weekly totals and separately account for adjustments and exceptions;
investigate the remaining differences. The earlier normalized format remains
available with `--normalized`, using its
[template](soi-review-input-template.csv), but is not needed to review a
copied worksheet.

The full August CSV reproduces the provisional August profile; the September
and October CSVs also reproduce their profiles, with the
incomplete October rows reported as exceptions. This verifies repetition
against copied source data, not independent validation. Source CSVs and outputs
stay local. The script refuses to overwrite different existing outputs: use a
new output directory when the input changes.

The [monthly comparison command](README.md#compare-a-copied-soi-worksheet-with-planning)
now repeats the direct weekly nonvoid VA05 comparison against a selected saved
Planning extract, including independent SQL verification and source exceptions.
It reproduced the earlier weekly comparison for weeks 31-43. It does not
automatically reconcile published Finance totals or individual releases.

### Review feedback

On 18 November 2026, review of the VA05 findings highlighted that the number of
records makes a single mixed list difficult to work through. Filtering by
finding type is the next usability improvement to assess. This is a review
workflow issue, not evidence that every flagged record is an error or needs
individual correction.

## Project 1: baseline and EDA evidence

The first milestone was a weekly GBP baseline from Planning's imported VA05.
Aggregate one value per release by financial week, check historical coverage,
and compare representative periods with SOI. Separate known reporting
adjustments from unexplained differences. The resulting history reflects
VA05 values at extraction, not what the order book showed at each close.

Use the net VA05 view for the GBP baseline: exclude lines marked void at
extraction and report their value separately. In the 45 completed 2026
weeks checked, voided lines accounted for 4.54% of stored release value,
with a maximum weekly impact of 15.08%.

The weekly intake chart and table matched independent read-only SQL for all
45 completed financial weeks in development capture `DEV-6` (19 November
2026, `va05-local-v3`, `weekly-net-gbp-v1`). The SQL comparison uses the
capture's four-decimal GBP precision. The first local dataset excludes
partial week 46. Week 34 is marked incomplete: its one release with
conflicting GBP and void status is excluded, and the remaining observed
total is retained.

The first benchmark predicts each week from the preceding week (44
one-week-ahead comparisons). A sensitivity check skips comparisons where
week 34 supplies either the forecast input or the actual. Both checks use
one VA05 capture, so they do not recreate historical order-book snapshots.
The [review command](../../scripts/weekly_intake_review.py) reruns capture
validation, CSV generation and the benchmark. The
[independent SQL](../../scripts/verify_weekly_intake.sql) verifies release
counts and GBP totals against the saved rows. See the
[run instructions](README.md#reproduce-the-weekly-gbp-review).

On the same 41 forecast weeks, the previous-four-week mean reduced WAPE
from 19.00% to 16.85% relative to the previous-week forecast. With week 34
excluded from both targets and lookbacks, the mean still had lower WAPE
(16.99% versus 19.23%) but higher overforecast bias. It reduced two of the
three largest previous-week misses substantially but barely changed the
third. These are development results; reserve future weeks for a held-out
comparison before choosing a default.

The repeatable EDA (`--eda`) found 44 unflagged observations, no missing
or zero weeks in the verified period, and one outlier candidate (week 1).
Lag-one and lag-two correlations remained positive after removing week 1
for sensitivity; lag four weakened. The spike remains in the source.
This supports testing a small lag-based regression, not assuming annual
seasonality from less than a full year.

Saved capture `DEV-7` (19 November 2026) includes the four mix dimensions
analysed at that stage, before the customer-ID breakdown was added.
All 45 completed weeks matched independent SQL, and each mix breakdown
reconciled to the weekly included release counts and net GBP. No conflicting
labels were found among included releases; missing labels remained unassigned.

| Candidate | Saved-extract evidence | Decision for the first learned model |
| --- | --- | --- |
| Prior weekly net GBP | Lag-one and lag-two relationships persisted when week 1 was removed in sensitivity analysis. | Use a small set of lagged totals or summaries of completed weeks. |
| Product model | 237 categories; median active in 11 of 45 weeks; 20 active only once; 2,077 releases unassigned. | Defer per-model inputs. Test broader lagged product shares separately if justified. |
| Size within model | 835 combinations; median active in six weeks; 5,651 releases unassigned. | Defer: sparse combinations and unverified size definitions. |
| Production size within model | 942 combinations; median active in five weeks; 2,100 releases unassigned. | Defer for the same reasons; do not treat as interchangeable with size. |
| Epicor customer group | 16 groups; median active in 27 weeks; top five accounted for 90.1% of net GBP; two releases unassigned. | Best mix candidate for a separate lagged-feature comparison, not a first-model requirement. Group concentration does not establish account concentration. |
| Calendar, receipt activity and quantity | One verified calendar year, incomplete historical shutdown dates, and unverified quantity basis/UOM. | Use the calendar to assign weeks; defer these predictor families for the first experiment. |

The Christmas shutdown is part of the trading calendar. Mark the confirmed
shutdown weeks in the history and retain any orders recorded during them.
Check year-end gaps against each year's shutdown dates before treating a
week with no records as zero intake. The three year-end gaps in local VA05
contain receipt-dated orders but no orders dated in those weeks. Nearly all
of those receipts have January order dates. This is consistent with the
shutdown affecting order entry, but the exact historical closure dates
are not verified. Keep those weeks separate from confirmed zero-intake
weeks.

## Current milestone: make the EDA evidence visible

The initial analytical review is complete for the one-week-ahead GBP
prototype. The browser now shows the `DEV-7` weekly-net distribution and
summaries using the same calculation as the `--eda` command. It identifies
week 1 as an IQR outlier candidate while keeping it in the extract, and
separately marks week 34 as a data-quality exception. Its sensitivity table
compares all observed completed weeks, outlier-excluded weeks, quality-flag
excluded weeks, and both exclusions. Partial weeks and unavailable values are
not filled with zero; no saved data is changed.

Completed weeks now link to a saved-release investigation. This shows the
same inclusion/exclusion decisions as the weekly aggregation, conflicting
main observations, latest record reviews and the largest captured mix
contributors. Review outcomes stay at record level; business explanations
use week-labelled extract notes. Neither clears a calculation exception or
changes the frozen values. Any reconciled calculation needs a separate,
evidenced preparation step. An explained shutdown-related spike is not
automatically removed or redistributed.

Browser checks against `DEV-7` confirmed that the retained totals for weeks 1
and 34 were unchanged. Week 34's single excluded release showed both conflicting
main observations and existing review evidence without clearing the weekly flag.
The CLI still matched all 45 completed weeks to independent SQL and the
existing CSV. Focused tests cover release grain, filters and pagination,
record-review return links, note permissions and persistence, and unchanged
weekly exclusions after acceptance.

**Time patterns and lags** now explores the saved multi-year history in the
browser, including gap-aware lag correlations, retrospective outlier
sensitivity and a same-financial-week-last-year benchmark on the same eligible
targets as previous week. The current capture does not establish historical
as-of accuracy or a complete closure calendar. Record findings in the extract
notes and use **Feature decisions** to record candidate inputs, evidence,
coverage, cutoff availability and rationale. These decisions do not configure
models or approve data. Continue source
reconciliation separately; no new capture is required for this analysis.

On `DEV-9`, the browser calculation was checked against independent SQL for
307 completed weeks. On 248 common unflagged targets, previous-week WAPE was
21.96% and same-financial-week-last-year WAPE was 27.61%. These are
development scores on this capture, not historical as-of or holdout results;
they use different target weeks from the multi-model comparison below.

### Financial-week feature comparison

On `DEV-9`, a read-only development run verified 307 completed weekly totals
against independent SQL, then compared gradient boosting with four prior-week
values against the same model with the target financial-week number added.
Both used identical settings and 267 common targets after excluding
quality-flagged weeks from training and target/lookback windows.

| Financial year | Targets | Four lags WAPE | Four lags + financial week WAPE |
| --- | ---: | ---: | ---: |
| 2021 | 28 | 22.95% | 24.64% |
| 2022 | 52 | 27.18% | 27.21% |
| 2023 | 52 | 19.92% | 19.74% |
| 2024 | 51 | 20.19% | 20.81% |
| 2025 | 47 | 14.44% | 14.22% |
| 2026 | 37 | 17.92% | 17.93% |
| Overall | 267 | 20.57% | 20.82% |

The calendar feature did not improve overall WAPE in this comparison. This
does not rule out other calendar representations or establish a final feature
choice: the run is untuned, uses the current capture rather than historical
as-of observations, and is not a holdout. The browser comparison can save new
runs with this additional method; older runs do not acquire predictions.

### First learned forecast: development comparison

The [review command](../../scripts/weekly_intake_review.py) now supports
`--experiment`: a one-lag regression refitted on an expanding history, with
at least eight adjacent prior training pairs. It compares previous-week and
four-week-mean benchmarks on the same targets, reports MAE, WAPE and bias,
and shows each prediction. No model is saved or issued.

On frozen `DEV-7`, for 36 common targets in weeks 10-45, the four-week mean
had 16.29% WAPE, the previous-week benchmark 18.00%, and regression 20.85%.
Excluding quality-flagged week 34 from training pairs and target/lookback
windows left 31 common targets: WAPE was 16.36%, 18.08% and 22.34%,
respectively. On the 30 target weeks common to all sensitivities, regression
WAPE changed from 21.94% to 19.91% when the retrospectively identified week 1
outlier was omitted from training; the four-week mean remained at 16.30%.
These are development comparisons, not evidence that the regression is ready
for use. Week 1 remains in the source, and the normal run retains it.

The optional multi-model comparison uses at least 20 complete four-lag
training rows and a common rolling set of targets. On `DEV-7` weeks 25-45
(21 targets), WAPE was 14.10% for previous week, 14.52% for the four-week
mean, 16.10% for linear regression, 13.76% for ARIMA(1,1,0), and 18.01% for
gradient boosting. Excluding week 34 from training and target/lookback
windows left 16 targets: previous week led at 12.92% and ARIMA scored 13.35%.
This sensitivity and the short evaluation period preclude choosing a model
from these results. The longer training minimum means these scores do not use
the same weeks as the earlier 36-target regression experiment.

The multi-year development run on `DEV-9` independently verified 307 completed
weeks across SOI 2021-2026. On 272 common target weeks, WAPE was 21.52% for
previous week, 21.06% for the four-week mean, 20.60% for linear regression,
20.16% for ARIMA, and 20.42% for gradient boosting. Omitting quality-flagged
weeks from training and target/lookback windows left 267 common targets; ARIMA
remained lowest at 20.27%. The annual report shows the ranking varies by
year. Per-year IQR exclusions are retrospective sensitivities, not a decision
to remove shutdown-related observations. A larger development history is
useful, but coverage and source values still need checking and the run is not
an untouched holdout. The business reports that the separate received-date
field was introduced in 2022; it is not the intake-period measure.

Treat the inspected 2026 weeks as development data. Use prospective forecasts
for an untouched check before recommending a default in AI Tools. No further
extract is needed for the development comparison; this does not establish
historical as-of accuracy or annual seasonality.

### Seasonal forecasts and known shutdowns

The initial recursive December forecasts prompted a challenge: the forecasts
looked too flat, and known shutdowns should be visible before the forecast
period. Non-seasonal ARIMA and recursive lag models can converge towards a
stable level; changing hyperparameters alone does not provide missing calendar
information. Flatness is not itself proof of a modelling error.

The tuning experiment now tests cyclical financial-year features separately
from raw financial-week number and lag-only boosting. A fixed-default recursive
comparison around past Decembers checks those feature sets on common available
targets, rather than relying only on July-November one-week scores. Unavailable
year-end actuals remain missing, not presumed shutdown zeroes.

The user requested general planned shutdowns and customer promotions rather
than a Christmas-only assumption. A shared, versioned business-event calendar
supports company-wide, customer, Planning-group and Epicor-group scopes.
Optional experimental event signals are tested alongside the event-free
seasonal company-wide model, rather than automatically reducing forecasts.
Counts and overlapping days are distinct by type and scope; they do not
assign a measured customer impact. Current group membership is not treated as
historical membership. The user confirmed that order entry stops or reduces
during shutdown, but historical dates remain unverified.

Calendar inputs are copied into each run and the historical comparison is
explicitly hindsight-informed, not evidence that the information was known at
past cutoffs. The known-from field is user-entered, not independently verified.
Missing entries do not establish no events occurred. No event-aware results
should be treated as independently validated event effects without reviewed
historical coverage. The separate customer-level comparison below is event-free;
scoped calendar indicators do not themselves create customer forecasts.

### Moving beyond the fixed December experiment

The user challenged the limited scoring period and lack of user-level tuning
controls. Training already used earlier usable observations from 2021 onwards,
but July-November evaluation alone could not establish seasonal or shutdown
performance. A lower WAPE over 21 targets is not evidence of improvement over
a different 273-target historical comparison.

The configurable rolling workflow now defaults to 2021 onwards as training
history, 2023 onwards as tuning origins and evaluation from 2024 through the
latest completed extract week. Parameters are chosen before each evaluation
calendar year using earlier complete forecast blocks; models refit on
strictly earlier actuals at each origin. This separates parameter selection
from the later fold without claiming that previously examined years are an
untouched holdout. Users can change history windows, dates, horizons,
retraining intervals, models/features, candidate grids, selection metric and
fit budget. Fixed-run evidence is retained, not overwritten.

A same-financial-week-last-year baseline, common target eligibility, yearly
scores, lead-time scores and recorded-shutdown breakdowns test whether added
complexity helps where intended. Scope and historical coverage remain
limitations: recorded shutdown overlap is not proof of company-wide closure.
Missing seasonal-baseline observations can exclude additional targets; all
exclusions and overlapping forecast-pair counts are visible. Broader
configuration is a means to test hypotheses, not a reason to repeatedly tune
against the same results and call them independent evidence.

### Investigating structural demand changes

Business context suggested both a sustained customer
demand transfer and a temporary customer increase followed by an exit.
These are hypotheses about changing demand regimes, distinct from recurring
seasonality. Customer-specific identities, dates and commercial details stay
in approved local application records rather than public examples.

A descriptive review now compares selected captured customer-ID sets with
the remaining business, using user-supplied change boundaries. It separates
observed GBP changes from claims about units, causality or historical group
membership. Boundary weeks and incomplete observations are visible rather
than forced into before/after averages. A companion shutdown panel explains
whether missing source rows, unusable actuals or prior-lag requirements limit
the available evaluation sample.

Use this evidence to decide whether to test customer-level/group-level
forecasts, recent-history windows or explicit regime features. No such model
change is implied by displaying a before/after difference. Holiday calendars
are a separate candidate input and cannot substitute for proving source
coverage or validating genuine zero-intake weeks.

### Testing customer-level forecasts without future selection

Customer concentration in EDA motivated comparing five customer streams plus
the remaining business against the company-wide method.

The optional rolling comparison keeps net GBP and identical origins, horizons
and eligible targets. To avoid selecting a customer architecture with future
information, identities are ranked only before the first scheduled tuning
origin and frozen thereafter. Merely ranking before an evaluation year would
still use later information relative to earlier tuning origins. Freezing
earlier avoids that issue but can miss today's largest accounts; new entrants
remain in the remainder. Saved historical concentration must be checked
against the EDA measure/period rather than assuming an approximate share.

Per-stream previous-week, mean and seasonal benchmarks expose where errors
occur. Their sums reproduce the corresponding company baselines by
additivity, so they cannot themselves demonstrate an aggregate improvement.
A bounded, event-free boosting comparison provides a genuinely different
sum: each stream selects parameters from the same grid on earlier MAE.
MAE avoids undefined WAPE during all-zero customer periods; the aggregate
still reports pooled WAPE, MAE and bias, including year and lead breakdowns.
Candidate and component failures are explicit, not silently replaced or
scored from a partial set of streams.

This is a test of architecture, not a claim that more models must help.
Reconciled contributions retain unattributed value, distinguish observed
zero contribution from missing company history, and do not establish source
completeness. Historical Planning memberships, known exits/transfers and
bank-holiday effects remain separate hypotheses. Repeatedly reviewed years
remain development evidence; prospective issue-time evaluation and evidence
of operational benefit are still required.

### Consolidation checkpoint: 3 December 2026

The current implementation covers weekly net-GBP intake experiments: seasonal
benchmarks, configurable rolling tuning, a versioned business-event calendar,
customer-change/coverage review and an optional summed customer-model comparison.
Order-count/quantity forecasts and intake-to-output conversion remain later work.
No model has been selected for operational planning.

Run 10 completed on the same 138 origin-target pairs as Run 9. Its lag-only
customer-model sum achieved 19.76% WAPE, compared with 20.87% for company-wide
lag-only boosting, 19.53% for the seasonal baseline and 19.13% for company-wide
seasonal boosting. Segmentation improved its matching lag-only comparator,
but did not establish a new overall winner. Its 2026 WAPE was 22.85%.

The customer identities were frozen from usable 2021-2022 history, before
tuning. This avoids future-informed selection but leaves more recent major
customers within the remainder, limiting what the experiment says about
recent structural changes. Adaptive ranking and additional holiday/regime
features are not implemented or approved as the next step.

Further feature development is paused at this checkpoint. The priority is to
review the existing workflow against the original planning purpose, agree the
decision horizon and measurable acceptance criteria, and consolidate the
evidence and unresolved source-coverage questions before selecting further work.
Technical documentation records project questions, decisions and findings in
one narrative, retaining genuine limitations without repeated authorship labels.

### Cleaner workflow and comparable total architectures

The next review challenged the increasing number of controls and asked whether
the previous-week signal should be the starting point. Its apparent strength
across development comparisons is a hypothesis to test by season and lead,
not proof that it wins at twelve weeks or for every customer.

The normal experiment path now foregrounds that hypothesis: one-lag linear
regression and boosting, with an otherwise equivalent one-lag seasonal boosting
variant, against repeat-last-week, four-week-mean and seasonal-naive benchmarks.
Four-lag and other existing model/event variants remain in Advanced. All methods
retain the same common eligibility; even lag-one models require the shared
four-consecutive-week history used to make comparisons fair. Later forecast
lags are recursive predictions.

Company-wide models can now be compared with summed customer-level and/or
captured Epicor customer-group models. These are alternative architectures for
the same company total, unlike the optional selected-target filters. Customer
and group identities are frozen from usable history before the first tuning
origin. Every captured group is a separate stream; customer models default to
the top 10 prior-known customers, and a remainder includes other, new, missing
and conflicting attribution. Older top-five runs remain reproducible.
Group labels are not verified historical memberships. Component models are
event-free and share a selected model family/grid, tuned per stream on earlier
MAE; aggregate actuals, targets and additive baseline sums must reconcile.

A feasibility check on the 1 December 2026 extract (308 weeks, 305 usable)
showed why modelling every customer is the wrong default. There are 678
prior-known customers; separate tuned models for all of them need about 120,000
fits. Value is long-tailed: the top 10 customers hold 33% and the top 20 hold
46%, and several top-20 customers have no orders in 20–70% of weeks. Twenty
captured groups need about 4,150 fits. Seven groups (IND, CEN, HA, JL, SE, DFS,
IRE) carry almost all value with 0–4% zero weeks; the rest are intermittent.
The company series itself carries limited signal. Its coefficient of variation
is 0.36, and its autocorrelation is 0.54 at lag 1, 0.22 at lag 4 and 0.38 at
lag 52. Simple weekly benchmarks score 23–27% WAPE, while same-period-last-year
on four-week totals scores 19%. This suggests that a 12-week planning horizon
may be better served by forecasting four-week totals, and that a single pooled
model across groups is a better test of customer-mix information than hundreds
of separate models.

Winter, spring, summer and autumn are default scoring slices, with custom
periods retained. Period-by-lead scores and charts distinguish a useful lag-one
signal from a short-horizon result that degrades later. Headlines can identify
a benchmark as the winner and show both lag-one and seasonal reference gaps.
Default variants, diagnostics, source provenance and detailed settings remain
available but no longer dominate the normal workflow.

This changes the experiment workflow, not the evidential status of existing
results. No additional model is approved for operational use. The current
target remains weekly net GBP, not quantities or production workload, and
prospective evaluation and independently reviewed historical coverage remain
necessary.

### Architecture and refit sensitivity experiments: 3 December 2026

Runs 14–19 used extract 12, captured 1 December 2026, with the same
2024–2026 evaluation period, 12-week forecast horizon and four-week refit
cadence for the architecture sweep (runs 14–17). The three company-wide
learned models, the same-week-last-year, four-week-mean and previous-week
benchmarks, the candidate grid and seasonal review periods were held fixed.
Each architecture was evaluated on the same 400 origin-target pairs.

| Run | Summed architecture | Preflight fit upper bound | Summed-model WAPE |
|---|---|---:|---:|
| 14 | Top 10 customers plus remainder | 2,569 | 25.41% |
| 15 | Top 20 customers plus remainder | 4,329 | 25.01% |
| 16 | All captured customer groups plus remainder | 4,153 | 25.59% |
| 17 | Top 10 customers and all groups | 6,089 | 25.41% customers; 25.59% groups |

The seasonal-naive benchmark scored 19.80% WAPE in each architecture run;
company-wide seasonal boosting scored 23.54%. Increasing from 10 to 20
customer streams improved the summed customer score by only 0.40 percentage
points while raising the fit upper bound by about 68%. Adding group streams to
the top-10 architecture did not improve either summed score. None of the
summed architectures beat the seasonal-naive benchmark. The largest shortfall
was in the recurring winter slice: summed customer/group WAPE ranged from
34.93% to 37.89%, versus 21.86% for the seasonal-naive benchmark. Group and
customer outputs may still be useful as an allocation view, but this evidence
does not support them as more accurate company-total forecasters.

Run 18 tested a four-week forecast horizon for weekly targets; it did not
aggregate four weeks into a single target. On its 138 pairs, group-sum WAPE was
21.76%, compared with 19.53% for seasonal-naive and 19.20% for company-wide
one-lag seasonal boosting. The shorter horizon therefore does not make the
group sum the best weekly model, although lead-specific scores should guide
whether a short horizon is useful for a particular decision.

Run 19 changed only the group-model refit interval to eight weeks. The
preflight fit upper bound fell from 4,153 to 2,121. On the 193 common
origin-target pairs shared with the four-week-refit group run, group-sum WAPE
was 25.35% with four-week refits and 25.37% with eight-week refits. The
seasonal-naive score was 20.29% on those same pairs. This is a useful
computational saving without a measured accuracy change for the group sum;
it does not make the summed model competitive with the benchmark.

These are retrospective development comparisons from one captured extract,
not untouched holdout or prospective evidence. WAPE values from runs with
different horizons or refit schedules must not be compared without aligning
their origin-target pairs. Four-week aggregate targets, a single pooled model
across customer groups and forecast intervals were not implemented or tested
in this series. They remain separate modelling questions, not conclusions
from the runs above.

### Planning scorecard, growth and combined forecasts: 4 December 2026

**Question.** Earlier runs ranked methods on weekly WAPE alone, and no learned
model beat same-week-last-year. Two questions followed. Was weekly WAPE the
right planning measure? Could the business's expected growth (8–10% for 2027,
about £16.5m to £18m, or 9.1%) be used in the forecast?

**Is there year-on-year growth in the history?** Yes, but it is not steady.
Annual net order intake on extract 12 was £16.08m (2021), £13.96m (2022),
£12.85m (2023), £12.66m (2024) and £13.73m (2025, +8.4%). The first 47 weeks
of 2026 total £14.68m, about £312k a week against £269k in 2025 (about +16%).
Trailing 26-week growth ranged from about −28% (early 2023) to +15% (2025/26).
A model trained on the whole history therefore sees three years of decline
followed by recovery, not one growth rate. Order intake is not the same
measure as invoiced sales, so the plan's percentage, not its £ values, is the
comparison.

**What was built.**

- **Scorecard:** weekly WAPE, 4-week-total WAPE (complete lead blocks 1–4,
  5–8 and 9–12 from each origin), skill versus same-week-last-year
  (`1 − WAPE / benchmark WAPE`) and bias as a percentage of typical weekly
  intake. WAPE and MAE rank methods identically on the same pairs, so MAE is
  kept as the £ size of a typical weekly error rather than as a second
  ranking.
- **Last year + recent growth:** same financial week last year × the ratio of
  the latest 13, 26 or 52 weeks to the same weeks a year earlier. It uses only
  weeks before the forecast origin and is bounded at 0.5–2.0.
- **Combined forecast:** a 0/25/50/75/100% blend of the growth-adjusted
  benchmark with the learned model that scored best on tuning blocks.
- **Selection on earlier blocks:** the growth window and the blend weight are
  chosen on earlier tuning blocks only, never on evaluation actuals.
- **No fit-budget cost:** neither method needs model fits.
- **Planned growth scenario:** an optional `last year × (1 + plan)` future
  forecast. It is never scored because no historical plans were recorded.
- **80% ranges:** taken from the 10th–90th percentile of each method's
  errors at the same lead, using only target weeks before each forecast
  origin. The hit rate tests whether the ranges are honest.
- **Error-pattern screens:** correlation of errors carried over between
  forecast origins, within one forecast and with the same week last year;
  monthly bias; and bias in England and Wales bank-holiday weeks. They use
  `|r| > 2/√n` and a unique-week standard error as screening thresholds, not
  formal tests.

**Runs.**
- **Run 20 (Series C1):** repeated run 13's company settings: three one-lag
  learned models, a 12-week horizon, refits every 4 weeks, WAPE selection,
  2024–2026 evaluation and planned growth of 9.1%.
- **Run 21 (Series C2):** added the Epicor-group summed total.

Shared company methods produced identical results in both runs on the same
400 origin-target pairs.

| Method | Weekly WAPE | 4-week WAPE | Skill vs last year | Bias % | 80% range hit |
|---|---:|---:|---:|---:|---:|
| Combined (50% growth-adjusted last year + 50% seasonal one-lag boosting) | 18.4% | 13.5% | +6.9% | −2.1% | 73% |
| Same financial week last year | 19.8% | 12.6% | 0 | −6.4% | 75% |
| Last year + recent growth (26 weeks) | 19.8% | 11.5% | −0.1% | −1.7% | 70% |
| Seasonal one-lag boosting | 23.5% | 19.5% | −18.9% | −2.5% | 72% |
| Linear regression | 24.7% | 20.1% | −24.7% | −0.8% | 73% |
| Epicor-group sum (run 21) | 25.6% | 21.0% | −29.3% | +2.5% | 73% |

Range hit rates are based on the 270 pairs with at least 10 earlier errors.

**Findings.**

1. **The combined forecast is the first method to beat the benchmark.** It
   beats same-week-last-year on weekly error (18.4% vs 19.8%). Tuning chose
   the same 50/50 blend and the same 26-week growth window in every evaluation
   year (2024, 2025 and 2026). That stability matters more than the size of
   the gain.
2. **Planning totals.** On 4-week totals, growth-adjusted last year is best
   (11.5% vs 12.6%) and removes most of the benchmark's under-forecasting
   bias (−1.7% vs −6.4%). The learned models' weekly errors do not cancel over
   four weeks as much as the benchmarks' do.
3. **Weekly vs 4-week measure.** Which method is best depends on the measure.
   Weekly WAPE suits operational weekly loading; 4-week WAPE suits capacity
   and S&OP totals. The scorecard now shows both rather than choosing one.
4. **The 80% ranges are slightly narrow.** They contained 70–77% of actuals,
   so they should be read as indicative. A typical range is about ±£70k a week.
5. **Errors still contain pattern.** All methods show carried-over and
   within-forecast error correlation (about 0.2–0.4). This means sustained
   runs of over- or under-forecasting, consistent with level shifts that no
   method anticipates.
   - **Bank holidays:** same-week-last-year under-forecasts these weeks by
     about £33k on average; growth adjustment and blending reduce that.
   - **Months:** the combined forecast still under-forecasts January by about
     £99k and October by about £46k.
   - These are the next candidate features, not proven effects.
6. **Growth vs the plan.** Recent 26-week growth is +17.8%, about twice the
   9.1% plan. On the next 12 weeks (30 Nov 2026 onward, 11 weeks with a
   comparable week last year):
   - growth-adjusted last year implies +17.8%;
   - the plan scenario is +9.1%;
   - the combined forecast implies −3.5%;
   - the learned models imply −18% to −25%.

   The learned-model gap is concentrated in the week of 4 January 2027: last
   year it was £716k, but the learned models forecast about £270k–£306k. The
   one-lag models do not reproduce the January order spike. This explains
   their winter weakness in runs 14–17 and is the most specific improvement
   target found so far.

**Decision.** Investigate. Treat the combined forecast as the current weekly
candidate and growth-adjusted last year as the 4-week planning candidate.
Report both against the plan scenario rather than replacing the plan.

**Next steps.**

- Add a year-start (January spike) indicator to the seasonal one-lag model
  and rerun C1 to see whether the combined forecast's January bias falls.
- Recheck range calibration once more evaluation weeks exist.

**Limitations.** These remain retrospective development comparisons on one
captured extract. The blend and growth window were selected on tuning blocks,
but the set of candidate methods was designed after seeing runs 14–19, so
the gain should be confirmed on later weeks before it is relied on.

## Year-start signal: run 22 (Series C3)

**Question.** Does a January spike signal reduce the learned model's winter
error and the combined forecast's January under-forecast found in C1?

**Data evidence (extract 12).** Financial week 1 ran at 1.3–3.2× the median
week (median about £259k; week 1 £327k–£827k). Weeks 2–4 ran at about 1.3×.
The last one or two weeks of the year are near zero because of the recorded
Christmas shutdown.

**What was built.** A fourth default learned model, *gradient boosting
(previous week + seasonal cycle + year start)*. It adds three flags to the
seasonal one-lag model: week 1, weeks 2–4, and the final two weeks of the
financial year (so 53-week years are covered). The original seasonal model is
unchanged and remains the comparator. Run 22 repeats run 20 (C1, company
only) with this model added.

| Method | Weekly WAPE | 4-week WAPE | Skill vs last year | Bias % | 80% range hit |
|---|---:|---:|---:|---:|---:|
| Combined (growth-adjusted last year + year-start model) | 17.3% | 12.8% | +12.8% | −1.7% | 71% |
| Same financial week last year | 19.8% | 12.6% | 0 | −6.4% | 75% |
| Last year + recent growth (26 weeks) | 19.8% | 11.5% | −0.1% | −1.7% | 70% |
| Year-start one-lag boosting | 20.0% | 15.9% | −1.1% | −3.3% | – |
| Seasonal one-lag boosting (C1 partner) | 23.5% | 19.5% | −18.9% | −2.5% | 72% |

**Findings.**

1. **The learned model improves by 3.5 points** (23.5% → 20.0%) and is now
   close to the benchmark. Winter WAPE falls from 32.7% to 25.1%. December
   over-forecasting is no longer flagged (+£34k, previously +£46k), and
   carried-over error correlation falls to 0.13.
2. **The combined forecast improves** from 18.4% to 17.3% (skill +6.9% →
   +12.8%). Tuning picked the year-start model as the partner, with a growth
   weight of 0.25 in 2024 and 0.5 in 2025 and 2026 and a 26-week window. Winter
   WAPE is 18.6% (benchmark 21.9%).
3. **The week-1 spike itself is still missed.** On week-1 targets the learned
   model's WAPE moves only from 58.7% to 56.3% (mean error −£392k), against
   29.8% for last year and 33.9% for the combined forecast. The combined
   forecast's January under-forecast falls from −£99k to −£79k but is still
   flagged.
4. **Why: the data, not the settings.**
   - The shutdown weeks before week 1 have no recorded orders and are kept as
     unavailable rather than zero, so no week-1 forecast starts from the week
     immediately before it. Week 1 is only forecast from earlier origins,
     recursively at longer leads.
   - At the December 2025 origin there were only three week-1 training
     examples (2022–2024, £327k–£380k). The 2025 and 2026 spikes are about
     twice as large.
   - Changing leaf size (1 or 3) or tree count (100 or 300) still forecast
     only £307k–£339k for 5 January 2026.
   - Methods based on last year capture the larger recent spikes; a learned
     model cannot from three or four examples.
5. **Outlook (next 12 weeks).** For the week of 4 January 2027:

   | Method | Forecast |
   |---|---:|
   | Year-start model | £312k |
   | Combined | £578k |
   | Same week last year | £716k |
   | Plan (+9.1%) | £782k |
   | Growth-adjusted last year | £844k |

   Implied 12-week growth against last year is +0.6% for the combined forecast
   (previously −3.5%), against −16.5% for the year-start model, +9.1% for the
   plan and +17.8% for growth-adjusted last year.

**Decision.** Investigate. Keep the year-start model in the defaults and as
the combined forecast's learned partner. Continue to report growth-adjusted
last year for 4-week planning totals and the plan scenario alongside both.

**Limitations.** The flags were chosen after seeing the January spike, so the
gain is post hoc and must be confirmed on later weeks. All results are
retrospective comparisons on one captured extract.

**Next options.**

- Add *same week last year* as a learned-model input so the model can scale
  the spike from the latest year rather than learning it from a few examples.
- Use a direct week-1 forecast from the last pre-shutdown origin.
- Confirm historical shutdown dates and, if order entry was closed, treat
  those weeks as true zeros. This is a data decision, not a modelling
  shortcut.

## Christmas backlog and the Loaf sale: runs 23–25 (Series C4)

**Business context.** C3 left the week-1 spike largely unexplained. Two
operational facts account for it:

- The order processing team does not work over Christmas, so the shutdown
  weeks have no order entry and demand builds up into week 1.
- Loaf (customer 5000), a large customer, has run a sale from mid-December to
  the end of January since 2024/25, and it drives much of the spike.

**Data evidence (extract 12).**

| Week 1 | Total | Loaf | Loaf share | Rest of business | Christmas weeks with no orders |
|---|---:|---:|---:|---:|---:|
| Jan 2024 | £380k | £61k | 16% | £319k | 0 (week 52 £3k) |
| Jan 2025 | £827k | £273k | 33% | £554k | 2 |
| Jan 2026 | £716k | £256k | 36% | £460k | 1 |

In 2021–2023, orders were still entered in week 52 (£186k, £97k, then £3k).
From Christmas 2024, order entry stopped completely and week 1 doubled. Loaf's
share stays at about 30% throughout January, and its December 2025 orders
rise from week 50 (15 December), which matches the sale start. The two causes
are confounded: both began in the same year, so this history cannot separate
the backlog effect from the sale effect.

**What was built.**

- **Shutdown weeks as zero.** A tuning setting, on by default for new runs.
  Completed weeks with no releases that overlap a recorded company-wide
  shutdown are recorded as £0 rather than unavailable. This applies to
  23 and 30 December 2024 and 29 December 2025. It makes the week before
  week 1 a usable origin and lets Christmas weeks be scored. Weeks with any
  release or exception are unchanged. Customer and group series accept these
  zeros.
- **Past Loaf sales recorded.** The 2024/25 and 2025/26 Loaf sales were
  added to the business-event calendar (customer scope, 16 December – 31
  January, matching the recorded 2026/27 entry). The dates are approximate
  ("mid-December to end of January") and should be corrected if exact dates
  are known.

**Run 23 (C4a): C3 plus shutdown weeks as zero.** It covers 441 pairs (C3:
400). Comparisons below use the pairs shared with C3 or the January targets.

| Method | Shared-pair WAPE (C3 → C4a) | January WAPE (C3 → C4a) | 5 Jan 2026 forecast, 2 weeks ahead (actual £716k) |
|---|---:|---:|---:|
| Combined | 17.3% → 17.4% | 18.9% → 20.0% | £626k |
| Same week last year | 19.8% → 19.8% | 17.9% → 18.9% | £827k |
| Last year + recent growth | 19.8% → 19.8% | 22.2% → 22.7% | £889k |
| Year-start model | 20.0% → 20.2% | 30.1% → 26.3% | £362k |
| Seasonal one-lag boosting | 23.5% → 23.3% | 40.4% → 34.0% | £402k |

- The change is neutral on shared pairs. It helps the learned models in
  January: the year-start model's week-1 WAPE falls from 56.3% to 51.7%.
- January WAPE for last-year methods rises slightly because a new, hard
  week-1 pair is now scored.
- Christmas-week forecasts are now correctly near zero for the last-year
  methods (previously missing).

**Run 24 (rejected).** Business events scored from 1 January 2026. The first
scored origin was 26 January, so the spike was never tested. It was rerun as
run 25.

**Run 25 (C4b): Loaf sale and shutdowns as event inputs.** Shutdown weeks are
zero. The event model is scored from 1 December 2025 to the end of the
history (144 pairs). Earlier periods cannot be scored because no earlier sale
exists to learn from.

| Method | WAPE | Winter (Dec 2025–Feb 2026) | 5 Jan 2026 forecast |
|---|---:|---:|---:|
| Combined | 15.1% | 12.4% | £626k–£659k |
| Last year + recent growth | 16.5% | 12.7% | £889k–£892k |
| Same week last year | 17.9% | 12.0% | £827k |
| Year-start model | 19.7% | 21.6% | £362k–£426k |
| Business-event model (Loaf + shutdowns) | 23.4% | 30.2% | £340k–£368k |
| Seasonal boosting (event-free comparator) | 23.8% | 36.0% | £312k–£333k |

**Findings.**

1. **Zero is the right representation of shutdown weeks.** This is a
   business-confirmed fact, not a modelling shortcut. It gives a forecast
   origin directly before week 1 and makes Christmas forecasts usable.
   Accuracy elsewhere is unchanged.
2. **A promotion input cannot be learned from one example.** At the
   December 2025 origin, the training data held one previous Loaf sale. The
   event model beats its event-free comparator (23.4% vs 23.8%; winter 30.2%
   vs 36.0%) but not the simpler year-start model or the last-year methods.
3. **Last-year methods already carry the Loaf effect** because the sale has
   repeated every year since 2024/25 and is recorded again for 2026/27. They
   are the most accurate over the winter (12–13% WAPE), and the combined
   forecast remains the best overall.
4. **Next-year week 1 (4 January 2027).**

   | Method | Forecast |
   |---|---:|
   | Year-start model | £353k |
   | Business-event model | £468k |
   | Combined | £598k |
   | Same week last year | £716k |
   | Plan (+9.1%) | £782k |
   | Last year + recent growth | £844k |

   The learned models remain well below last year.

**Decision.** Keep shutdown-as-zero. Investigate business events: retain
the Loaf sale in the calendar and re-test the event model after the 2026/27
sale is observed. For the January planning period, rely on last-year-based
methods and the combined forecast, not the learned models alone.

**Limitations.** The backlog and sale effects began in the same year and
cannot be separated with this history. Only one January (2026) can be scored
with a prior sale available. The event dates for past sales are approximate.

**Next options.**

- Forecast Loaf separately from the rest of the business: a sale-aware
  last-year forecast for Loaf plus a model for the remainder. This keeps the
  promotion effect out of the base demand.
- Add backlog size (the number of closed order-entry weeks before week 1) as
  an explicit week-1 input once more years exist.

## Forecasting Loaf separately: runs 26–27 (Series C5)

**Question.** Loaf (customer 5000, about 11% of usable history) drives about
a third of week-1 intake through its December–January sale. If Loaf is
forecast from its own same week last year, so the sale carries forward, and
the rest of the business is forecast separately, does the total forecast
improve?

**Method.** This adds a configurable **split** method ("Forecast these
customers separately"):

- **Loaf part:** Loaf's own same financial week last year. The method can
  also scale it by Loaf's 13-, 26- or 52-week growth.
- **Rest of the business:** its own growth-adjusted last year, blended with
  the company-selected learned model refitted on rest-of-business history.
- **Selection:** each part's growth window and blend weight are chosen on
  earlier tuning blocks (MAE).
- **Scoring:** the summed total is scored against the same company targets
  as every other method.

The runs use the C4 settings. C5a matches run 23 (full 2024–2026
evaluation); C5b matches run 25 (scored from December 2025).

**Results.** The latest selection used plain last year for Loaf. The rest of
the business used a 50/50 mix of its 26-week growth-adjusted last year and
the year-start model.

| WAPE (bias) | Split | Combined | Last year | Year-start model |
|---|---:|---:|---:|---:|
| C5a all weeks (441 pairs) | 19.4% | **17.7%** | 19.8% | 20.5% |
| C5a January | **19.0%** | 20.0% | 18.9% | 26.3% |
| C5a week 1 (7 pairs) | 32.9% (−21%) | 35.6% (−36%) | 33.8% | 51.7% |
| C5b all weeks (144 pairs) | 16.8% | **15.1%** | 17.9% | 19.7% |
| C5b winter | 12.1% | 12.4% | **12.0%** | 21.6% |
| C5b week 1 2026 (2 pairs) | **4.0%** | 10.4% | 15.4% | 45.0% |

In C5b, the forecast for 5 January 2026 made on 29 December was £744k, against
an actual £716k. Combined forecast £626k, the year-start model £362k and the
event model £340k. In C5a, week 1 2025 is still under-forecast by every
method because Loaf's first sale was not in the 2024 history.

**4 January 2027 forecasts.**

| Method | Forecast |
|---|---:|
| Year-start model | £353k |
| Combined | £598k |
| Split | £658k |
| Same week last year | £716k |
| Plan (+9.1%) | £782k |

**Findings.**

1. **Separating Loaf fixes the week-1 spike once a prior sale exists.**
   Week-1 error fell from 10% to 4% in 2026, and the split is the best
   method in January.
2. **Across the whole year the split is worse.** Loaf's own last year is a
   noisy guide outside its sale, so the split loses about 1.7 points of WAPE
   against the combined forecast.
3. The learned models alone still cannot represent a once-a-year sale from
   one or two examples. A last-year rule for the customer that runs the sale
   is the practical answer.

**Decision.** Investigate. Keep the combined forecast as the headline. Use
the split as the sale-season view for December–January planning.

**Limitations.** Only one scored winter (2026) has a prior Loaf sale in
history. The week-1 result rests on 2 forecast pairs.

**Next options.**

- Apply the split only within the recorded sale window (Loaf split from mid
  December to the end of January, combined elsewhere).
- Re-test the split and the event model after the 2026/27 sale has been
  observed.

## Project 1 completion review: 7 December 2026

This section reviews each planned delivery stage before forecasts are issued
for monitoring. Each stage records what is complete, what remains and the
decision taken. The decisions below were made pragmatically to start the
first prospective cohort. They may be revisited only before the cohort's
first issue, never after results are seen; a later change needs a new,
separately named cohort.

### Stage 1: business definition for the first cohort

| Item | Decision |
| --- | --- |
| Users and decision | The Planning team, for weekly capacity and resourcing and the S&OP review |
| Target | Weekly net GBP intake for the whole company: nonvoid VA05 release value by Epicor order date, in Monday-start financial weeks |
| Order count and `Release Qty` | Not in the first cohort. Project 1 phase 1 closes on GBP; count and quantity forecasts become Project 1 phase 2, started once the GBP cohort is running |
| Groups | Company total only. Customer-group reporting is a later extension |
| Cadence | Every Monday: capture that morning's extract, run the frozen settings on it, then issue both methods from that run |
| Issued weeks | The run's 12 outlook weeks begin with the partial capture week, which is not issued. The 11 later weeks are issued, at leads of 7 to 77 days |
| Scored leads | **7 days** (the following week) is the primary lead for the paired test. **28 and 77 days** are reported descriptively. Every lead is scored separately, never pooled |
| Cohort name | `P1-GBP-weekly-v1` |
| Methods | `Combined` against the `same-week-last-year` benchmark only (Series C5) |
| Shutdown weeks | A week with no releases inside a recorded company-wide shutdown event is a zero actual, as in the experiments. It counts in GBP error, MAE, WAPE error and bias but is outside the 10% denominator. Issued values for shutdown weeks are the model output unchanged, as in the retrospective scores |
| Accuracy objective | Absolute error no greater than 10% of the actual, for each nonzero-actual week |
| Acceptance of the 10% objective | At the 7-day lead, at least **35%** of nonzero-actual weeks within 10%, and no fewer such weeks than the benchmark |
| Over- versus under-forecasting | Treated as equally costly: errors are scored symmetrically (MAE, WAPE). Guardrail: Combined's absolute bias must be no greater than the benchmark's. Weeks over and under by more than 10% are reported separately |

**Evidence for the accuracy threshold.** Run 26 (C5a, `DEV-12`) gives the
retrospective rate of weekly forecasts within a band of the actual, on
nonzero-actual targets from rolling origins every four weeks:

| Method | Within 5% | Within 10% | Within 20% | 4-week totals within 10% |
| --- | ---: | ---: | ---: | ---: |
| Combined | 22% | 40% | 65% | 18 of 37 (49%) |
| Same week last year | 19% | 33% | 59% | 20 of 37 (54%) |
| Last year + recent growth | 18% | 33% | 63% | 20 of 37 (54%) |

A run's first saved lead is the partial capture week, so a live lead of 7, 28
or 77 days corresponds to saved leads 2, 5 and 12:

| Live lead | Combined within 10% | Same week last year within 10% |
| --- | ---: | ---: |
| 7 days | 14 of 38 (36.8%) | 13 of 38 (34.2%) |
| 28 days | 13 of 35 (37.1%) | 7 of 35 (20.0%) |
| 77 days | 13 of 35 (37.1%) | 14 of 35 (40.0%) |

Across all leads, Combined missed by more than 10% in 135 weeks over and 127
under, which is balanced. The benchmark missed in 110 weeks over and 181
under, which shows a persistent under-forecast. Weekly intake is volatile: no
evaluated method placed most weeks within 10%, so a requirement that most
weeks fall within 10% is not supported by the evidence. The 35% floor sits
just below the matching retrospective rate (36.8%). It is a no-deterioration
check, not an ambition. These are repeatedly examined development results,
so the prospective rate may be lower.

### Stage 2: reliable history

`DEV-12` was captured on 1 December 2026 and covers orders from 1 January 2021
to 1 December 2026: 246,929 rows, SHA-256 `332d8e2ec1?`.

| Financial year | Weeks | Usable | No releases | Partial |
| --- | ---: | ---: | ---: | ---: |
| 2021 | 52 | 52 | 0 | 0 |
| 2022 | 52 | 52 | 0 | 0 |
| 2023 | 52 | 52 | 0 | 0 |
| 2024 | 53 | 51 | 2 | 0 |
| 2025 | 52 | 51 | 1 | 0 |
| 2026 (to capture) | 48 | 47 | 0 | 1 |

There are no week-level quality exceptions. The three weeks with no releases
(23 and 30 December 2024 and 29 December 2025) are exactly the recorded
Christmas shutdown weeks, which the frozen settings score as zero intake.

**Decision.** The history is reliable enough for a shadow cohort on the
documented nonvoid VA05 GBP basis. The 2.06% residual against copied nonvoid
VA05 in the SOI worksheet is a reconciliation difference, not an error rate;
published SOI also includes Shop and reporting adjustments. Further Finance
review is recommended reference validation, not an agreed additional sign-off
gate or an application restriction on issuing and monitoring. Operational
adoption is a separate business decision; the earlier wording overstated a
recommendation as a prerequisite.

### Stages 3 and 4: demand features and benchmarks

The target, features and benchmark are frozen with the run settings below.
The learned candidates use the previous week (lag 1), the same week last year,
and the year-start signal (Series C3). The Christmas shutdown is filled as
zero intake. Loaf (customer 5000) is split out only for the separate split
view, which is not issued. `Combined` blends last year adjusted for recent
growth with the learned model that scored best in earlier tuning. Each run
re-selects the weight, partner and growth window on tuning data only; in run
26 this was an equal weight with `gradient_boosting_lag1_year_start` and a
26-week growth window. The 9.1% planned growth is reported as a separate
scenario and does not feed `Combined`. The benchmark is the same
financial week last year (19.8% WAPE in run 26). No event features are used
(`event_types` is empty).

**Decision.** EDA and benchmarking are complete for phase 1. New features,
group forecasts and the Loaf split belong to later, separately named cohorts.

### Stage 5: frozen model and weekly retraining

The cohort uses run 26's settings exactly, except for the evaluation end,
run name and question. These are held in `app/forecasting/forecast_cohort.py`
(`FROZEN_SETTINGS`):

- training from 4 January 2021, tuning from 2 January 2023, evaluation from
  1 January 2024, expanding window, 12-week horizon, retraining every 4 weeks;
- WAPE selection over regression and three gradient-boosting variants,
  with the run 26 search grid and fit budget of 10,000;
- company scope, no aggregation levels or customer limit, 9.1% planned
  growth, shutdown weeks as zero, Loaf split view, four seasonal review periods.

**Retraining policy.** Each Monday the frozen settings are refitted on that
morning's extract, with the evaluation ending on the Sunday before capture.
The automatic choice of each model's latest tuned settings is part of the
frozen procedure; there is no manual retuning. A run takes 30-45 seconds.
Model runs are disabled in production, so the cohort runs in the development
application.

**Decision.** Development is frozen for phase 1. Any change to the settings,
methods or code that alters forecasts needs a new cohort name.

### Stage 6: issue and monitor

The application now supports the frozen cohort end to end:

- **Generate forecasts** (Weekly forecast homepage) queues a run with the
  frozen settings on the latest saved extract only. The previous run controls
  remain under advanced controls in issued history.
- **Issue forecasts** creates entries for both methods for every
  outlook week after today, rounded to pence and labelled
  `P1-GBP-weekly-v1`, with the run and extract recorded. It refuses unless it
  is Monday, the run is complete, its extract is the latest and was captured
  today, its settings match the frozen settings, its evaluation ends on the
  previous Sunday, it has no event features or manual shutdown periods, and
  the cohort has not already been issued today.
- **Monitoring** scores cohort entries per method and issue lead, with MAE,
  WAPE, bias, weeks within 10%, and weeks over and under by more than 10%.
  Recorded company-wide shutdown weeks with no releases are scored as zero
  actuals. Manual entries are summarised separately and are not part of the
  paired comparison.
- The **paired comparison** uses the 7-day lead only. Its 95% interval needs
  at least 52 paired weeks whose span covers a complete financial year; a
  missing week inside the year no longer withholds it. Blocks wrap around the
  span so the first and last weeks are drawn as often as any other. Once the
  interval is available, the page shows each acceptance check.

Apply the database migration (`flask db upgrade`, revision `b83e5d1c2a47`)
before the first issue.

**Weekly issue procedure.**

1. Monday morning: refresh Planning's local source through the existing
   Epicor import arrangements, then open **AI Tools > Weekly forecast**.
2. Select **Save today's data**, if offered. This saves and checks the local
   VA05 data from 1 January 2021 through today without asking for dates or
   contacting Epicor. Investigate new coverage gaps and source changes;
   completing every EDA screen is not a weekly requirement.
3. Select **Generate forecasts**, then **Refresh status** until complete.
   Review the two-method preview and select **Issue forecasts**. The page
   skips already completed actions and shows errors rather than offering
   an invalid issue. Do not issue manually, edit values or re-issue that day.
4. Before the Christmas weeks are scored, record the company-wide shutdown
   for 2026/27 as a business event so the closed week scores as zero rather
   than being excluded.
5. Review monitoring against the latest extract. If an issue is missed, leave
   the gap; do not back-fill.

**Workflow simplification.** Routine issuance and research are separate
journeys. The homepage shows the next weekly action; data findings, intake
exploration, model configuration and comparisons are available under
**Research & setup**, not a mandatory Extract > EDA > Explore > Model > Tuning
chain. The existing frozen procedure still repeats automatic tuning and
rolling evaluation behind the scenes. This interface change does not alter
forecasts, choose a new model or add an automatic import/issue schedule.
Changing that computational procedure would need a separately named cohort.
Monitoring and issued-history navigation use the latest data by default,
while research pages retain their selected extract.

**Timeline.** The first issue on 7 December 2026 targets the week of 14
December at the 7-day lead. Financial year 2027 runs from 4 January 2027 to
the week starting 27 December 2027. The paired interval first becomes
available from the 3 January 2028 extract, with about 55 paired weeks. Until
then the monitoring page reports the running scores without a verdict.

**Still open after this review.**

- Reference validation of the GBP reconciliation, with further Finance review
  recommended rather than an agreed mandatory sign-off.
- Phase 2: order count and `Release Qty` forecasts.
- Project 2 and the four-week planning candidate, each with its own protocol.

### Simplified forecasting workflow: 7 December 2026

**Question.** Is the frozen cohort procedure (rolling tuning over regression
and three gradient-boosting variants, growth adjustment and a combined
forecast) proportionate for a short Level 7 project? Can each step be
explained and reproduced?

**Reasoning.** The method had grown through more than 25 research runs and
needed background jobs, about 10,000 lines of forecasting code and many
screens. The course material (modules 3.04 to 3.06 and the forecasting project
brief) uses a simpler, defensible pattern: EDA, a date-based train/test split,
at least three models including a naive baseline and SARIMA(X), two or more
error metrics, and a forecast-versus-actual chart. A draft five-step engine
(locked history, feature registers, model versions and reviews) was built and
then removed before use, because it added more structure rather than less.

**Decision.** AI Tools now follows that pattern for company weekly net GBP:

1. Data capture, record review, EDA and the business calendar are unchanged.
2. The last 12 completed weeks are the hold-out test set. Models fit only on
   earlier weeks.
3. Three models: same week last year (baseline); SARIMAX (1,0,1)(1,1,0,52)
   with a shutdown exogenous flag (labelled SARIMA in the application);
   gradient boosting (200 trees, depth 2,
   learning rate 0.05) on week of year, same week last year and the shutdown
   flag. Shutdown target weeks are set to zero. Unusable weeks are linearly
   interpolated for fitting and excluded from scoring.
4. Metrics: MAE, RMSE, WAPE, signed bias, skill versus the same-week-last-year
   baseline, MAPE (nonzero actuals) and weeks within 10% of actual. Positive
   bias means overforecast; positive skill means lower MAE than the baseline.
5. Issue refits each model on all completed weeks and saves 12 weeks from
   the Monday on or after the issue date as the `Weekly forecast` cohort,
   once per saved extract. A Monday issue starts with that week (see
   "Automatic issue in production" below).
   Monitoring scores them as actuals complete. The hold-out scores are stored
   in the issue's audit entry. Earlier draft rules (issue only from data saved
   in the last seven days, and a separate latest-extract check in the model
   code) were removed. The page still issues only from the latest extract.

The app's `SARIMA` label is shorthand: shutdown and promotion flags are
exogenous inputs, so the implementation fits SARIMAX. SARIMAX is a
statistical time-series method, not a supervised machine-learning algorithm.
Gradient boosting is the supervised ML candidate in this comparison. The
project tests whether that ML approach adds value for the planning problem;
the final operational choice does not have to be an ML model for the work to
be an applied AI/data-science project.

**Scope.** The project's core deliverable is the hold-out comparison of three
models (steps 2 to 4). Issuing and monitoring are the lightweight follow-on
that checks the chosen model on real, unseen weeks. They answer the business
question of whether the forecast stays within 10% of actual once it is in use.

Fixed, published hyperparameters keep the comparison free of tuning on the
test weeks. Adding tuning, customer or product features is a later, separately
documented change.

**Evidence.** On extract DEV-13 (captured 7 December 2026; test weeks
14 September to 30 November 2026):

| Model | MAE | RMSE | WAPE | Bias | Skill vs baseline | MAPE | Weeks within 10% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Same week last year | 70,709 | 90,639 | 19.6% | -68,193 | 0.0% | 18.5% | 4 of 12 |
| SARIMAX (labelled SARIMA in the app) | 59,625 | 77,100 | 16.5% | -55,642 | +15.7% | 15.3% | 6 of 12 |
| Gradient boosting | 79,506 | 95,151 | 22.0% | -76,058 | -12.4% | 20.1% | 3 of 12 |

The implemented SARIMAX beat the baseline on every reported metric in this
12-week hold-out. The tested gradient-boosting configuration did not. This is
a result about these model configurations on these weeks, not a general
finding that statistical models outperform ML. Twelve weeks is a small test
set, and the hold-out was subsequently reused in order selection, so neither
the ranking nor the result establishes year-round performance.

The gradient-boosting result applies to this particular fixed implementation,
not to every possible gradient-boosting design. It uses week of year, same
week last year and a shutdown flag, with 200 trees, depth 2 and learning rate
0.05; these settings are not selected through tuning in the live comparison.
The inputs contain no recent-week lag or explicit recent-growth feature.
Consequently, its hold-out score does not establish that gradient boosting is
unsuitable for intake forecasting, nor that its feature set and settings are
optimal. The earlier rolling research tested additional lag/seasonal variants
and tuning, but did not exhaust the model family or prove a best possible
gradient-boosting result. Those results are research evidence, not a reason to
change the fixed production comparison.

Recent-week signals have also been explored separately: the time-pattern
analysis compared the previous-week benchmark with same-week-last-year, and
rolling research tested lag-based boosting variants. These development results
support testing recent history, especially at short leads, but use different
experiments and target sets; they do not prove that one- or two-week lags are
best across the full 12-week horizon or replace the live evaluation.

The DEV-13 hold-out is useful development evidence, but it is not an untouched
final test: it was inspected for the initial comparison and reused in the
subsequent SARIMAX order-selection experiment below. Report that limitation
explicitly. A future gradient-boosting improvement should be designed and
selected on training/tuning periods, then evaluated on a new reserved period
or prospective cohort; do not retune against this already inspected hold-out.

**Effect on the frozen cohort.** `P1-GBP-weekly-v1` is archived. Its issued
entries and the paired-comparison rules above are kept for reference but are
no longer the weekly routine.

**Promotion variants (7 December 2026).** *Question:* does a flag for the Loaf
Christmas sale (recorded promotions 2024/25, 2025/26 and 2026/27) improve the
forecast? *Decision:* add it as separate "+ promotion" variants of SARIMAX and
gradient boosting rather than changing the originals, so both are compared.
*Evidence (DEV-13):*

| Model | MAE | RMSE | WAPE | Bias | Skill vs baseline | MAPE | Weeks within 10% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SARIMAX + promotion (labelled SARIMA + promotion in the app) | 59,870 | 77,371 | 16.6% | -56,002 | +15.3% | 15.4% | 6 of 12 |
| Gradient boosting + promotion | 80,654 | 95,992 | 22.4% | -77,093 | -14.1% | 20.4% | 3 of 12 |

The test weeks (September to November) contain no promotion weeks, so this
hold-out cannot show whether the flag helps; the small differences come from
refitting. The flag also overlaps seasonality: the sale ran at the same time
in both training years, so the seasonal term and last year's value already
carry most of the uplift. Forecasts for December to January differ by under
2% from the originals. The issued December to January weeks are the first
real test of the flag.

**SARIMAX order selection experiment (7 December 2026).** To test whether
selecting settings helps, four non-seasonal orders, `(1,0,1)` (the fixed
configuration), `(1,0,0)`, `(0,0,1)` and `(1,1,1)`, were compared using
statsmodels. All used seasonal order `(1,1,0,52)` and the existing shutdown
input, without a promotion input. Each was fitted on expanding history and
scored by pooled MAE over three consecutive 12-week validation windows:
5 January–23 March, 30 March–15 June and 22 June–7 September 2026. All fits
converged. The lowest validation MAE selected `(1,1,1)`.

| Non-seasonal order | Validation MAE, 36 weeks |
| --- | ---: |
| (1,0,1), fixed | 40,924 |
| (1,0,0) | 43,851 |
| (0,0,1) | 43,864 |
| (1,1,1), selected | 37,678 |

Refitting each order on the full pre-test history and scoring the same
12-week hold-out on DEV-13 gives:

| Model | MAE | RMSE | WAPE | Bias | MAPE | Weeks within 10% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed SARIMAX (app label: SARIMA) | 59,625 | 77,100 | 16.5% | -55,642 | 15.3% | 6 of 12 |
| Selected SARIMAX order | 49,881 | 64,598 | 13.8% | -37,192 | 13.0% | 5 of 12 |

The selected order reduced hold-out MAE by 16.3%, but reached the 10% target
in one fewer week. This is exploratory: the hold-out had already been
inspected, the candidate set is small, and retrospective folds use the
current extract and calendar rather than saved as-of snapshots. Prospective
results are needed before concluding that tuning generalises. This experiment
did not change the application model or issue any forecasts.

### Automatic issue in production: 10 December 2026

**Question.** Should the weekly issue keep running in the development
application?

**Reasoning.** The development application runs only while its PC is in use,
so a Monday issue depends on someone starting it. The production application
runs continuously and already refreshes the Epicor sales imports on a
schedule. Model fitting had been development-only to protect the operational
service. The simplified `Weekly forecast` cohort now takes about 15 seconds,
so it no longer needs the background research runner.

**Decision.** Production issues the `Weekly forecast` cohort automatically
each Monday, after that day's sales imports succeed. The forecast page can
also compare and issue in production. At this stage, tuning and the archived
`P1-GBP-weekly-v1` cohort remained development-only. Production keeps a
separate database, so its monitoring record starts with the first automatic
issue. Earlier development-issued forecasts are not migrated. They remain
evidence in the development database. Model settings are unchanged, so the
cohort name is unchanged.
See [README.md](README.md#automatic-monday-issue) for operation and setup.

**Forecast start (10 December 2026).** *Question:* the Monday issue skipped
the week it was issued in, so its first target was a week away. Should it
cover the current week instead? *Reasoning:* the series holds only completed
weeks, so a Monday extract ends on the Sunday before and contains none of the
current week's orders. Forecasting that week is a genuine one-week-ahead
forecast and the most useful one for planning. *Decision:* issue 12 weeks from
the Monday on or after the issue date. A Monday issue covers the current week
and the 11 after it, with leads of 0 to 77 days; an issue on any other day
still starts the following Monday. The change was made before the first
production issue, so the production record uses one rule throughout. The
development-only issue of 8 December 2026 used the earlier rule.

### Prospective evaluation: first test contract (archived P1 cohort)

This contract applies only to the archived `P1-GBP-weekly-v1` cohort. It does
not govern the live production `Weekly forecast` cohort below.

The target definition, cadence, leads, method labels, run settings and
acceptance rules are frozen in Stage 1 and Stage 5 above and in
`app/forecasting/forecast_cohort.py`. Both methods are issued from one run for
the same target weeks, with one entry per method, target and lead. Each run
records its source-extract hash. Monitoring derives each issue lead in calendar
days from the issue timestamp and target-week start, and scores each lead
separately. It withholds the paired interval if the two methods differ in lead
on a target week. A changed method belongs in a separately named cohort and
must not be substituted after results are seen.

**Schedule.** Issue once each Monday from that morning's extract, covering the
11 complete outlook weeks after the issue date. The paired test uses only the
seven-day lead. The 28- and 77-day leads are scored separately and reported
descriptively; a one-week result does not validate longer leads, and
retrospective scores pooled across a 12-week horizon do not establish which
single lead is operationally best.

**Business accuracy objective.** The desired forecast is within 10% of actual:
an absolute error no greater than 10% of the absolute actual weekly GBP value.
For example, an actual of ?100,000 gives a ?90,000??110,000 target range.
Monitoring reports the number and proportion of nonzero-actual weeks within
that range, the weeks over and under by more than 10%, and signed bias. A zero
actual has no meaningful percentage error; it counts in GBP error and bias but
not in the 10% denominator. The minimum is 35% of nonzero-actual weeks within
10% at the seven-day lead, and no fewer such weeks than the benchmark (Stage 1).
A single missed week is not a failed cohort.

Score only identical target weeks with complete, usable, unflagged actuals, or
a recorded company-wide shutdown week with no releases (a zero actual).
The primary measure is paired weekly WAPE; also report MAE and signed bias.
Aggregate WAPE is not the proportion of weeks within 10%, nor does a WAPE at
or below 10% mean that every weekly forecast met the objective.

**Pass rule.** After at least 52 paired seven-day-lead weeks whose span covers
a complete financial year, the cohort passes only if all of the following hold:

- the upper bound of the 95% paired block-bootstrap interval of
  `Combined WAPE - same-week-last-year WAPE` is below zero (circular 8-week
  calendar blocks, 2,000 deterministic resamples);
- Combined's absolute bias is no greater than the benchmark's;
- the 10% acceptance in Stage 1 is met.

Do not stop early or retune during this period. If any check fails, retain the
benchmark and report the result as inconclusive or a guardrail failure.

Passing is evidence for a shadow evaluation, not approval to use Combined
operationally. Operational adoption remains a separate business decision on
the documented GBP basis; further Finance reconciliation is recommended
reference validation, not an additional agreed gate (Stage 2).
The separate four-week planning candidate needs its own
aggregation and acceptance protocol.

### Prospective evaluation: live Weekly forecast (16 December 2026)

**Scope.** The live `Weekly forecast` cohort is issued by production each
Monday after the sales imports succeed. Its fixed models and issue procedure
remain unchanged during this evaluation. Development experiments and the
archived `P1-GBP-weekly-v1` cohort are not part of this test. The first
production issue is the start of the prospective record; development issues
are not transferred into it.

**Primary comparison.** Use the next-week target at the 7-day lead, comparing
the base **SARIMAX** model (labelled **SARIMA** in the application) with
**Same week last year** on identical target weeks.
This is the predeclared primary comparison because it tests whether the
recent-history time-series model improves on the seasonal baseline. The
current-week target (0-day lead), later leads, SARIMAX + promotion, gradient
boosting and gradient boosting + promotion remain useful diagnostics, but do
not replace or get pooled into the primary comparison. Report 4-week-total
WAPE descriptively for planning; it is not a pass criterion in this test.

**Eligible observations.** Compare only weeks for which both primary methods
have an issued forecast and the same complete, usable actual. Exclude missing,
incomplete and quality-flagged actuals. Include a recorded company-wide
shutdown week with no releases as a zero actual. Do not treat a missed issue
or an unavailable score as a zero or back-fill it after the target week.
Report the number of eligible pairs alongside every score. For the 10% check,
use nonzero actuals only.

**Apprenticeship report (March to June 2027).** Use the documented 12-week
development hold-out as the core retrospective comparison, and the live
production record as a separate check on new weeks. The hold-out has been
inspected and reused in model-order selection, so do not present it as an
untouched final test. Plan a March review and, if the submission is later,
update it through the report's evidence cut-off. Set and record that cut-off
based on the submission date, not the results. Include all eligible completed
weeks available at the cut-off, and report the date range, paired week count,
seasonal coverage, paired WAPE, MAE, signed bias, and the count and proportion
of nonzero-actual weeks within 10% for both methods.

**Live review criteria.** Report whether each of these conditions was met on
the observed pairs:

- the base SARIMAX model's weekly WAPE is lower than the same-week-last-year
  baseline's;
- its absolute bias is no greater than the baseline's;
- at least 35% of its nonzero-actual weeks are within 10% of actual.

Keep the hold-out and live scores separate. The report can conclude which
model performed better on the observed weeks, or that the live comparison
is inconclusive if evidence is too limited. Meeting the criteria over this
period does not establish year-round accuracy or approve operational
adoption. A full financial year is useful as a later business review, not a
condition for completing the apprenticeship report.

In the report, distinguish the statistical SARIMAX model from the supervised
gradient-boosting ML candidate, and describe the latter's fixed inputs and
settings before interpreting its score. Treat its result as evidence about
the tested configuration, not proof that ML is inherently worse than
statistical forecasting. The ML comparison remains part of the project even
if it is not the selected method.

Continue production monitoring after submission if useful. Do not retune
models or change thresholds in response to observed results. If a method or
forecast-affecting procedure changes, record the reason and start a separately
named cohort rather than rewriting this record.

The assessment cohort remains company-wide weekly net GBP; it does not issue
customer- or group-level forecasts. Historical customer/group experiments
are separate research, not a live breakdown. No allocation rule based on
last-year group shares has been selected. Any later group forecast should
test recent mix and seasonal alternatives using only information available
at each forecast date, under its own evaluation protocol.

### Active model research alongside live forecasting

The production `Weekly forecast` remains the operational champion: production
issues it on schedule and stores each issued prediction separately. The
distinction is between verifying software and using it for research, not
between learning and operating. DEV verifies changes. Planning managers can
then test the deployed methods against the saved, hash-identified LIVE
extracts used for planning, without depending on a development PC.

In LIVE the web application validates and queues the experiment. A separate
worker fits one run at a time, with up to ten waiting in submission order.
It shares host resources but does not run the import or issuance scheduler.
Results, decisions and shortlisted recipes are evidence, not instructions
to issue, overwrite or promote a forecast. Evaluating historical weeks on
a LIVE extract is still retrospective, not a prospective trial.

Model research is an active workflow, not an archive task. A single batch can
compare multiple learned methods and bounded parameter grids, including
gradient-boosting feature variants, non-seasonal ARIMA and rolling SARIMAX
order search. The SARIMAX search starts with the live model's
`(1,0,1)(1,1,0,52)` orders and its recorded company-shutdown input; alternate
orders are selected only on earlier tuning blocks, then scored on later
rolling evaluation origins. Candidate-selection origins default to about
13-week spacing, separately from the four-week evaluation refit cadence; the
last eligible tuning origin is retained. This bounds expensive seasonal fits
without reducing the evaluation cadence. The search uses the configured WAPE
or MAE criterion; it is not the `pmdarima.auto_arima` algorithm and must not
be reported as such. A separate Auto ARIMA model type, described below, uses
pmdarima itself. Production settings remain unchanged.

Use the development workflow to screen ideas and record unsuccessful as well
as promising runs. Keep comparisons on the same eligible targets and report
the horizon, unique target weeks and origin-target pairs. These retrospective
runs use the current captured history and event snapshot, so they are not
historical as-of replays or untouched prospective evidence. A promising
challenger can be evaluated prospectively in a separately named shadow
procedure before any operational change is considered. More model
configurations do not by themselves provide stronger evidence; selection
must account for the repeated comparisons and avoid choosing a winner on the
same evaluation outcomes used to report its performance.

#### Champion, challengers and the sealed final test

Every rolling research run now answers one question first: would changing the
live forecast help? The research page reads the result as a champion against
its best challenger.

- **Champion.** The run includes replicas of the live methods: same week last
  year, SARIMA with the live `(1,0,1)(1,1,0,52)` orders and shutdown input
  (`Default` variant), and `gradient_boosting_live`, which uses the live
  boosting inputs (financial week, same week last year and shutdown) and
  settings. The best-scoring live method in the run is the champion.
  Research refits the replicas on the same origins as every challenger, so
  the comparison is like for like. The replicas are not byte-identical to
  production: research SARIMAX scales GBP before fitting and rejects
  non-converged fits, and research same-week-last-year does not zero shutdown
  weeks.
- **Challenger.** The best non-live method or tuned variant. A tuned variant
  that kept the live settings at every refit is not counted as a challenger.
- **Verdict.** The paired block-bootstrap interval of challenger-minus-champion
  WAPE on shared origin-target pairs. Below zero throughout means the
  challenger was better on these weeks. An interval spanning zero keeps the
  live method. Fewer than 16 shared target weeks gives no interval.

Repeatedly screening many configurations on the same evaluation weeks
optimistically biases the best result. The workflow therefore reserves the
last 26 complete weeks before the extract's capture week as a **sealed final
test**:

- **Explore** runs must end their evaluation before the sealed window. They
  may be run as often as needed.
- **Confirm** runs are forced onto the sealed window. Record the challenger
  and operational comparator before looking at confirmation results. The
  application warns about overlapping scheduled or completed evaluation
  ranges across saved extracts and records the overlapping run IDs at
  submission. It cannot certify that no one inspected these weeks outside
  the log. Choosing a winner from several challengers after seeing their
  confirmation scores is further selection.

The window moves forward with each newer extract, but overlapping weeks
already examined are not fresh evidence. Prospective monitoring of the live
Weekly forecast remains the stronger evidence for any operational change.
A live change still needs a reviewed code change and a new cohort name.

#### Core models and saved configurations

Earlier forms let the live models carry their own parameter grids, so one run
could both replicate and quietly retune the champion. The model step now
separates the two roles:

- **Core models** are locked: the simple baselines, the live SARIMA and live
  boosting specifications, and the derived growth and combined methods. The
  live specifications each run as one fixed candidate. These replicas
  are comparators, not challengers.
- **Configurations** are the challengers. Each is added by model type, named,
  given fixed values or short tuning lists, saved and reviewed in a list
  before the run. Several configurations of one type are separate methods with
  their own keys (`sarimax#1`, `sarimax#2`) and names, so for example a
  shallow and a deep boosting configuration are scored side by side rather
  than one silently replacing the other inside a tuning grid.

A fixed configuration is scored as it stands; a tuned one is searched on
earlier rolling blocks before scoring, as before. Revising an older run moves
any search it ran on a live model into a configuration, so the core stays
locked. Names are saved with the run; settings saved without names keep their
original form, so the frozen cohort still matches.

Comparing many configurations widens the search, and the best of them on the
same evaluation weeks is an optimistic estimate. The page says so beside the
model list: a winning configuration from an Explore run is a shortlist, and
only a Confirm run on the sealed window, then prospective monitoring, counts
as evidence for changing the live forecast.

Shortlisting records the source run and rationale for a specific candidate.
Retesting the tuning recipe asks whether the selection process generalises.
Freezing the final fold's settings asks whether one particular choice holds
up on later data. These are distinct hypotheses: the original rolling score
cannot be attributed retrospectively to that final choice.

#### Auto ARIMA

Auto ARIMA tests whether automatic order selection beats the fixed live SARIMA
orders. It uses `pmdarima.auto_arima` (2.1.1) with a stepwise search over
non-seasonal orders up to user-set maxima of p, d and q, ranked by AIC, AICc
or BIC. A seasonal 52-week automatic search was rejected: each fit took far
too long to refit at every rolling origin. The annual cycle instead enters as
Fourier sine/cosine pairs on the financial-year position, a standard approach
for long seasonal periods, alongside the same shutdown and promotion inputs as
SARIMAX. Shutdown weeks are forecast as zero, as for SARIMAX. Orders are
reselected at every refit; the run records the orders chosen for the next
forecast and the pmdarima version. The information criterion chooses the
order inside each fit, while the run's WAPE or MAE criterion still chooses
between configurations, so the two selection steps are kept distinct in the
report.

The run-size check reports the maximum model fits per model and fold before
anything is saved, together with the duration of the last completed run.

Adding `tuning_retrain_every` and `purpose` to saved settings must not change
the frozen cohort. Saved runs without `tuning_retrain_every` therefore default
it to their `retrain_every`, and cohort matching ignores `purpose`. This keeps
Monday auto-issue matching earlier cohort runs.
