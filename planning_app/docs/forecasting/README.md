# Order intake and shipped output forecasting

## Aim

**Project 1** forecasts future customer demand by predicting incoming orders,
order value, and volume. **Project 2** converts forecast demand and the existing
order backlog into predictions of shipped value and volume over a **12-16-week**
planning horizon.

Together, they form an end-to-end forecasting workflow from order intake to
operational output, accounting for amendments, cancellations, and shipment timing.

| Project | Outputs | Horizon |
| --- | --- | --- |
| 1. AI intake forecasting | Incoming orders, value, and volume | To be agreed to support output planning |
| 2. Intake-to-output conversion | Actual shipped value and volume | Next 12-16 weeks |

The relationship is **reported intake -> later amendments/cancellations and
shipment timing -> shipped output**. Project 1 uses Planning's imported VA05
and assigns intake to financial periods by Epicor order date. Published SOI is
a reconciliation reference. Existing outstanding orders also contribute to
future output. Shipment date, not invoice date or production completion,
determines when output occurs; the valuation basis still needs agreement.
Finished goods awaiting shipment do not count as output until they ship.

Results will be available by customer group and for the company overall.
Planning-app customer groups will be the default, with Epicor groups as an
alternative. Weekly units due to ship remain a supporting planning measure.

Shipped volume measures quantities, not labour hours. Full units, covers,
scatters, and other work can place different demands on production.

## Workflow

AI Tools follows the standard forecasting pattern: explore the data, hold out
the most recent weeks, compare several models, then issue and monitor. The
homepage lists five steps:

1. **Data & checks.** Refresh Planning's Epicor import, save a VA05 snapshot
   and review its findings. Agreed decisions on earlier rows carry forward.
2. **Explore intake.** Weekly value, unusual weeks, seasonality and mix.
3. **Business calendar.** Record company-wide shutdowns. Recorded shutdown
   weeks with no releases count as zero; the models forecast zero for them.
4. **Forecast.** Select **Compare models** to fit three core models on every
   completed week except the last 12, and score them on those 12 weeks
   (MAE, RMSE, WAPE, 4-week total WAPE, bias, skill versus baseline, MAPE and
   weeks within 10%). Headline cards summarise the lowest-MAE model; collapsed
   sections show 4-week total WAPE with a relative-error bar per model, each
   model's weekly error, and the run design, data and events used. Promotion
   variants are shown separately. Then select **Issue forecast**:
   each model is refitted on every completed week and 12 weeks are saved under
   the cohort `Weekly forecast`, starting that Monday when issued on Monday or
   the following Monday otherwise. A collapsed likely
   range adds ± the 80th-percentile absolute hold-out error (shutdown weeks
   excluded), with a hit rate that checks each hold-out week against a range
   built from the other weeks only.
5. **Monitoring.** Scores issued values against completed actual weeks, per
   model and issue lead.

### Page presentation

AI Tools pages use consistent headings, navigation cards, tables and responsive
charts. On-page copy focuses on actions, short instructions and factual status
messages. Metric definitions and saved run settings are available in expandable
sections; project reasoning and methodological limitations belong in these docs,
not in page-level disclaimers. Data errors, excluded weeks, permissions and
unavailable features remain explicit.

Review data starts with **Not reviewed** records. Use the dedicated **Filters**
section, open a row with **Review**, then save an outcome and reason. Select
rows to save a shared decision, or use **Use previous decision** after reading
the earlier evidence. Saving updates review status; source changes still use
the separate adjusted-extract workflow. Customer, product and assembly context
is inside each row. Finding totals, business notes and technical capture details
are expandable rather than part of the main review controls.

Current reviews no longer check missing or conflicting order-received dates,
or missing UOM. New captures and adjusted extracts use `va05-local-v6`;
older snapshots, findings, hashes and evidence remain unchanged. Their review
pages, counts and worklists show only the remaining checks.

The models are in `app/forecasting/model_comparison.py`:

| Model | Inputs |
| --- | --- |
| Same week last year (baseline) | Net GBP in the same financial week a year earlier |
| SARIMAX (1,0,1)(1,1,0,52) | Weekly net GBP history and a shutdown flag |
| Gradient boosting | Week of year, same week last year and a shutdown flag |
| SARIMAX + promotion | As SARIMAX, plus a flag for recorded promotion weeks |
| Gradient boosting + promotion | As gradient boosting, plus the promotion flag |

The page labels the statistical model **SARIMA**, but its shutdown and
promotion flags are exogenous inputs, so the implementation uses SARIMAX.
Gradient boosting is the supervised machine-learning candidate. Its live
comparison uses fixed settings (200 trees, depth 2, learning rate 0.05) and
does not tune them; its inputs do not include recent-week lags or explicit
recent growth. Its hold-out result describes that implementation, not every
possible gradient-boosting model. The 12-week DEV-13 hold-out was also reused
for SARIMAX order selection, so it is development evidence rather than an
untouched final test. See the [method interpretation and report guidance](approach.md#simplified-forecasting-workflow-7-december-2026).

Promotion weeks come from **Promotion** events in the Business calendar (any
scope). The variants are scored and issued alongside the originals.
WAPE is total absolute error divided by total absolute actuals; positive bias
means overforecast. Skill is the percentage MAE improvement over the baseline
on the same eligible weeks. Positive skill is better; negative skill is worse.

Weeks with quality exceptions are interpolated for fitting and left out of
scoring. Issuing uses the latest saved extract and runs once per extract.
A Monday issue includes the current week as its first target; other issue days
start on the following Monday. Monitoring scores that current-week forecast
only after its actual week is complete.
The hold-out scores are saved in the audit log with each issue.

### Automatic Monday issue

The always-on production application issues the `Weekly forecast` cohort
itself; the development application only runs while its PC is in use. The
scheduler checks each minute. On a Monday (UTC), from
`FORECAST_AUTO_ISSUE_HOUR` (default 06:00 UTC) and once today's
`sales_open` and `sales_closed` imports have both succeeded, one worker
claims the day, saves a VA05 extract from 1 January 2021 through today and
issues from it. The forecast covers that week and the 11 after it; the
extract holds only completed weeks, so it ends the Sunday before. Saving and
issuing have no user. Nothing is issued if an issue
was already made that day, and a missed Monday is left as a gap. The homepage shows the last
automatic result, including failures.

`FORECAST_AUTO_ISSUE` is `true` by default in production and `false`
elsewhere. Production needs the packages in `requirements-forecasting.txt`
(installed by `deploy.sh`) and local sales orders back to 1 January 2021:
the comparison needs at least two years plus 12 weeks. Backfill once with
`flask epicor sync sales_closed -p OrderDateFrom=2021-01-01 -p OrderDateTo=<today>`
if the production database does not hold that history. The archived
`P1-GBP-weekly-v1` cohort and legacy comparisons stay development-only.
Rolling research on LIVE extracts uses the [research worker](#live-research-worker).

The report should use the hold-out and rolling research comparisons to explain
which model families and settings were tested, how selection was separated
from evaluation, and what the evidence does and does not establish. Issuing
and monitoring add prospective evidence as real weeks complete.

**Model research** is available in DEV and LIVE. The frozen
`P1-GBP-weekly-v1` cohort, issued forecast history and Product categories
remain under **Archive**. Historical experiment results are retained; they
are evidence, not automatically selected production settings.

The **Model research** page runs top to bottom:

1. **How to use model research** shows the evaluation design and the sealed
   final-test window for the selected extract.
2. **Research queue** lists the running and waiting runs. Waiting runs can be
   cancelled.
3. **Experiment log** lists every run with its purpose, status and decision.
4. The selected run opens with **Would changing the live forecast help?**:
   the best live replica (champion), the best challenger and their paired
   WAPE difference with its interval.
5. **New experiment** has these steps:
   1. Purpose: Explore (before the sealed window) or Confirm (on it).
   2. Models: the locked core, then your saved configurations.
   3. Inputs.
   4. Evaluation design, with a timeline.
   5. Run size: fit budget and **Check run size**.

   Advanced customer and target options are collapsed. Submitting while a run
   is active queues the new run. The live Weekly forecast and the frozen
   cohort are unaffected.

Monitoring opens on **Weekly forecast** when available, defaulting to the
current-week forecast issued Monday (0 days before the target week). Choose a
forecast group, lead time and actuals extract in **Focus**; other leads are
scored separately. The archived `P1-GBP-weekly-v1` cohort retains its 7-day
primary lead. Status cards count forecast entries
(each method separately). The two charts compare issued forecasts with actuals
and show signed weekly errors; method checkboxes change the charts without a
reload. Missing or excluded actuals remain gaps, not zeroes. Use the status
filter in **Weekly records** to find entries needing data review. Accuracy
scores, the archived primary-lead comparison and source evidence are expandable.
Manual forecasts remain separate and use their latest entry per method/week
with varying leads.

For `Weekly forecast`, **Accuracy by forecast lead** compares each model's
WAPE at the available lead times and shows the scored-week count. The
collapsible **Forecast waterfall by model** places target weeks in rows and
issue dates in columns, retaining each forecast alongside the actual. Colours
mark within-10%, over-10% and under-10% errors; zero actuals are identified
without a percentage band. Both views use the selected actuals extract.

Monitoring does not score incomplete, missing or quality-flagged weeks. The
paired comparison interval applies only to the archived cohort's `Combined`
and `same-week-last-year` methods. After applying the forecast-summary
migration, run `python manage.py cache-forecast-run-summaries --dry-run`,
then without `--dry-run`, to backfill display summaries for older research
runs.

The live `Weekly forecast` evaluation uses the **7-day lead** to compare the
base SARIMAX model (labelled SARIMA in the app) with the same-week-last-year
baseline. The apprenticeship report uses the 12-week development hold-out as
its core retrospective comparison and reports live results separately
through its evidence cut-off in March to June 2027. The hold-out was reused
for model-order selection; it is not an untouched final test. The report
records whether base SARIMAX had lower WAPE, no greater absolute bias, and at
least 35% of nonzero-actual weeks within 10%. A full year is useful for later
business review, not required for the report. The full eligibility rules and
evaluation protocol are in the
[live prospective evaluation](approach.md#prospective-evaluation-live-weekly-forecast-16-december-2026).
These criteria are recorded for evaluation; Monitoring reports results but
does not automatically pass or fail the cohort.

The separate 35% acceptance threshold at the seven-day lead, including the
no-fewer-weeks-than-baseline condition, belongs only to the archived
`P1-GBP-weekly-v1` cohort. Its decisions and the completed stage review are
recorded in the [Project 1 completion review](approach.md#project-1-completion-review-7-december-2026)
and [archived first test contract](approach.md#prospective-evaluation-first-test-contract-archived-p1-cohort).
Finance reconciliation is reference validation of the GBP basis, not an
agreed additional sign-off requirement or a restriction on issuing and
monitoring the live cohort. Operational adoption remains a separate business
decision.

The browser will support:

1. Selecting sources, history windows, customer groups, and product categories.
2. Exploring data quality, trends, seasonality, and product mix.
3. Configuring features, models, evaluation periods, and tuning budgets.
4. Comparing models against simple forecasting benchmarks.
5. Recording prospectively issued forecasts.
6. Comparing issued values with later actuals and monitoring error.
7. Generating forecasts, uncertainty intervals, and exports.

Develop and evaluate Project 1 first, then use its forecasts in Project 2.
Compare conversion models with a simple conversion baseline and a direct output
forecast. Known orders and forecast new intake must be counted once. Group
forecasts will reconcile to the company total.

The module will reuse Flask authentication, permissions, Epicor access, and
customer-group configuration. Preparation and modelling services will sit
behind validated browser controls, with background training and visible errors.
Versioned training data will remain separate from refreshed operational tables.
Forecasts will not automatically change live planning.

## Current progress

**Available:** AI Tools overview, Prepare data with saved VA05 observations
and record-level quality review, Product categories, weekly-intake review,
unusual-week analysis, multi-year time patterns and lags, feature decisions,
development model comparisons, a manual issued-forecast log, and an
actual-versus-issued monitoring view. Forecast entries are immutable and can
be linked to a completed rolling experiment. Forecast generation is not yet
automated.

**Investigated:** existing importers, a local sales-order extract, and a bounded
live `bskyVA05v1` response on 12 November 2026. The checks found repeated release
quantities, mixed UOM, and date exceptions. Historical demand cannot be inferred
from snapshot record counts alone. A provisional profile of the August-October
SOI preparation workbooks summarized distinct order counts and `Release Qty`
using the reporting UOM convention: finished `UNITS` use EA; fabric cuts are
typically M. The figures have not been independently reconciled. The October
correction rows are a September allocation, not new October intake, and remain
separate from October count/quantity totals.

**Repeatable review:** [`soi_report_review.py`](../../scripts/soi_report_review.py)
profiles a copied SOI worksheet CSV without requiring extra classification
columns. It produces weekly/monthly counts, values and quantities by UOM, and
lists rows needing review separately. The August-October source CSVs reproduce
the provisional profiles; October has incomplete rows to review separately.
See the [procedure](approach.md#repeatable-soi-csv-review). A separate
[monthly comparison](#compare-a-copied-soi-worksheet-with-planning) checks
weekly nonvoid VA05 GBP against a saved Planning extract. For the copied
weeks 31-43 and `DEV-12`, the sum of absolute weekly differences was 2.06%
of copied nonvoid VA05 GBP. This is not a confirmed error rate; the copies
omit other sheets and the snapshots were taken at different times.

**Next:** use the monthly check to follow up unexpected differences, and check
earlier-year coverage and whether refreshes retain orders transitioning from
open to closed. A corrected closed import and `DEV-12` recovered the week-40
releases previously missing from `DEV-10` and `DEV-11`; see the
[investigation](approach.md). The comparison does not independently validate
order counts or `Release Qty`, nor reconcile Finance's published report.
Project 2 will also need amendment/cancellation history and dated shipments.
Saved quality reviews preserve observed local values, not verified historical
intake or an approved training dataset.

Development comparisons are not approved training datasets or issued forecasts.
For capacity and resourcing, the intended Project 1 intake horizon is up to
12 weeks, so new rolling experiments default to a 12-week horizon. Rolling
results provide actual-versus-predicted charts at a selected
lead and WAPE by lead against the seasonal baseline. The underlying score and
prediction tables remain available. Feature decisions document the rationale;
selecting model variants and optional events controls the inputs actually used.
The charts do not turn retrospective development results into a holdout.

### Experiment workflow

Each rolling run on **Modelling experiments** is a recorded experiment:

1. **Question** – name the experiment and state what it should answer, for
   example "Does the seasonal cycle beat same-week-last-year at 8–12 weeks?".
2. **Build the total** – compare company-wide models with optional sums of
   customer-level and/or Epicor customer-group models. Each architecture
   predicts the same company total on identical targets. Every captured group
   is modelled separately; customer models default to the top 10 prior-known
   customers plus remainder, so new and unattributed value stays in the total.
   `0` models every prior-known customer: on the December 2026 extract that is
   678 streams and about 120,000 fits, so it is not a practical default.
   Saved older top-five runs retain their original settings. Group labels are
   as captured, not verified historical Planning memberships.
3. **Inputs** – default comparisons test learned one-lag linear regression,
   one-lag boosting, one-lag boosting with a seasonal cycle, and one-lag
   boosting with a seasonal cycle plus year-start flags (financial week 1,
   weeks 2–4 and the final two shutdown weeks). Repeat-last-week,
   four-week-mean and seasonal-naive benchmarks are always included, as are
   two derived methods that need no model fits: **last year + recent growth**
   (same financial week last year × the ratio of the latest 13, 26 or 52 weeks
   to the same weeks a year earlier, bounded 0.5–2.0) and a **combined**
   forecast (a 0/25/50/75/100% blend of that with the learned model that scored
   best on tuning blocks). The window and blend weight are chosen on earlier
   tuning blocks only. An optional **planned growth %** adds a future
   "last year + plan" scenario; it is never scored. **Shutdown weeks as zero**
   (on by default for new runs) records completed weeks with no releases that
   overlap a recorded company-wide shutdown as £0 intake. Order processing is
   closed then and demand moves into week 1, so this is a known zero rather
   than a missing week, and the week before week 1 becomes a usable
   forecast origin. These weeks are listed in the run warnings and scored as
   targets. **Forecast these customers separately** (optional, whole-company
   target only) adds a **split** method. The chosen customers (e.g. Loaf,
   5000) are forecast from their own same week last year, optionally scaled
   by their own recent growth, so a sale that recurs at the same time carries
   forward. The rest of the business blends its own growth-adjusted last year
   with the best learned model, refitted on rest-of-business history. Each
   part's settings are chosen on earlier tuning MAE, and the summed total is
   scored against the company targets. A one-week
   lag is an input choice, not a one-week forecast horizon: later recursive
   inputs are predictions. Choose one event-free model for the component
   streams and include its direct company comparator. Each stream tunes on
   earlier MAE; aggregate accuracy is scored from summed predictions, never
   averaged component WAPEs.
4. **Review periods** – optional `Label, start, end` lines. `MM-DD` dates recur
   every year (and may cross the year end); `YYYY-MM-DD` dates are one-off.
   Every method is also scored on target weeks starting in each period. Periods
   filter scoring only; they do not change training. New runs default to winter,
   spring, summer and autumn comparisons, not verified closure classifications.
5. **Evaluation** – the headline can name a simple benchmark as the most
   accurate method. The scorecard shows weekly WAPE, 4-week-total WAPE
   (complete lead blocks 1–4, 5–8, 9–12 from each origin), skill versus
   same-week-last-year, bias as a percentage of typical weekly intake and the
   hit rate of 80% ranges built only from errors known before each forecast.
   Paired WAPE differences versus the seasonal baseline also show 95%
   block-bootstrap intervals when at least 16 shared target weeks exist.
   These intervals describe historical week-to-week uncertainty; they do not
   correct for the number of methods tried or replace a future holdout.
   "Is there pattern left in the errors?" screens for carried-over errors,
   errors linked within a forecast or to the same week last year, monthly bias
   and England and Wales bank-holiday weeks. The period-by-method matrix and period/lead chart controls expose
   where lag-one or summed models help or fail. Configured default variants,
   yearly/lead/shutdown scores, per-stream fits and provenance remain available
   in expandable details.
6. **Decision** – record keep, reject or investigate with the finding and next
   action. Decisions are audited and kept as history on the run. The
   experiment log lists every run with its question, target, result and
   decision; **Revise** copies a run's settings so one change can be tested
   next.

The main controls focus on the question, horizon, total architecture and
previous-week hypothesis. **Advanced modelling and data controls** retains
training/tuning/evaluation dates, windows, cadence, budgets, other model and
feature variants, recorded events, model configurations and alternative
selected-customer/group targets. An alternative target forecasts only that
selection, not a rebuilt company total; summed total comparisons must be off.
Missing company weeks stay unavailable in either mode. For total architectures,
missing/conflicting attribution is kept in the remainder, not discarded.
All component fits are budgeted before a run starts; excessive work is rejected
explicitly rather than silently reducing the population.

Runs with different targets, dates or horizons are not directly comparable.
All periods have been inspected during development, so these results remain
retrospective evidence rather than a final holdout.

## Compare a copied SOI worksheet with Planning

From `planning_app`, for example:

```powershell
.\venv\Scripts\python.exe -m scripts.soi_planning_comparison --input .\data\soi-2026-10.csv --db .\instance\planning_dev.db --extract-id 12 --output-dir .\data\soi-comparison-2026-10-dev-12
```

Choose the copied worksheet CSV, database and saved extract ID for the month
being reviewed. Use a new output directory for each source and extract.
Open `weekly-comparison.csv` for weekly nonvoid source and Planning GBP and
**source minus Planning**; `source-exceptions.csv` lists excluded source rows.
The same results can be rerun safely, but different existing outputs are not
overwritten. SQLite is opened read-only.

Review the exception file, unknown-void counts and Planning coverage before
interpreting any difference. Source exception counts apply to the entire CSV,
not necessarily the displayed week. Blank Planning amounts and differences
mean unavailable or partial, not zero; an `incomplete_excluded_release` total
excludes Planning exceptions. Only weeks with usable main source rows are
shown. A worksheet may itself be incomplete, and its snapshot date is not
established by this command: record when it was copied and compare that with
the Planning capture timestamp. Hashes identify the files and saved extract.

The comparison uses order-date financial weeks and raw nonvoid VA05 values;
it does not apply Shop, allocation or manual adjustments or compare published
Finance totals. Differences can reflect snapshot timing or other causes; this
check does not identify their causes or reconcile individual releases. Amounts
retain their available precision, so round to pennies only for presentation.

## Browser EDA workflow

Open **AI Tools > Explore intake** to explore saved data, or select
**Review data** on an extract card in **Prepare data** to inspect findings.
At the bottom of the review page, **Explore intake** continues with that same
saved extract; return to the review whenever needed.
The live-source diagnostics sit separately under **Live import checks and
source limitations**. Start the extract analysis with
coverage and exclusions, then review the weekly GBP chart and product and
customer mix. The analysis navigation distinguishes pages from sections within
Weekly intake; Time patterns and lags also links to its own sections.
**Weekly intake** lets you select a financial year for the mix
and coverage table, and tick any available years to overlay their completed
weeks on the chart. Leave all comparison years unchecked for the selected-year
bar chart. Partial weeks are omitted from the overlay and gaps are not joined;
an apparent pattern alone does not establish seasonality.
The selected year's activity charts compare distinct included order numbers and
included releases with weekly GBP and GBP per order. An order is counted once
per week, and can appear in more than one week; the average is weekly value
per active included order, not necessarily total order value. Completed weeks
with quality exceptions are marked, while partial and unavailable weeks are
omitted. Each dimension in the mix table expands to its ranked breakdown. The
Customer breakdown also charts the weekly top five assigned IDs as a
share of all net GBP, including unassigned amounts. Leaders can change each
week; non-positive totals have no share and credit-driven shares outside
0–100% appear only in the accompanying table.
**Distribution and unusual weeks** compares coverage and outlier counts across
available financial years. Use the financial-year buttons above the comparison
table to switch years; the selected year is highlighted and the selector stays
visible while scrolling on desktop. Select a year to inspect its distribution and
sensitivity; its IQR threshold is calculated from that year's completed,
unflagged weeks, requiring at least four observations. It uses the same
saved-extract EDA calculations as `--eda`: it plots completed observed weeks, marks
statistical outliers separately from data-quality exceptions, and compares
summaries with each flagged-week type excluded. Partial and unavailable weeks
are not treated as zero, and the page does not change the extract. For DEV-7,
week 1 is the IQR outlier candidate and week 34 is a data-quality exception.
Select a distribution point, **Investigate week**, or a completed week number
in the coverage table to trace the total to its saved releases. The week view
shows included, voided and exception-excluded releases, the conflicting main
GBP/void observations, latest row-review evidence, and the largest captured
product/customer-group contributors. Weeks with exceptions open on excluded
releases; other weeks open on included releases, largest GBP first.

Use **Review all saved rows for this release** to record or revisit the
existing row-level decision. A return link preserves the week investigation
context; that context does not filter the record-review page by week.
Record business explanations, such as a closure delaying order entry, through
**Record an explanation**. Notes added from a week investigation are labelled
with its SOI week and saved in the existing append-only extract notes, visible
to everyone with planning view access. There is no separate week-decision
status or automatic modelling treatment.

Resolving an underlying source conflict can make a later reconciled weekly
calculation usable. Merely marking a saved row **Accepted with evidence**
cannot select a value or void status, restore an excluded release, or clear
the current extract's weekly flag. The saved observations and CLI totals remain
unchanged. An explained statistical spike likewise remains recorded; do not
automatically split or remove it.

**Time patterns and lags** compares financial years on a single seasonal chart.
Its heatmap indexes completed, unflagged weekly GBP to the median of
the whole available year. Partial, missing and flagged weeks are marked
separately, and a non-positive median cannot be indexed. The retrospective
median is descriptive, not an input available at a historical forecast cutoff.
The seasonal line chart overlays financial years on a continuous week axis.
Toggle years and switch between net GBP and percentage of each year's median
without reloading. Its typical-profile overlay updates to the median and middle
50% range for the selected years; only complete, unflagged weeks contribute.
Missing and partial weeks leave gaps. Quality-flagged
totals appear as hollow points in GBP mode and are excluded from the indexed
view. The compact heatmap underneath shows every financial week in a single
row per year. Hover or focus a cell for its value, or select it to investigate;
indexed percentages are also available to screen readers.
Use the year buttons in **Weekly values and coverage** to see exact dates,
amounts and coverage status for the selected year.
Week 53 does not exist in every year; configured shutdowns are not a complete
historical calendar. Select a week to investigate its releases and record an explanation.
The 52-week lag profile compares correlations and pair counts with and without
unusual weeks. Both views exclude partial, unavailable and quality-flagged weeks
and pair observations by exact calendar distance, including across year
boundaries. Hover over a lag to see its value and pair count. The profile's
52-week lag is an exact 364-day offset; the year benchmark below matches the
financial week number. Outlier sensitivity uses retrospective per-year IQR
candidates; neither view changes the saved extract.

The benchmark highlights the lower mean absolute error, if there is one, and
compares the same financial week last year with the previous week on identical
eligible targets. It matches financial week numbers, not a fixed
52-week offset; week 53 has no counterpart in a 52-week year. Both methods
require complete, observed, unflagged target and predictor weeks. Scores are
development evidence from the current capture, not historical as-of or holdout
results. The shutdown labels are not a complete historical closure calendar.
Use **Feature decisions** to record candidate inputs for the selected extract.
For each, choose test, defer or reject and record coverage and stability,
supporting evidence, availability at the forecast cutoff, cutoff details and
rationale. Candidate names are trimmed and matched case-insensitively within
the extract. Updates append a new decision and retain previous evidence; a
stale update must be reviewed again. Links lead to saved evidence, but text
references are not automatically verified. Users with `view_planning` can
read decisions; `manage_planning` is also required to record them. Do not
include customer or personal details. Decisions are manual documentation:
they do not approve data, add features to experiments or configure models.
Apply the feature-decisions migration before opening the updated workflow.
Select anywhere on a navigation card to open it.
Forecasting and monitoring are separate planned stages.

## Browser model experiments

Open **AI Tools > Model Experiments** and choose a saved extract. Users with
`view_planning` can view saved runs; starting one also requires
`manage_planning`. Apply the database migration and install the optional
forecasting requirements in the development application's environment before
starting a run. This legacy comparison is disabled in production; use
**Model research** for rolling experiments.

The comparison uses all completed financial weeks in the saved extract and
the same modelling calculations as the CLI history comparison below. Choose a
saved run, sensitivity, financial year and method to inspect scores, predictions
and the largest errors; those weeks link back to the saved release investigation.
New comparisons include two otherwise identical gradient-boosting models: four
prior weekly values alone, and those values plus the target's financial week
number (1-53). The calendar value is known before the target week. Compare the
two on the same target weeks overall and by financial year; no tuning or
seasonal transformation is performed. Earlier saved runs remain viewable but
do not contain the new comparison.
Results, extract hash, settings, package versions and hashes of the source
files observed during execution are saved. These hashes are not a code revision,
and no fitted model is saved. Earlier CLI results are not imported.

Open **Performance history** from **Compare models** to compare two saved
completed runs, including runs from different extracts. Choose a method for
each side and a shared sensitivity. The matching-target table scores only
weeks present in both runs with the same actual GBP; changed actuals and
non-overlapping weeks are counted separately. If analysis rules differ, the
matching-target scores are not shown. The full-run scores are also shown for
context but may cover different weeks. Follow the run links to inspect each
extract hash, settings, package versions and code hashes before attributing a
difference to a model change: matching actuals do not establish that the
training data or model configuration were identical. Runs are development
evidence, not a prospective holdout. The page can also compare two methods in
one run, and reports when an older run lacks a selected method.

Only one experiment can be active across application workers. A background
thread runs the comparison and may be interrupted by a worker restart; there
is no automatic retry. After six hours, starting another run marks the old
active run failed. Reload the page to check status. This is development
evidence from one capture, not a held-out evaluation or production forecast.

### Customer changes and shutdown coverage

Open **Customer changes** from Tune models or the Explore intake tabs
navigation. Select two disjoint sets of captured customer IDs, labels, review
dates and two user-supplied effective change dates. This is a descriptive
investigation of possible demand-level changes, not customer/group forecasting
or an automatic adjustment to training data.

The review shows weekly net GBP contributions from the two sets, remaining
assigned customers, unattributed releases and the company total. Contributions
reuse the release-level main-observation and void rules and reconcile to the
company total. Current Planning membership is not applied historically.
Before/between/after summaries use complete, observed, unflagged weeks wholly
inside each period. Weeks spanning change dates are excluded. Differences in
season, price, coverage and product mix remain confounders; these GBP changes
are not quantity changes or causal estimates.

A zero contribution means no included value was attributed to that set in an
observed company week, not independently verified zero customer demand.
Unobserved company weeks remain unavailable. The shutdown panel uses a
selected completed rolling run's event snapshot and saved exclusions across
its full evaluation period, independently of the customer-review date range.
It distinguishes raw source-row counts, observed releases, weekly actual
availability and scoring eligibility. A missing actual can also invalidate
later origins needing four consecutive lags.

Bookmark the resulting URL to reopen the selections, or use **Save as extract
note** to preserve user-supplied context and an evidence link in the application
database (`manage_planning` required). Customer-specific commercial context
belongs in approved local records, not public repository examples.

No source rows does not prove a genuinely zero-intake week. Confirm query
coverage and an independent count/value report before any deliberate zero
labelling. Bank holidays may affect order entry but do not establish coverage;
confirm the relevant calendar before testing holiday/working-day features.
This review applies neither zero filling nor bank-holiday adjustments.

### LIVE research worker

DEV verifies software changes using the local runner. In LIVE, users with
`view_planning` can read results. Existing planning managers (`manage_planning`
as well) can check run sizes, queue rolling experiments, cancel waiting runs,
record decisions and shortlist configurations. Only extracts labelled `LIVE`
are eligible. DEV runs and shortlists are not copied into LIVE.

On the Linux host, use the updated [deployment script](../../../deploy.sh).
The worker account must be able to run the application virtual environment and
read `planning_app/.env`, which must point to the same production database as
the web service. Settings defined only in the web unit are not inherited.

- **Install just the worker:** Create a dedicated non-root system account (for
  example, `useradd --system --user-group --no-create-home --shell /usr/sbin/nologin planning-research`
  if the account does not exist). Grant that account the required path access and
  read access to `.env` without making it public. From a checkout that already has
  its forecasting requirements installed, run
  `./deploy.sh --install-research-only planning-research` with deployment
  privileges. This uses the named account's primary group and does not pull
  code, install dependencies, migrate the database, or restart `planning.service`.
  This is the option to use if `planning.service` runs as root.
- **Install during a normal deployment:** If `planning.service` already specifies
  a non-root `User`, `./deploy.sh --install-research --no-logs` uses that service's
  identity and also restarts the web app.

Both options write, enable and start `planning-research.service`. Subsequent normal
deployments restart it if enabled. Use systemd drop-ins for local limits.
The service runs `flask --app wsgi:app forecast-research-worker` with
`FLASK_ENV=production`, not another HTTP server or scheduler. It polls the
existing database queue every ten seconds when idle. No schema change is
needed. One fit job runs at a time, at lower CPU priority with a one-core
quota. The web app still validates inputs and estimates work. The processes
share the host's RAM, disk and database; check utilisation before large runs.

Check the service with `systemctl status planning-research.service --no-pager`
and `journalctl -u planning-research.service -n 50 --no-pager`. To verify, use
an existing waiting run (do not queue it again), or queue a small Explore run
on a LIVE extract. Check that it moves from waiting to running to completed and
that the issued log is unchanged. Without a worker, jobs stay queued.
**Model research** opens the experiment log. Use **New experiment** to configure
a run, or click a log row to view its progress, results or failure. **Revise**
copies settings into a new experiment without changing the saved run.
The sub-menu highlights the current view; links to other areas are under
**Related AI Tools pages**.
Customer and group choices load when you open **Forecast target**,
**Build the company total from parts**, or **Split out specific customers**.
The web process caches choices per saved extract. Revising a run with a
specific target or split customers shows the saved selections immediately.
The form follows six numbered steps. Review **Advanced modelling** before
**Check and run** if you need to change the target, aggregation or scenario.
Its panels separate what is scored (**Forecast target**) from how the
whole-company total is built (from parts or by splitting out specific
customers). Growth scenarios and the tuning metric have their own panels.
The selected run page checks status every five seconds while visible, showing
queue position, the current step and the last milestone as applicable. The bar
counts completed evaluation blocks, not elapsed time. After five minutes without
a milestone it warns that a fit could still be running; it does not mark the run
failed or release its slot.
Users with manage planning permission can select **Cancel run** on a waiting
or running experiment and optionally record why. Waiting runs are cancelled
immediately; running experiments release the slot when the worker reaches its
next checkpoint. For a quiet run whose worker has actually stopped, use
**Release a stopped run** and confirm the worker is no longer processing that
experiment. This frees the slot without waiting six hours but does not stop a
fit that is still running. Reasons are kept on the run and in the audit log.
Deploy between jobs: a normal service stop interrupts the current experiment
and marks it failed for resubmission. Waiting jobs survive. After a hard
crash the existing six-hour stale-run check releases the slot. Neither
shortlisting nor completing an experiment changes Monday issuance.

### Configurable rolling tuning

Open **AI Tools > Model research** on a saved extract.
New runs use a configurable rolling evaluation, not the original fixed
December experiment. Starting a run requires `manage_planning` and uses the
one-experiment queue.

Controls include earliest training date, first tuning origin, evaluation
start/end, expanding or fixed-length training history, forecast horizon and
retraining interval (both 1-13 weeks), models/features, WAPE or MAE selection,
parameter candidate lists and a maximum fit budget. The default uses 2021
onwards for training, 2023 onwards for tuning origins, and 2024 through the
week before the sealed window for evaluation, with 12-week forecasts and
retraining every four weeks. Confirmation uses the sealed 26 weeks.

For each evaluation **calendar year**, select parameters on earlier rolling
forecast blocks that finish strictly before that year's evaluation begins.
Then fit at each evaluation origin on actuals strictly before that origin.
Later leads in a block use predictions, not future actuals. Training can
incorporate earlier evaluation actuals at later origins; subsequent years'
parameter selection can also use those earlier years. This is a retrospective
development exercise, not an untouched final holdout. Early years provide
training history rather than in-sample performance claims.

Step **2. Models** separates what is fixed from what is being tested.

- **Core models** are locked and always run: previous week, recursive
  four-week mean, same week last year, the live SARIMA and live gradient
  boosting specifications, and the derived growth and combined methods.
  Research refits the live specifications as fixed candidates on historical
  origins. These are replicas, not the actual forecasts issued at the time.
- **Your model configurations** are the challengers. Choose a type under
  **Add model** (gradient boosting, SARIMA/SARIMAX, Auto ARIMA, linear
  regression or ARIMA), name it, set its values and **Save configuration**.
  Saved configurations appear in a review table with their settings and
  candidate count; **Edit**, **Duplicate** or **Delete** any of them before
  running. Several configurations of the same type are separate methods
  (saved as `sarimax#1`, `sarimax#2`, ...) and are scored side by side under
  their own names.
- Each setting holds one value or a short list. One value everywhere is a
  **fixed** configuration, scored as it stands. Several values make a
  **tuned** configuration: the Cartesian grid is searched on earlier rolling
  weeks only, then the winner is scored. Steppers, **Add value** and
  **Spread** (evenly spaced values between two limits) edit the lists, limited
  to 8 values per setting and 32 combinations per configuration. All boosting
  configurations use the fixed random seed 42.

**Shortlisting for live consideration.** Below a completed rolling run's
scorecard, enter a reason and choose **Shortlist** for an individual scored
configuration. The shared shortlist for this environment in **2. Models** links to
the source run, including its target, inputs and evaluation weeks. Unlike
**Revise**, it adds just one model to the current draft:

- **Use original recipe** restores the candidate lists for fresh tuning.
- **Use final settings** fixes each parameter at the last evaluation fold's
  selection. The displayed source WAPE and MAE belong to the rolling recipe,
  not an independent test of that fixed choice. Auto ARIMA still searches
  orders within the fixed limits.

Review the inputs and dates, then **Save configuration**. Do not backtest a
fixed choice as unseen evidence on weeks that informed its selection. A new
extract can overlap earlier evaluation weeks. Remove a shortlist entry on its
source run; this does not delete scores, change decisions or promote a model.

**Auto ARIMA** (pmdarima 2.1.1) searches non-seasonal ARIMA orders by stepwise
AIC, AICc or BIC at every refit, up to the maximum p, d and q you set. The
annual cycle enters as Fourier sine/cosine pairs on the financial-year
position, alongside the shutdown and promotion flags used by SARIMAX; a full
52-week seasonal auto search was too slow for rolling refits. The orders
chosen for the next forecast are saved with the run. Each fit takes seconds,
so keep the retraining cadence coarse while exploring.

Results compare the best live replica with the best research alternative
on identical weeks. Use **Explore** to choose a challenger, then record the
choice before a **Confirm** run. The experiment log flags overlapping
evaluation ranges across extracts, including queued and running experiments.
A new extract may reuse most of the same weeks, and the absence of a log
entry cannot rule out earlier work outside the application. Treat choosing
the best result on the confirmation weeks as further selection, not an
independent test. Older runs saved one shared `boosting`
grid or searched the live models directly; **Revise** converts those searches
into configurations so the core stays locked. The generated settings JSON is
saved with the run and shown under step 2 for the report appendix. The fit
budget is capped at 10,000 fits and is checked conservatively before
queuing; SARIMAX, Auto ARIMA and larger grids can still be slow. The
interface preserves submitted controls and reports invalid dates,
unsupported event features or excessive work without creating a failed
background run.

Previous week, recursive four-week mean and **same financial week last year**
are evaluated on the same origin-target pairs as every successful model.
The seasonal baseline requires a usable prior actual inside the configured
history window; missing week 53 is not substituted with week 52. This common
eligibility can remove additional targets and the exclusions are listed.
Missing or flagged actuals are excluded, never filled with zero. Models still
need at least 20 usable four-lag training rows and four consecutive prior lags.

Results show WAPE, MAE and signed mean bias overall, by target calendar year,
recorded-shutdown overlap versus no shutdown recorded, and forecast lead.
Shutdown breakdowns use all scopes in the saved calendar, even if event
features are off; an overlap is not necessarily a company-wide closure.
No shutdown recorded is not confirmed ordinary trading. Counts show both
origin-target pairs and unique target weeks: horizons longer than the
retraining interval count multiple forecasts of a target, while shorter
horizons intentionally leave gaps. Scores pool errors, not averages of yearly
WAPE percentages. Undefined zero-denominator WAPE and empty groups display
as unavailable.

Candidate fit failures are shown and cannot win on partial tuning results.
If a model/variant fails evaluation in any year, it is excluded from all
aggregate comparison scores rather than scored on a smaller favourable set.
Next development forecasts use the latest fold's selected settings, refitted
on history before the first week after the extract's last completed week.
Settings, candidate scores, origin-target predictions, exclusions, events,
source hashes and package versions are saved with the run; fitted models
are not. Existing runs retain their original format and results.

To test shutdowns, add gradient boosting configurations with the
**seasonal cycle** and **business events** inputs, then enable recorded
shutdowns.
Review the shutdown and year/lead breakdowns as well as overall WAPE.
Each selected event type needs historical training examples before selection
in every evaluation fold. A future promotion alone cannot establish its
effect; add verified historical examples or explicitly leave promotions off.
Some early tuning origins may still have no event training examples; this is
reported rather than represented as a learned event response.

### Top-five customer forecasting comparison

The optional **Top five customers plus remaining business** control tests
separate customer forecasts summed back to company net GBP. It is off by
default; old saved runs remain unchanged. This is not a quantity forecast or
an automatic application of customer transfer/exit dates.

For a first bounded comparison:

1. Keep the existing training, tuning, evaluation, horizon and cadence settings.
2. Add a gradient boosting configuration with the **seasonal cycle** inputs.
3. Choose that configuration in the customer comparison dropdown; it is also
   scored company-wide, so the summed total is compared like for like.
4. In its editor, start with trees 30 and 100, learning rate 0.05, depth 2 and
   minimum leaf 3 (the defaults). The fixed random seed is added automatically.
5. Use a sufficient fit budget (for example 4,000 with the default dates and
   four-week cadence); the preflight reports the exact conservative bound.
   Compare **Top five + remainder (sum)** with the tuned company model and
   seasonal baseline overall, by year and lead, not just its best period.

Captured customer IDs are ranked by summed recorded net GBP in complete,
observed, unflagged training weeks strictly before the first scheduled tuning
origin, respecting the initial fixed-window boundary if enabled. Exactly five
positive-total customers are required; ties use ID order. Their identities
are frozen for all tuning, evaluation and future forecasts. This stricter
boundary prevents selecting identities with later tuning outcomes as well
as later evaluation outcomes. They may not be today's top five. The saved
ranking period, IDs, values and net-GBP share let the user check concentration
rather than assuming an EDA percentage applies to this measure and period.

Each selected customer is one stream. All other customers, new entrants and
missing/conflicting customer attribution stay in a sixth **remainder** stream.
Date-keyed contributions reuse the same main-release/void aggregation and
reconcile exactly to company actuals. An absent contribution is represented as zero
only in an observed company week; this does not independently verify customer
coverage. Missing company weeks remain missing and flagged weeks remain
ineligible. Current Planning groups and target-week mix are not model inputs.

Every stream uses the same boosting candidate grid and independently selects
parameters on earlier forecast blocks before each evaluation year. Selection
uses MAE, which is defined even for zero-intake periods; on identical
nonzero-denominator actuals it orders candidates the same way as WAPE.
Comparison targets and recursive leads are identical to the company methods.
Customer-event effects are not applied to these event-free models. Six-stream
candidate, evaluation and final fits count against the budget.

Results retain per-stream baseline and learned scores/predictions, candidate
scores, selected parameters and next-forecast components. Company metrics use
the sum of predictions, never an average of customer WAPEs. Summed
previous-week, recursive four-week mean and seasonal-naive baselines must
match their company equivalents within GBP 0.000001; these linear methods
cannot demonstrate an aggregate segmentation gain. The separate nonlinear
boosting sum is the architectural comparison. If a stream's evaluation fit
fails, its learned comparison and the sum are omitted across every year and
the error is shown, never scored from incomplete components. A failed future
component similarly prevents a summed future forecast.

### December 2026 tuning experiment

The original fixed experiment, retained for older saved runs, was scoped to
an extract captured on 1 December 2026, such as `DEV-12`. Its historical design
and results must not be reinterpreted as the new rolling evaluation.

The existing comparison uses expanding one-week-ahead evaluation, not a fixed
percentage split. The tuning experiment selects settings on rolling targets
from January 2025 through June 2026, then compares them with the default
settings, previous week and the four-week average on July-November 2026.
Each target uses only earlier weeks, with at least 20 four-lag training rows.
Later targets can use earlier actuals from the same period. These dates were
already inspected in development: the latter period is reserved from this
parameter selection, but is not an untouched final holdout. Missing, partial
and quality-flagged weeks are not filled; targets and four-lag windows that
touch them are excluded. Retrospective IQR outliers are not removed.

The fixed, bounded search tests linear regression with and without an
intercept; ARIMA(1,1,0), (0,1,1) and (1,1,1); and several tree, depth, leaf
and learning-rate settings for each gradient-boosting feature set. In addition
to raw financial-week number, a separate seasonal variant uses sine and cosine
of position in the financial year, accounting for 52- and 53-week years. This
allows year-end and year-start to be close in feature space; it does not prove
that a seasonal effect exists or guarantee improved accuracy.
Candidates that fail a fit are shown as failures and cannot win on a partial
score. Validation selection uses WAPE; the reserved comparison also shows
MAE and bias. The run saves settings, scores, extract identity, package
versions and source hashes; it does not save a fitted model.

For December, each selected model is fitted once using the completed history
available at capture. It forecasts the week starting 30 November and then
recursively forecasts the four December-starting weeks; later lag inputs are
model predictions, not future actuals. The first week was already partial at
capture but its partial actual is not used. These are whole financial weeks,
including days outside December, not a calendar-month total. The one-week
comparison does not measure recursive multi-week accuracy. Historical event
coverage remains unverified, and the forecasts
are development examples—not issued forecasts or planning recommendations.

Later versions of that fixed experiment also compare lag-only, raw-week and cyclical-seasonal
boosting against recursive baselines over five weeks around each December in
2022-2025. All methods are scored on the same available actuals; missing or
flagged targets and insufficient-history years are listed explicitly. This
is a retrospective feature comparison, not tuned historical holdout evidence.

### Shared business-event calendar

Open **Business events** from Tune models to record shutdowns and promotions
with inclusive dates and a company-wide, customer, Planning group or Epicor
group scope. Open **Add business event** and choose **Applies to** to show the
matching customer or group field. Scope choices come from current local sales
orders and Planning groups, not historical group membership. The active list
includes past events still available to forecast runs. Edits replace an event
with a new version; replaced and retired events are in **Event history**.
Record an evidenced known-from date
where available; entry timestamps and user-entered known-from dates do not
prove that a past forecast had that information.

Select shutdown and/or promotion features when starting a tuning run. The
active event calendar and selections are snapshotted when queued, so later
edits do not change the run. The old December experiment required an event
overlapping a usable pre-July 2026 training row; new rolling runs check event
training coverage before each evaluation fold's selection. The additional
company-wide boosting variant uses the same lags and seasonal cycle as the
event-free seasonal model, plus counts and total overlapping event-days by
event type and scope. Overlapping events can contribute multiple event-days;
these signals are not estimates of affected demand or evidence of causality.
Default settings and separately tuned settings are compared on the same
eligible target weeks. The older fixed year-end comparison remains event-free;
new rolling evaluation includes selected event models across the configured
years and horizon.

This is a hindsight-informed exploratory test: the snapshot may include
events entered or revised after historical targets and after the extract date,
even if a known-from date is supplied. No event recorded does not prove no
event occurred. Forecast weeks list overlapping recorded events; an event
does not force a zero or other automatic adjustment. Older run-level shutdown
annotations and predictions remain unchanged. These scoped event indicators
do not themselves create customer/group forecasts. The separate optional
[customer forecasting comparison](#top-five-customer-forecasting-comparison)
is event-free; historical Planning-group forecasts remain unimplemented.

## Reproduce the weekly GBP review

From `planning_app`, with the project's Python environment active:

```powershell
python -m scripts.weekly_intake_review --db .\instance\planning_dev.db --extract-id 7 --output .\data\va05-weekly-net-gbp-dev-7.csv
```

Use the local SQLite database containing the saved extract. `DEV-7` is the
development capture used by the current browser EDA; the initial benchmark was
first run against `DEV-6`. Extract IDs differ by environment. The command opens
SQLite read-only, compares the Python result with independent SQL over the
saved observations, and writes a CSV only if the totals agree. It verifies an
existing identical CSV without overwriting it. Keep the CSV in the ignored
`data` directory or another approved local location.

The command reports previous-week MAE, WAPE and bias with and without
flagged weeks. Partial weeks are not exported, and missing weeks are not
replaced with zero or bridged when computing forecast errors.

Append `--compare-lookback 4` to compare last week's intake with the average
of the previous four weeks. Both methods are scored on the same target weeks,
using only observations before each target. The command lists the scored
weeks and the three largest previous-week misses. The sensitivity comparison
omits any target or lookback window containing a flagged week. This is a
development comparison, not a held-out evaluation.

Append `--experiment` to run a one-week-ahead development comparison of
previous week, the previous-four-week mean and a one-lag ordinary least-squares
regression. The regression is refitted at each target using adjacent prior-week
pairs available before that target, with an expanding history and a fixed
minimum of eight training pairs. The minimum is a starting rule, not a tuned
parameter. No external modelling library is required.

The report lists each target, forecast and training-pair count, and scores all
three methods on identical targets. It repeats the experiment excluding
quality-flagged weeks, IQR outlier candidates, and both. Excluded weeks cannot
appear in a target's four-week window or either side of a regression training
pair. Outlier candidates are identified from the full development series, so
this is a retrospective sensitivity check, not a real-time outlier rule. The
final section compares all scenarios on their common target weeks. Missing or
partial weeks are never filled or bridged; an insufficient or constant training
predictor is reported rather than silently replaced by another model.

All results are development evidence from a single capture, not a final
holdout or historical as-of backtest. The report does not save a model, issue
forecasts, or change the extract. Preserve the output locally if needed, along
with the code revision and verified CSV, which records the extract content hash.

For the optional multi-model comparison, install
`python -m pip install -r .\requirements-forecasting.txt` into a development
environment, then run:

```powershell
python -m scripts.weekly_model_comparison --db .\instance\planning_dev.db --extract-id 7 --output .\data\va05-weekly-net-gbp-dev-7.csv
```

This compares the previous-week and four-week benchmarks, one-lag linear
regression, ARIMA(1,1,0) without drift, and gradient boosting using four lags,
both without and with the target financial week number.
For numerical stability, ARIMA is scaled by the largest absolute available
prior value (with a minimum scale of one) and converted back to GBP for scoring.
Its fixed optimizer is Powell, with at most 500 iterations.
All methods use common target weeks, with at least 20 complete prior four-lag
training rows. Each fit uses only earlier observations. ARIMA retains gaps and
excluded weeks as missing observations, not zeroes; linear and boosting rows
touching them are omitted. The quality and retrospectively identified outlier
sensitivities apply to both training and target/lookback windows. Outputs include
the target weeks, predictions, training-row counts, package versions, MAE, WAPE
and bias. These fixed starting settings are not tuned; failed model fits stop
the report rather than silently substituting another forecast.
By default the comparison uses SOI 2026, as before. To compare all financial
years in a saved extract, supply `--history` and a separate output CSV:

```powershell
python -m scripts.weekly_model_comparison --db .\instance\planning_dev.db --extract-id 9 --output .\data\va05-weekly-net-gbp-dev-9-history.csv --history
```

The history CSV is independently checked against the saved observations and
identifies weeks by start date and financial year. Partial weeks are omitted;
unavailable completed weeks remain missing. Each financial year's IQR outliers
are identified retrospectively for sensitivity, not as a real-time rule.
Compare metrics by year as well as overall. A broader saved extract does not
establish source completeness, historical as-of accuracy, or a final holdout.

Append `--eda` for weekly coverage, distribution, outlier candidates,
early-versus-late mean, lag correlations, and the same four inclusion
sensitivities shown in the browser. The clean reference excludes partial,
unavailable, and exception weeks; comparison rows show the effect of retaining
or excluding each flagged-week type. Lag pairs use financial week numbers
rather than closing gaps by shifting rows. A possible shutdown is a label, not
a reason to discard a recorded total.

Append `--mix` for model, size within model, production size within model,
Epicor customer-group and customer-ID profiles. The command checks each breakdown against
weekly GBP and release counts, then reports unresolved labels, concentration,
category activity and the main contributors to the peak week. Save a new
VA05 capture for size and customer group. Older captures report unavailable
dimensions without reading live rows. Keep detailed category results local.
The **Product and customer mix** table in **Weekly intake** shows
the same coverage, activity and concentration metrics for the saved extract.
Partial weeks are excluded; dimensions absent from the capture are marked
**Not captured**. Expand the customer breakdown to see all included customers
by saved ID, name, value and activity. New captures save customer names; older
captures show clearly labelled current names from local operational orders.
Names that are missing or conflict are not guessed. Customer IDs and names may
identify individuals and require appropriate access and retention controls.
When comparing with an older capture that lacks names, suggestions compare the
other saved evidence; when both captures have names, names must match too.

## Prepare data

AI Tools displays dates as `DD/MM/YYYY` and timestamps in the same format
with a local 24-hour time. Saved extracts and CSV exports keep their ISO dates.

Open **AI Tools > Prepare data** at `/ai-tools/data-readiness`.
Viewing requires `view_planning`; capture and review also require
`manage_planning`.

Before deploying the adjustment and exclusion workflow, back up the configured
database and run `flask db upgrade` from `planning_app` using the target
environment. Apply all migrations before serving the updated application.

The current-import readiness section uses **Epicor order date** for Project 1.
It counts releases with missing or inconsistent order dates separately from
releases with consistent dates inside or outside the verified SOI calendar.
This checks date coverage, not complete weeks or usable GBP. Customer received
date remains a timing diagnostic and is never substituted for order date.
These checks do not change saved extracts or their findings.

1. Expand **Save a new extract**, choose inclusive Epicor order dates and
   select **Save extract and check**. This saves observations from the current `bskyVA05v1` import and
   does not fetch Epicor. Releases with missing or conflicting order dates
   are saved separately for review, not counted in the period.
2. In **Review data**, open **Check coverage**
   to check the whole saved period and drill into releases. Partial boundary
   weeks can be inspected but are excluded from completed-week summaries;
   gaps are unavailable, not zero. Older captures have no selected range
   and show coverage inferred from the saved dates and capture time.
   Inspect findings and their affected records. Switch between all records,
   records with findings, and findings without review evidence. Select a
   finding type, or click an item in **Findings by type**, to focus
   on that kind of issue. To see the job and assembly rows together, select
   **View all rows for this release** on a saved row. Use **All saved rows**
   to browse releases that don't have findings.
   The active filters are shown above the rows. Remove one at a time or use
   **Clear all filters** to show all saved rows. A GBP group depends on the
   nonpositive GBP finding and is cleared with it. Week investigation context
   and the selected page size are retained.
   The findings summary shows how many affected rows have a saved review
   outcome for each finding. Select **not reviewed** to open the remaining
   rows. The row highlights show red for rows still needing review, amber when
   all affected rows are reviewed, and green when there are no affected rows.
   Reviewed does not mean accepted or corrected; these colours indicate review
   progress, not the severity or resolution of a finding.
   On the original capture, **Planned rows** counts distinct affected rows
   covered by active corrections or exclusions, including order-wide date
   corrections. A planned adjustment may not address that finding, and only
   takes effect in a separately created adjusted extract. Counts can overlap
   between finding types; cleared or merely suggested adjustments do not count.
   Selecting the nonpositive GBP finding shows a breakdown directly above the
   saved rows. It splits
   flagged rows into consistently void zeroes, consistently non-void zeroes,
   negative GBP, and conflicting or incomplete main observations. Select
   a group to filter the saved review list, or open a release to compare
   saved GBP and void observations. Bulk review and worklist exports apply
   to the selected group across all pages. Choose **All groups** for the
   whole finding. The breakdown also shows the latest review outcome
   counts for each group across all pages; select a count to filter the
   rows by that outcome. The saved-records table has one set of column
   headings; smaller screens have a horizontally scrolling table.
   The order key remains visible while scrolling sideways. Use **Review** to
   see its record context and full findings alongside review evidence.
   Planning adjustments are grouped separately below them.
   Choose 25, 50 or 100 rows per page and use **Previous** and **Next** to
   navigate; changing filters or page size returns to the first page.
   Managers can download CSV worklists for **Not reviewed**, **Needs
   investigation**, and **Source correction required**. The links at the
   top under **Correction worklists and new capture** cover the whole extract; the finding links cover that finding or
   selected GBP group. Worklists use the current outcome, not the history.
   Once source corrections are available
   in Planning, prefill the same dates and explicitly save a new extract.
   The previous extract and its review evidence are preserved.
   To set a review outcome across all pages, select one finding without a
   release filter, expand **Set review outcome for … matching rows**, select
   an outcome, enter a shared reason and confirm the count. To leave prior
   outcomes untouched, filter to **Not reviewed** first. Otherwise the new
   outcome becomes current, and earlier decisions remain in the history.

3. Use the model name and its current Product categories assignment as context
   where captured. Verify whether the VA05 model identifies the individual
   assembly; a category does not decide which work to count.
4. Record an outcome and supporting evidence. Later reviews append to the
   history; they do not overwrite earlier decisions. Use the status counts
   on **Review data** to filter by the latest outcome. Accepted with
   evidence is a review decision, not approval for training. On this page,
   expand only the rows you need. Draft different outcomes and evidence for
   multiple rows on the current page, then choose **Save drafted reviews**.
   The batch saves together without reloading. Save drafts before changing
   filters or moving to another page.
   To give selected rows the same outcome, tick rows with findings, enter an
   outcome and reason in the selection controls, then choose **Save selected
   reviews**. **Select all rows on this page** selects only rows with current
   findings. Selection is limited to the current page; existing outcomes
   remain in review history. Save individual drafts on those rows first. Use
   **Back to review controls** below the rows to return to the selection and
   draft controls without losing the current page's selections.
   To reuse a decision, tick **Remember this decision for matching future
   extracts** when saving it (also available for a shared finding review).
   Existing decisions can be saved again with this option. On a later extract,
   **Previously reviewed** highlights unreviewed rows with matching evidence.
   Open a row, check the earlier outcome and reason, then choose **Use previous
   decision**. Alternatively select earlier decisions and choose **Apply
   selected previous decisions**. Each action appends a
   new review linked to its source; it also remains eligible for future
   suggestions. To stop remembering a review in that extract, save a new review
   for that row without the checkbox. More recent matching reviews in other
   extracts remain independent.

   Matching is deliberately strict: the source and rule version must match,
   and capture environment must match, as must every captured row and its findings for the whole order, apart from
   local row IDs and import timestamps. Incomplete release keys and indistinguishable
   duplicate rows are not matched. Changed values, additional findings, different
   capture fields or a different selection of order rows require a fresh review,
   except that customer names are compared only when both captures contain them.
   A suggestion is not a review until confirmed; a row's outcome still covers
   all its findings. No source data or forecast inclusion is changed.

   For historical values that cannot be corrected in Epicor, open **Planning
   adjustment for this release**. Managers can exclude the whole release or
   specify replacement quantity, GBP value, void status, order date and/or
   required ship-by date, with supporting evidence. Quantity and GBP replace
   main-row values; void and ship-by apply to all rows in the release. An
   order-date correction requires an explicit choice between this release
   and all captured releases on the order. The latest adjustment replaces the
   entire previous adjustment for that release; include every correction still
   needed. The form shows captured values from the selected row for reference,
   not as corrections; other rows can differ. An active adjustment is prefilled
   for editing, including its evidence, which should be reviewed and updated.
   Clear an adjustment to stop applying it. Previous decisions remain
   in the adjustment history.

   To exclude individual saved rows instead of a whole release, select rows
   on the current page and use **Advanced: exclude or restore selected rows** with shared
   evidence. Only the selected observations are excluded; other rows in the
   release remain. The same control can restore previously excluded rows.
   Row exclusions are specific to this capture and never apply automatically
   to later captures. A later capture can suggest an earlier exclusion when
   the complete saved row values and findings match uniquely within the order
   in both captures (ignoring local row ID and import timestamp, and customer
   name when either capture lacks it), with the same
   source, rules and environment. Filter by **Row exclusion suggestions** to
   find matches across the extract, including rows without findings. Open
   the marked rows, inspect the earlier evidence and select suggestions on
   the current page to confirm together.
   A confirmed exclusion keeps a link to the earlier evidence. A newer
   matching restore suppresses older suggestions. Identical ambiguous rows,
   changed rows and removed rows are not suggested. Review the resulting
   findings and release totals carefully.

   Under **Planning adjustments**, review the active decisions and confirm
   **Create adjusted extract**. This creates a separate, retrospective saved
   extract with recalculated findings and links to the original and the exact
   decisions used. The latest review outcome for a surviving row carries
   forward with its original reviewer, date, evidence and a link to the
   original review only when every captured row and its findings on the order
   remain unchanged. The original remember setting is preserved; it is not
   required for this carry-over. Changed orders need fresh reviews, and
   excluded rows have no review in the adjusted extract. Existing reviews
   in an adjusted extract are never overwritten by a carry-over.
   Whole-release exclusions remove all job and assembly rows for the release;
   individual row exclusions remove only the selected observations.
   The original observations, reviews and Epicor data are unchanged. Analysis
   and model comparisons can select the adjusted extract; record which extract
   and hash were used. Later discoveries may not have been known at historical
   forecast cutoffs, so adjusted results are not an as-of backtest. A changed
   order date can move or exclude a captured release from a period; it cannot
   recover rows omitted by the original capture.

   Later captures suggest a prior adjustment only when the captured order,
   findings, source, rules and environment match. Suggestions are never
   applied automatically: inspect the evidence and confirm each one. A newer
   matching cleared decision suppresses older suggestions.
5. On **Review data**, expand **About this saved extract** below
   the review list for assembly guidance and provenance. **Business notes**
   follow these details. Use notes for observations about the extract or a named
   financial week. Notes added from a week investigation receive its week label. Notes
   are timestamped, attributed to the author, and append-only. They do not
   change the saved observations, hash, findings, or row decisions. Do not
   include customer or personal details.
6. Open **Explore intake > Weekly intake** for the selected extract. The chart and table
   use the verified 2026 SOI calendar, show one consistent main value per
   release, and report void GBP separately from net GBP. Partial weeks,
   possible Christmas shutdown weeks, and unavailable values are labelled.
   Extracts without the captured void field cannot run this analysis.
   The view does not fetch Epicor, read live order values, or save a dataset.

EDA uses the immutable extract and does not select training dates. The
existing browser charts and CLI review still use SOI 2026 within the saved
scope; the coverage drilldown works across financial years. Training and
evaluation windows will be chosen at the modelling stage.

Checks distinguish main/no-assembly quantities and values from subassemblies
and report conflicts, missing fields, and date exceptions. New captures
do not flag a release simply because it has multiple rows. Earlier extracts
retain their original findings and evidence; save a new extract to use the
updated checks. The findings summary shows affected rows across the full
extract, not units, money, or review progress. Rows can appear under multiple
findings. The matching-record count reflects the selected filters.

New extracts retain selected keys, customer ID and group, job/assembly links, model names, dates,
quantities, inventory UOM, release values, currency fields, and row import
timestamps. Older extracts without model names remain unchanged and show
that the model was not captured.
Customer names, other personal fields, and operational free-text comments are
not copied. Customer IDs may still identify individuals; use the existing
planning permissions and follow company access and retention policy. Earlier
extracts without customer ID show **Not captured** and are not backfilled.
The saved-row review shows customer ID and group alongside model and both
size fields. Extraction parameters cannot be recovered from the current local table
and are recorded as unverified, not guessed.

Each extract records its capture time/user, selection, fields, rule version,
findings, and SHA-256 hash of source metadata and ordered observations.
It survives operational refreshes. Stored decimal values retain their precision;
missing values remain missing. Review evidence is audited and must not contain
personal details.

The category shown beside a saved model is the **current** assignment and can
change after capture. It is not evidence of historical membership. Models
are matched using the same trimmed, case-sensitive names and blank-name
assignment as Product categories. Category labels do not change checks,
quantities, or forecast inclusion.

Acceptance means a recorded judgement, **not training approval**. No review
automatically corrects, excludes, deduplicates, or changes operational records.
Controlled preparation, reconciliation, and dataset approval remain later steps.
The configured application database holds saved extracts and evidence. Use
separate development and production databases; a deployment does not carry
development extracts or notes into production. Live imports update the local
operational table, not existing saved extracts or their evidence.
Extract references such as `DEV-12` and `LIVE-12` use the app environment
recorded when the extract was saved. Earlier extracts with no recorded
environment appear as `UNLABELLED`; their provenance is not inferred.

Users with `manage_planning` can use **Delete entire saved extract** at the
bottom of the review page. Confirmation deletes all saved rows for that
extract, regardless of filters. Extracts with notes, row reviews, model
experiments or feature decisions are protected.
Deletion is audited and does not change Epicor or operational data. There is
no automatic expiry; agree a retention policy before production capture.

## Product categories

Open **AI Tools > Product categories** at `/ai-tools/models`.
Viewing requires `view_planning`; editing also requires `manage_planning`.

Create categories around work content, then assign exact model names using
individual dropdowns or the checkbox selection action. Click **Save all
changes** to persist pending assignments together.

- Model names are trimmed and case-sensitive.
- Unclassified models can remain unassigned.
- Blank names form one group; its category does not distinguish individual
  parts, replacements, fabrics, or other unnamed work.
- Assigned models must be moved before deleting a category.
- Assignments survive COOIS refreshes.

The summary shows current COOIS job/assembly records and quantity exceptions,
not historical unit demand. Saved-assignment counts can include models absent
from the current snapshot.

Categories describe products. Future forecast configurations will decide
inclusion and grouping independently, allowing different treatment of work
content without changing its labels. Classification does not change existing
capacity-board calculations.

### Setup

Apply the migration using the application's configured environment:

```text
flask --app wsgi db upgrade
```

Migrations preserve model assignments and add separate extract, observation,
row review, extract note, experiment, feature-decision and reusable-review changes. Apply them to the intended environment
before opening Prepare data. They do not capture operational records
automatically.

## Documentation

- [Project approach](approach.md): lifecycle, evaluation, and AI Level 7 report
  evidence.
- [L7 evidence index](l7-evidence-map.md): pointers to project artifacts
  relevant to Method 1 KSBs.
- [Data contract](data-contract.md): definitions, source mappings, findings, and
  outstanding data decisions.

These documents will support the project report with actual findings and the
reasoning behind decisions.
