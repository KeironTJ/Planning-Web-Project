# Forecasting data contract

## Purpose

Defines forecast measures, source mappings, record grain, and data quality
requirements. This technical reference records working measures and source
statuses; a reporting convention does not establish historical completeness
or model suitability. Read status terms as follows:

- **Reporting convention** describes the measure used in current business
  reporting; it does not by itself approve a forecasting target.
- **Current implementation** describes application behaviour, not business
  approval or source validity.
- **Proposed** or **candidate** describes a rule or feature that is not
  approved for use.
- **Unresolved** identifies a question that still needs evidence or an
  accountable decision.

The [project approach](approach.md) records analysis findings and planned work.

## 1. Forecast measures (working definitions)

| Project / measure | Definition | Horizon |
| --- | --- | --- |
| Project 1: incoming orders | Distinct new orders assigned to the SOI reporting period by Epicor order date | Next 12 weeks, as for intake value; Project 1 phase 2, not in the first issued cohort |
| Project 1: intake value and volume | GBP release value and `Release Qty` from imported VA05, assigned to the SOI reporting period by Epicor order date; finished `UNITS` use EA and fabric cuts are typically M | The 11 complete weeks after each Monday issue (7- to 77-day leads). The first cohort forecasts company GBP only; `Release Qty` is phase 2 ([Stage 1](approach.md#stage-1-business-definition-for-the-first-cohort)) |
| Project 2: shipped output value | Value of goods actually shipped, assigned to actual shipment date | Next 12-16 weeks |
| Project 2: shipped output volume | Verified quantity actually shipped, assigned to actual shipment date | Next 12-16 weeks |
| Supporting: unit demand | Units due to ship, assigned to required ship-by date | Weekly planning view |

Project 1 produces AI intake forecasts; Project 2 combines them with the existing
backlog to predict output. Both projects will support planning-app customer
groups, optional Epicor groups, and company totals. Five-plus years of history
has been reported as available; usable coverage remains unverified.

### Intake to shipped output

The Project 1 source is Planning's local VA05 data, refreshed by the Epicor
importer. Published SOI is a reconciliation reference, not the forecast
target. Open-month figures are provisional. A ship-date-only change affects
expected output, not the intake month or amount.

Published SOI GBP includes the weekly VA05-based pivots, a Shop subtotal,
and any manual reporting adjustments. A refreshed VA05 extract alone is not
equivalent to published SOI, even when the reporting dates and financial
calendar match.

The first weekly GBP baseline excludes releases whose VA05 line is marked
void at extraction. The source rows are retained and their excluded value
is reported separately. Missing or conflicting void flags are exceptions,
not assumed to be non-void. This rule describes the current extract, not
the order's status at the time it was booked.

For Project 2, keep later amendments and cancellations separate from the
intake basis. Do not apply a change again if it is already reflected in that basis.
Link each shipment to its order/release and count its actual quantity and
attributable value, including partial shipments. Volume must use verified UOM;
do not combine furniture-unit counts with metres of fabric.
Finished goods awaiting shipment do not count as realised output.

Reconcile opening outstanding value, new intake, amendments, cancellations,
shipped value, and closing outstanding value under a consistent valuation
basis. Reconcile quantities separately by UOM. Net invoiced revenue is not a
forecast measure.

### Supporting unit demand

Sum eligible quantities by current required ship-by week. This measures shipping
volume, not labour or unfinished production; completed but unshipped goods still
contribute.

A release can contain multiple units and appear on multiple job or assembly
rows. The proposed grain for unit demand is one record per release.

Model categories describe work content; each forecast configuration will decide
inclusion and grouping. Names are trimmed and case-sensitive. Blank, null, and
whitespace-only names share one category assignment, which cannot identify
their individual product types.

Job and assembly rows are production detail, not additional customer demand.
Where VA05 supplies release quantities or values, count each consistent
main/no-assembly observation once per release. Missing or conflicting main
observations are exceptions; subassembly values cannot substitute for them.

### Calendar and grouping

Project 1 uses the SOI financial calendar. Epicor order date assigns each order
to a Monday-start financial week, and the SOI calendar assigns that week to a
financial month. Financial months consist of whole weeks and may cross
calendar-month boundaries. The financial year starts on the first Monday of
January. Financial months follow 4-4-5 in each quarter; a 53rd week belongs
to month 12. Applying this calendar to a saved extract does not verify its
historical coverage or reconcile its GBP totals against Finance.

The proposed Project 2 output calendar uses Monday-start ISO weeks, identified
by week-start date, across the 12-16-week horizon. Interpret business dates in
Europe/London and extraction timestamps in UTC.

Use one customer group per record and identical filters for group and company
totals. Unmapped customers remain under `Unassigned`. Save the grouping used:
applying current groups to old records is a current-group view, not evidence
of historical membership.

### Project 1 EDA fields and feature availability

| Field family | Captured source and use | Model eligibility |
| --- | --- | --- |
| Order and receipt dates; financial calendar | Epicor order date assigns the reporting week. Receipt date supports timing comparisons. The verified financial calendar defines period boundaries. | Published calendar fields may be known in advance. Receipt and order activity may be used only from periods available at the forecast cutoff. |
| GBP, quantity, UOM and void status | Stored VA05 release value, `Release Qty`, reported UOM and line-void flag. GBP uses the confirmed net rule. Reporting uses `Release Qty`; finished `UNITS` use EA and fabric cuts are typically M. | Prior-period GBP is a candidate predictor. Keep quantity totals separate by UOM and review source exceptions. Current void flags are not proof of status at past cutoffs. |
| Product model and size | `model`, `size_desc` and `prod_size` as captured from VA05. Size is profiled within model; the two size fields are evaluated separately. | Candidate historical mix features only. Check coverage, cardinality, definition and stability before use. |
| Customer ID and Epicor group | Captured `customer_id` and `customer_group` reflect VA05 at capture, not historically effective assignments. New captures also retain customer names; older captures may lack IDs or names. | Descriptive review context; group is a candidate historical mix feature. The optional segmented rolling experiment uses captured IDs to define reconciled customer target series, not as a future-mix feature. The original company-wide comparison remains unchanged. |

The capture field list is authoritative. Older extracts without a dimension
cannot be profiled for it and are not backfilled from live data. For display only,
older captures with IDs but no names can use clearly labelled current names
from local operational orders; these are not historical values. Mix analysis
uses the same eligible release set as net GBP. Missing or conflicting
dimension labels remain unassigned and their GBP stays in the overall total.
Realised target-week orders, customer mix, model mix and adjustments are not
forecast inputs.

For the one-week-ahead development comparison, the target is total weekly net
GBP. A paired gradient-boosting comparison tests the target financial week
number in addition to prior weekly GBP. Product, size and customer group remain descriptive in this
comparison. Prior-week values reconstructed from one saved capture reflect
what VA05 showed at capture, not necessarily what was known at each historical
forecast cutoff. Record the capture used and retain inputs at issue time for
prospective evaluation.

## 2. Data sources

| Source | Role |
| --- | --- |
| Published SOI intake report | Reconciliation reference; known differences include the Shop subtotal and manual reporting adjustments |
| Order change history, source to establish if needed | Dated amendments/cancellations for Project 2 or unexplained intake differences |
| Shipment history, source to establish | Actual shipment dates, output quantities, and value |
| `bskyVA05v1`, imported into Planning's `sales_orders` table | Project 1 source for order dates, release values, quantities, customers, and model links; historical coverage remains unverified |
| `bskyCOOISv3` | Supporting job/assembly and production context |

COOIS quantities are not additional demand to add to sales releases.
VA05 does not supply a verified month-end snapshot, change history, or dated
shipment detail.

### A. Intake, changes, and shipments

**Default Project 1 reporting date:** `OrderHed_OrderDate` maps through
`SalesOrder.order_date` to `intake_reporting_date`. The August-October 2026 SOI
preparation workbooks use `Order Date` to look up the financial week and that
week to look up the financial month. A manual SOI adjustment may assign a
different period in published SOI, but does not change the Project 1 period.

**Customer receipt date:** `OrderHed_OrderReceivedDate_c` maps through
`SalesOrder.order_received_date` to `intake_received_date`. It records when
the customer order arrived and does not assign the Project 1 reporting period.
The business reports that this field was introduced in 2022, so missing
received dates in earlier history are expected and do not by themselves make
the order-date GBP target unusable. Review post-introduction gaps separately.

**Proposed grains:** reported intake at order-line or release grain, as supported
by the source; subsequent change event; shipment detail. Preserve
order/line/release links where available and a unique event or shipment-line key.

| Dataset fields | Use |
| --- | --- |
| `order_num`, `order_line`, `release_num` | Link intake, changes, and output |
| `intake_reporting_date`, `intake_value_gbp` | Financial period assignment and VA05 release value in GBP |
| `intake_received_date` | Customer receipt date, retained separately |
| `intake_qty`, `amendment_qty`, `cancelled_qty`, `quantity_uom` | Reported intake and quantity changes in verified units |
| `event_id`, `event_type`, `effective_at`, `available_at` | Identify changes and when they were known |
| `amendment_value_gbp`, `cancelled_value_gbp` | Signed amendments and cancelled value under agreed rules |
| `shipment_id`, `shipment_line_id`, `actual_ship_date` | Identify output events and periods |
| `shipped_qty`, `quantity_uom`, `shipped_value_gbp` | Actual shipped volume and its attributable value |
| `customer_id`, `epicor_group_code`, `model`, `part_num` | Attribution and product mix |
| `currency`, `valuation_basis`, `conversion_rate` | Reconcile values consistently |

Release schedules must not duplicate order-line intake. A current value already
net of changes must not have those changes deducted again. Historical periods
derived from current VA05 rows reflect the state at extraction, not what was
known or recorded at month-end. Record the extraction date with the series.
Order counts use distinct order numbers, not line or release counts.

Current candidate mappings:

| Source field | Intake use / remaining check |
| --- | --- |
| `OrderHed_OrderDate` | Selected date for Project 1 SOI reporting periods |
| `OrderHed_OrderReceivedDate_c` | Confirmed customer order receipt date; date exceptions still need review |
| `Calculated_ReleasePrice` | Supplied query allocates `(DocExtPriceDtl - DocDiscount) / OrderQty * OurReqQty` to main/no-assembly rows, returning zero for zero `OrderQty`: a release value, not a unit price; discount and quantity bases need verification |
| `Calculated_ReleasePriceGBP` | Supplied query divides release value by header exchange rate; verify conversion and reconcile allocated release values to the month-end report |

### B. Order-release observations

**Selected BAQ:** `bskyVA05v1`.
**Proposed grain/key:** one release, identified by order, line, and release number.
**Business-confirmed planned date:** `OrderRel_ReqDate`, the current required
ship-by date. It maps through `SalesOrder.req_date` to
`required_ship_by_date`. It supports expected timing and unit demand; actual
shipment date determines realised output value and volume.

| Dataset fields | Use |
| --- | --- |
| `order_num`, `order_line`, `release_num` | Release identity |
| `customer_id`, `epicor_group_code` | Customer attribution |
| `required_ship_by_date`, `release_qty` | Planned timing and supporting weekly demand |
| `selling_uom`, `production_uom`, `uom_conversion` | Interpret and convert quantities |
| `model`, `part_num`, `product_family` | Category allocation and product mix |
| `open_status`, `void_status`, `cancelled_qty` | Cancellation treatment, where represented |
| `order_received_date`, `required_delivery_date`, `original_required_ship_by_date` | Timing and schedule analysis |
| `fulfilled_qty`, `hold_status` | Fulfilment and release context |
| `created_at`, `source_modified_at`, `available_at` | Historical availability, where supplied |

For Project 1 reporting, use `Release Qty`; finished `UNITS` are EA and fabric
cuts are typically M. Keep totals separate by UOM and review exceptions.
`OrderDtl_IUM` is inventory UOM and does not by itself establish the reporting
UOM. Project 2 shipped-quantity field mappings remain separate.

#### BAQ expression and join review

The supplied simplified query represents `Calculated_ReleaseQty` as:

```sql
case
    when JobAsmbl.AssemblySeq is null or JobAsmbl.AssemblySeq = 0
    then OrderRel.OurReqQty
    else null
end
```

This expression neither subtracts shipments nor allocates quantity between
jobs. The live response differs on subassemblies, as recorded below.

| Query finding | Consequence |
| --- | --- |
| `Calculated_SellingQty` returns `SellingReqQty` on main/no-assembly rows | Project 1 reporting uses `Release Qty`; do not substitute `Selling Qty` |
| `Calculated_ShippedQty` adds `OurJobShippedQty` and `OurStockShippedQty` when job-shipped quantity is non-null, on main/no-assembly rows | Shipment is a separate measure |
| Releases join `JobProd`, jobs, and assemblies | Full release quantity can repeat across jobs |
| `PartWip` and customer/channel joins may multiply rows | BAQ rows are not guaranteed unique per release |
| Customer joins through `OrderHed.BTCustNum` | VA05 customer attribution is bill-to |
| Date filters use `OrderHed.OrderDate` | An order-date window does not prove complete ship-by-week coverage |
| Open/closed filters use `OrderHed.OpenOrder`; release-open and line-void flags are selected, not filtered | Header status alone cannot determine release eligibility |

### C. COOIS job/release data

`bskyCOOISv3` refreshes the live works-order table at job/assembly grain.

| Existing BAQ fields | Current use |
| --- | --- |
| `Calculated_Model` | Model classification |
| `JobHead_JobNum`, `JobAsmbl_AssemblySeq` | Job/assembly identity |
| `JobProd_OrderNum`, `JobProd_OrderLine`, `JobProd_OrderRelNum` | Release links |
| `Customer_CustID` | Customer |
| `JobAsmbl_RequiredQty`, `Calculated_SellingQty` | Required and selling quantities |
| `JobHead_QtyCompleted`, `Calculated_ShippedQty01` | Completion and shipment |
| `JobHead_ProdPlnWk_c`, `JobHead_ReqDueDate`, `JobHead_StartDate` | Production scheduling |
| `OrderRel_ReqDate`, `OrderHed_OrderReceivedDate_c` | Release requested and order-received dates |

### Source review: findings from the application code

| Area | Import behaviour | Forecasting consequence |
| --- | --- | --- |
| COOIS retention | Deletes works orders before reloading | Current snapshot, not historical snapshots |
| COOIS key | Keeps the first job/assembly row | Discarded raw duplicates cannot be assessed locally |
| COOIS filters | Production plan bounds are `0` to `9999999` | Historical inclusion still needs verification |
| Sales-order retention | Open imports replace open rows and retained rows for returned open orders; closed imports replace orders returned in their batch | Reopened orders do not retain stale closed rows after a successful open import; retained history is mutable, not an as-of order book |
| Closed import window | Starts at current-year January on first default run; later uses rolling overlap and capped open-order lookback; manual dates supported. Dates are sent to Epicor in ISO format. | Local coverage differs from available Epicor history; batches run before the ISO date fix do not prove their intended ranges were loaded. |
| Sales-order key | Order, line, release, assembly, and job | Multiple stored rows per release |
| Sales-order mapping | Imports requested, need-by, original ship-by, release/selling/shipped quantities, and inventory UOM | Validate meanings and units before aggregation |
| Parsing | Malformed dates/decimals become missing | Forecasting validation must report conversion failures |
| Pagination | Client uses `$top`/`$skip`; importer comments say these BAQs ignore paging | Actual extraction completeness needs checking |

Implementation references:

- [COOIS importer](../../app/core/epicor_importers.py#L432)
- [Sales-order mapping](../../app/core/epicor_importers.py#L608)
- [Open-order importer](../../app/core/epicor_importers.py#L706)
- [Closed-order importer](../../app/core/epicor_importers.py#L774)
- [BAQ client](../../app/core/epicor_client.py#L172)

#### Local data checks

Read-only checks on 12 November 2026 used the default development SQLite file,
not a confirmed active application database. Import timestamps span July to
October 2026.

| Check | Result |
| --- | --- |
| Stored rows / distinct order-line-release keys | 97,272 / 69,422 |
| Releases with multiple rows | 17,002 |
| Subassembly rows with populated release quantity | All 27,848 |
| Releases where subassembly quantity differs from a consistent main quantity | 17,000 |
| Releases without a main/no-assembly row | 0 |
| Missing main-row release quantities | 0 |
| Releases with nonpositive main quantity | 180 |
| Releases with conflicting main quantities | 1, with values zero and one |
| Order-date range | 2024-01-02 to 2026-10-19 |
| Required ship-by range | 1899-12-31 to 2173-04-10 |
| Rows with ship-by earlier than order date | 82 |

One multi-job release repeats its full quantity on two main rows. Partial
shipment examples retain the full release requirement. Reviewed examples
contain both `EA` and `M`.

These findings require release-level deduplication, UOM checks, and review of
quantity/date exceptions rather than automatic correction. The local date range
does not establish the reported five-plus years of history.

Rows have no batch identifier. Import timestamps cannot establish which query
definition produced them, and previously discarded duplicates cannot be
reconstructed from this file.

**Project 1 intake check:** all 33,666 local orders have one received date,
but 10,968 differ from order date. Received dates range from 2002-03-31 to
2045-10-21, so presence alone does not establish a usable intake date.
Main-row release/GBP values are populated, but 8,874 rows have nonpositive
values and one release has conflicting main-row GBP values. Main rows include
67,585 GBP and 1,839 EUR currency records. No comparison to month-end report
totals was made.

#### Fresh BAQ response check

On 12 November 2026, the existing Epicor client fetched separate `Open` and
`Closed` responses for order dates 13 October to 12 November 2026. No importer
ran or operational tables changed. Raw responses remained in memory, so these
counts are diagnostic evidence, not a saved reproducible dataset.

| Check | Open orders | Closed orders |
| --- | --- | --- |
| Returned rows | 3,789 | 257 |
| Distinct order/line/release keys | 2,787 | 209 |
| Main/no-assembly rows | 2,787 | 209 |
| Subassembly rows | 1,002 | 48 |
| Subassembly rows with populated release quantity | 1,002 | 48 |
| Repeated job/assembly import keys | 0 | 0 |
| Releases with multiple nonblank jobs | 0 | 0 |
| Conflicting non-null main-row release quantities | 0 | 0 |
| Missing required ship-by dates | 0 | 0 |
| Required ship-by range | 2026-01-18 to 2027-02-05 | 2026-10-23 to 2027-01-22 |

Both responses include inventory UOM `EA` and `M`. The reviewed main/subassembly
pairs return main quantity one and subassembly quantity zero, rather than null.
The difference from the supplied expression therefore occurs in the current
response too; its cause remains unexplained.

No multi-job or numerically partially shipped release appeared in this window.
The sample does not establish full history, cancellation rules, quantity units,
or reconciled totals.

#### Development capture comparison (19 November 2026)

A read-only comparison of four saved development captures from 18 November
(latest `DEV-4`, `va05-local-v2`) found the same 97,272 observations across all
four for the compared keys, quantities, values, inventory UOM, currency, rate,
and import time. The default development sales-order table and the 2 October
local backup also matched on the compared fields, including selling quantity.
The newest sales-order import timestamp in that file was 2 October. These
copies did not yield a before/after amendment or a receipt baseline; this does
not show that the underlying Epicor orders were unchanged.

Original PO values and amendment history are not required for the Project 1
month-end measure.

## 3. Dataset preparation and quality

Planned imports will record BAQ, aliases, types, keys, parameters,
and extraction timestamps. Use bounded windows, verify date boundaries and
pagination, and check ordering/consistency across pages.

| Check | Required treatment |
| --- | --- |
| Missing keys, dates, values, or parse failures | Report explicitly; do not convert missing quantities or money to zero |
| Duplicate keys | Separate consistent repeats from conflicts |
| Quantity grain, UOM, and model allocation | Preserve eligible unit totals across joins |
| Intake/change/shipment links and values | Reconcile intake to month-end totals, count changes once, and allocate partial shipments |
| Currency and valuation | Keep intake, outstanding orders, and output comparable |
| Customer mapping | Retain unassigned customers in totals |
| Coverage and partial periods | Distinguish gaps from genuine zero activity |
| Reconciliation | Match agreed Finance/planning reports under equivalent filters and tolerances |

Blocking errors must be resolved or given an agreed, recorded treatment before
training. Report counts and totals before and after preparation.

### Versions and access

Save each dataset's source settings, category/customer mappings, measure rules,
coverage, quality results, content hash, and historical-availability assumptions.
Experiments will reference the dataset version alongside code, settings, and
evaluation dates.

Use read-only Epicor access and application permissions. New captures retain
customer IDs and names for review; both may identify individuals and must be
governed under company access and retention policy. Free-text comments remain
excluded from the forecasting extract. Older captures without names can display
current labels from local operational orders, clearly marked as non-historical;
missing or conflicting names are not guessed. Credentials and
raw company data stay outside source control; storage and retention must follow
company policy.

## 4. Historical availability and unresolved mappings

Business dates and availability timestamps are separate fields. An observation
can be used as a forecast input only when it was available by the forecast
cutoff. Current order-book rows do not establish prior open-order balances.

| Area | Unresolved |
| --- | --- |
| Project 1 reference | Historical coverage, orders open at close, cancellations, restatements and reconciliation tolerances remain unresolved. The August-October worksheets are the selected working basis for source-derived counts and quantities, not an independent check. The copied-CSV review exposes status scenarios; the monthly comparison checks weekly nonvoid VA05 GBP against a saved extract, not Finance's published totals or individual releases. The October allocation correction is excluded from intake counts and quantities and kept separate for value review. Release-status eligibility for published reporting remains unresolved. |
| Quantity | Source-to-report UOM mapping and exceptions, fulfilment field definitions, and mixed-model allocation |
| Valuation | Selling-price versus cost basis, FX, VAT, discounts, charges, and returns |
| Attribution and dates | Bill-to attribution, delivery and original-date meanings, calendar versus fiscal periods |
| Project 2 sources | Dated amendment, cancellation and shipment data |
| Governance | Forecast dataset storage and retention |

### Seasonal and shutdown experiment inputs

The tuning experiments test sine/cosine position in the financial
year as a separate boosting feature set, with the cycle length taken from the
financial calendar. These calendar values are known before the target week.
Their inclusion is experimental, not confirmation of annual seasonality.

The shared business-event calendar stores inclusive date ranges, type
(shutdown or promotion), name, scope (company, customer, Planning group or
Epicor group), optional user-entered known-from date, entry/retirement
timestamps and user IDs, plus a link to the replaced version where applicable.
Current local orders supply customer and Epicor-group choices; Planning
groups are separate. Membership is not reconstructed historically. Existing
event versions are retired rather than overwritten.

New tuning runs snapshot the active calendar and selected event types at
request time. An optional seasonal boosting variant uses weekly overlapping
event counts and summed event-days separately by type and scope. Each enabled
type needs an event overlapping usable training rows before parameter
selection in every rolling evaluation fold (pre-July 2026 for the legacy
fixed experiment). These
signals do not fill missing intake, establish zeroes, or quantify the affected
share of demand. They are hindsight-informed: the snapshot may contain
events entered or revised after past targets or the extract capture. The
optional known-from field is not verified evidence of availability at cutoff.
An empty or incomplete calendar means no event was recorded, not that none
occurred. Legacy per-run shutdown flags remain annotations only.

### Customer-change review inputs

Customer reviews use two disjoint sets of captured customer IDs and
user-supplied effective dates, never inferred historical Planning memberships.
Customer attribution follows the same main-observation rule as weekly GBP;
missing/conflicting IDs are retained as unattributed value. History mix is
keyed by actual week-start date to avoid combining equal financial-week
numbers across years. All contributions reconcile to observed company GBP.
Period means exclude flagged, missing, partial and change-boundary weeks.
Recorded zero customer contributions do not independently establish complete
customer coverage. User-entered dates and notes do not prove causal effects
or availability at past cutoffs.

Shutdown-coverage diagnostics use the selected run's immutable event snapshot,
scored target dates and exclusions. Raw source-row counts use captured order
dates and include assemblies/voids; these are not distinct release counts or
an independent completeness check. No rows is distinct from a confirmed zero.
This review does not modify source observations, model settings or saved runs.

### Configurable rolling evaluation

`rolling-v1` runs persist normalized training/tuning/evaluation dates,
window mode and length, horizon, retraining interval, model feature sets,
parameter lists, selection metric and fit budget alongside the event snapshot.
Calendar-year evaluation folds select parameters using only earlier forecast
blocks whose full configured horizon finishes before the fold starts.
Each fit uses earlier actuals; recursive leads never consume future actuals.
Earlier evaluation observations can become training/tuning data in later
folds. These are development results, not historical as-of or final holdout
evidence.

All successful comparisons share eligible origin-target pairs, including
the same-financial-week-last-year baseline's availability requirement within
the training window. No substitute is made for absent week 53. Saved rows
include origin, target, lead, actual, prediction, variant and recorded-shutdown
overlap. Metrics distinguish pair count from unique weeks when horizons
overlap; groups use target calendar year, lead and any-scope shutdown overlap.
No shutdown recorded does not prove normal trading. Undefined WAPE is null,
not zero. Candidate failures cannot earn partial scores; an evaluation variant
failing in any fold is omitted across all folds and its error retained.

### Optional customer target series

Rolling settings optionally retain `segmentation_model`, defaulting to off
when absent. It must be an event-free boosting model also selected as a
company comparator. Captured `customer_id` is required; mutable operational
rows, names and current Planning memberships cannot backfill this input.

Top-five IDs are selected once using positive summed net GBP from usable
company training weeks before the first scheduled tuning origin, applying
the initial expanding/fixed training boundary. Ties use lexical ID order;
fewer than five positive-total customers causes a preflight error. Selection
does not consume any tuning or evaluation outcomes. Saved ranking metadata
includes the boundary, usable week count, ID totals, share of company net GBP
when positive, and unattributed net GBP. Net shares are descriptive, may lie
outside 0-100% when other contributions are negative, and are not unit shares.

Every date's five customer contributions plus remainder reconcile exactly to
the company target. The remainder includes every unselected/new ID and
missing/conflicting customer attribution. Contributions are zero only when
the company week has an observed actual, not a completeness certification;
entirely unobserved weeks stay null. Partial/flagged eligibility is inherited.
Customer and company captured aggregates must match before fitting.

Each stream uses the same candidate grid, with its own MAE-selected settings
before each evaluation year. MAE remains defined for all-zero actuals; WAPE
stays null there. Histories and recursive leads obey the company cutoff rules.
All methods share the exact company-eligible origin-target pairs, including
the seasonal baseline requirement. Summed actuals must equal company actuals;
metrics pool summed prediction errors rather than customer percentages.
Additive baseline sums must reproduce their company forecasts within
GBP 0.000001. Baselines alone cannot improve the aggregate by segmentation.

Results retain frozen IDs, stream predictions/scores, candidate scores,
yearly settings, baseline reconciliation and future components alongside
the aggregate comparison and attribution-source hash. Six-stream candidate,
evaluation and future fits are included in preflight's budget. A failed
component never produces a partial aggregate score or future sum. No
customer-event scope, transfer/exit date or verified-zero label is inferred.

## Current implementation

Model Classification uses the current COOIS snapshot and persistent categories,
not historical training data. It reports record counts and quantity exceptions;
categories do not yet filter or aggregate forecast targets. Saves and removals
are audited; existing planning and revenue calculations are unchanged.

Data Readiness summarizes local sales-order rows, multi-row releases for
context, date and quantity exceptions, observed units/currencies, and import
timestamps. Saved VA05 reviews additionally retain whitelisted local
observations, source limitations, a content hash, and versioned quality results.
Capture does not call Epicor and cannot recover discarded raw duplicates,
parse failures or extraction parameters.

Browser captures from `va05-local-v5` hash the inclusive Epicor order-date
bounds as part of the source settings. Membership is decided per release:
use a single consistent main/no-assembly order date, or check all rows if
there is no main row. Retain every observation for a matching release.
Releases with missing or conflicting dates are saved for separate review
even if their observed dates fall outside the selected bounds. Do not assign
them by received date. A financial week cut by either boundary or still
open at capture is not a completed week. Earlier all-row captures keep their
original scope and findings.

Saved checks use main/no-assembly rows for missing/nonpositive quantities and
GBP values. From `va05-local-v2`, sharing a release key is not itself a
finding; conflicting main-row quantities/values still are. Reviewers can
open all saved rows for a release to compare jobs and assemblies without
aggregating them. Earlier extracts retain their original checks and evidence.
From `va05-local-v6`, missing and conflicting order-received dates and missing
UOM are not review findings. The captured fields remain available for context.
Older snapshots retain their original findings and hashes, but review pages,
counts, worklists and review eligibility ignore these three retired checks.
Adjusted extracts recalculate the remaining checks under the current version.
Review outcomes append evidence without altering findings or source values.
The review page defaults to unreviewed rows. An explicit **Use previous
decision** action saves a matching earlier outcome and evidence; the previous
decision is not applied merely by viewing or selecting its row.
New saved reviews include the observed VA05 model and display its current
classification for context; older reviews without a captured model are not
backfilled from mutable operational data. These current labels are not
historical assignments or forecast inclusion rules.
These records support source investigation, not training approval or a
reconciled month-end intake series. Dated changes and actual shipment detail
remain unverified.

See the [usage and setup guide](README.md#data-readiness) for permissions,
capture/review behaviour, storage limitations, and migration instructions.
