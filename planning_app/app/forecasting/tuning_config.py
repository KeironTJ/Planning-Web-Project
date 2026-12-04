"""Serializable controls for bounded, retrospective rolling experiments."""

import json
import math
from dataclasses import asdict, dataclass
from datetime import date
from itertools import product


MODEL_NAMES = {
    "regression": "Linear regression",
    "arima": "ARIMA",
    "gradient_boosting_lag1": "Gradient boosting (previous week)",
    "gradient_boosting_lag1_seasonal": "Gradient boosting (previous week + seasonal cycle)",
    "gradient_boosting_lag1_year_start": "Gradient boosting (previous week + seasonal cycle + year start)",
    "gradient_boosting": "Gradient boosting",
    "gradient_boosting_week": "Gradient boosting + financial week",
    "gradient_boosting_seasonal": "Gradient boosting + seasonal cycle",
    "gradient_boosting_events": "Gradient boosting + business events",
}
PRIMARY_MODELS = (
    "regression", "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start",
)
# Always-on methods derived from saved history and model forecasts, with prior-only settings.
DERIVED_METHODS = {
    "seasonal_growth": "Last year + recent growth",
    "combined": "Combined (growth-adjusted last year + learned model)",
    "planned_growth": "Last year + planned growth (scenario)",
    "split": "Split (selected customers from last year + model for the rest)",
}
MAX_SPLIT_CUSTOMERS = 10
AGGREGATION_LEVELS = {
    "customers": "Customer-level models",
    "customer_group": "Epicor customer-group models",
}
DEFAULT_SEARCH = {
    "regression": {"fit_intercept": [True, False]},
    "arima": {"order": [[1, 1, 0], [0, 1, 1]], "trend": ["n"]},
    "boosting": {
        "n_estimators": [30, 100], "learning_rate": [0.05],
        "max_depth": [2], "min_samples_leaf": [3],
    },
}
MAX_FITS = 10000
TARGET_SCOPES = {
    "company": "Whole company",
    "customers": "Selected customers",
    "customer_group": "Selected Epicor customer groups",
}
MAX_SCOPE_KEYS = 100
MAX_REVIEW_PERIODS = 12
SEGMENTATION_MODELS = {
    key: MODEL_NAMES[key]
    for key in (
        "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start",
        "gradient_boosting", "gradient_boosting_week", "gradient_boosting_seasonal",
    )
}


@dataclass(frozen=True)
class RollingSettings:
    training_start: date
    tuning_start: date
    evaluation_start: date
    evaluation_end: date
    window: str
    window_weeks: int
    horizon: int
    retrain_every: int
    metric: str
    fit_budget: int
    models: tuple[str, ...]
    search: dict
    segmentation_model: str = ""
    name: str = ""
    question: str = ""
    scope: str = "company"
    scope_keys: tuple[str, ...] = ()
    review_periods: tuple[dict, ...] = ()
    aggregation_levels: tuple[str, ...] = ()
    customer_limit: int = 0
    planned_growth: float | None = None
    shutdown_zero: bool = False
    split_customers: tuple[str, ...] = ()

    @classmethod
    def parse(cls, values) -> "RollingSettings":
        def integer(key: str, minimum: int, maximum: int, default="") -> int:
            raw = values.get(key, default)
            try:
                number = int(str(raw))
            except ValueError as exc:
                raise ValueError(f"{key}: enter a whole number.") from exc
            if not minimum <= number <= maximum:
                raise ValueError(f"{key}: choose {minimum} to {maximum}.")
            return number

        try:
            dates = [date.fromisoformat(values.get(key, "")) for key in (
                "training_start", "tuning_start", "evaluation_start", "evaluation_end",
            )]
        except (ValueError, TypeError) as exc:
            raise ValueError("Choose valid training, tuning and evaluation dates.") from exc
        if not dates[0] < dates[1] < dates[2] <= dates[3]:
            raise ValueError("Dates must follow: training start < tuning start < evaluation start <= evaluation end.")
        if values.get("window") not in ("expanding", "fixed"):
            raise ValueError("Choose an expanding or fixed-length training window.")
        if values.get("metric") not in ("wape", "mae"):
            raise ValueError("Choose WAPE or MAE for parameter selection.")
        models = values.get("models", [])
        if not isinstance(models, (list, tuple)) or not models or any(key not in MODEL_NAMES for key in models):
            raise ValueError("Select at least one supported model.")
        models = tuple(dict.fromkeys(models))
        if "gradient_boosting_events" in models and "gradient_boosting_seasonal" not in models:
            raise ValueError("Include seasonal boosting as the event-free comparator for business events.")
        segmentation_model = values.get("segmentation_model", "")
        if not isinstance(segmentation_model, str) or (
            segmentation_model and (segmentation_model not in SEGMENTATION_MODELS or segmentation_model not in models)
        ):
            raise ValueError("Choose a supported customer forecasting model and include its company-wide comparator.")
        legacy_customers = "aggregation_levels" not in values and bool(segmentation_model)
        levels = values.get("aggregation_levels", ["customers"] if legacy_customers else [])
        if not isinstance(levels, (list, tuple)) or any(
            not isinstance(key, str) or key not in AGGREGATION_LEVELS for key in levels
        ):
            raise ValueError("Choose customer-level or Epicor customer-group total models.")
        levels = tuple(dict.fromkeys(levels))
        if bool(levels) != bool(segmentation_model):
            raise ValueError("Choose a component model and at least one way to build the total together.")
        raw_search = values.get("search", {})
        try:
            search = json.loads(raw_search) if isinstance(raw_search, str) else raw_search
        except json.JSONDecodeError as exc:
            raise ValueError(f"Parameter search must be valid JSON: {exc.msg}.") from exc
        if not isinstance(search, dict) or set(search) - set(DEFAULT_SEARCH):
            raise ValueError("Parameter search supports regression, arima and boosting objects only.")
        name = _text(values.get("name", ""), "Experiment name", 120)
        question = _text(values.get("question", ""), "Business question", 1000)
        scope = values.get("scope") or "company"
        if scope not in TARGET_SCOPES:
            raise ValueError("Choose a supported forecast target.")
        raw_keys = values.get("scope_keys", [])
        if isinstance(raw_keys, str):
            raw_keys = [raw_keys]
        if not isinstance(raw_keys, (list, tuple)) or any(not isinstance(key, str) for key in raw_keys):
            raise ValueError("Choose valid customers or customer groups.")
        scope_keys = tuple(sorted({key.strip() for key in raw_keys if key.strip()}))
        if scope == "company" and scope_keys:
            raise ValueError("A whole-company forecast cannot also select customers or customer groups.")
        if scope != "company" and not scope_keys:
            raise ValueError(f"{TARGET_SCOPES[scope]}: choose at least one.")
        if len(scope_keys) > MAX_SCOPE_KEYS:
            raise ValueError(f"Choose no more than {MAX_SCOPE_KEYS} customers or customer groups.")
        if scope != "company" and segmentation_model:
            raise ValueError(
                "Summed customer/group comparisons forecast the whole company. "
                "Use it only with a whole-company forecast target."
            )
        raw_split = values.get("split_customers", [])
        if isinstance(raw_split, str):
            raw_split = [raw_split]
        if not isinstance(raw_split, (list, tuple)) or any(not isinstance(key, str) for key in raw_split):
            raise ValueError("Choose valid customers to forecast separately.")
        split_customers = tuple(sorted({key.strip() for key in raw_split if key.strip()}))
        if len(split_customers) > MAX_SPLIT_CUSTOMERS:
            raise ValueError(f"Forecast no more than {MAX_SPLIT_CUSTOMERS} customers separately.")
        if split_customers and scope != "company":
            raise ValueError("A split forecast rebuilds the whole-company total. Use it with a whole-company target.")
        config = cls(
            *dates, values["window"], integer("window_weeks", 52, 520),
            integer("horizon", 1, 13), integer("retrain_every", 1, 13),
            values["metric"], integer("fit_budget", 1, MAX_FITS), models, search, segmentation_model,
            name, question, scope, scope_keys, parse_review_periods(values.get("review_periods", [])),
            levels, integer("customer_limit", 0, 100, 5 if legacy_customers else 0),
            _planned_growth(values.get("planned_growth")),
            _flag(values.get("shutdown_zero", False), "Shutdown weeks as zero"),
            split_customers,
        )
        for model in models:
            config.candidates(model)
        return config

    def candidates(self, model: str) -> list[dict]:
        family = "boosting" if model.startswith("gradient_boosting") else model
        grid = self.search.get(family)
        allowed = DEFAULT_SEARCH[family]
        if not isinstance(grid, dict) or set(grid) != set(allowed):
            raise ValueError(f"{family}: provide exactly these parameter lists: {', '.join(allowed)}.")
        if any(not isinstance(items, list) or not 1 <= len(items) <= 8 for items in grid.values()):
            raise ValueError(f"{family}: each parameter needs 1 to 8 candidate values.")
        total = math.prod(len(items) for items in grid.values())
        if total > 32:
            raise ValueError(f"{family}: the Cartesian search must not exceed 32 candidates.")
        result = []
        for combination in product(*(grid[key] for key in grid)):
            params = dict(zip(grid, combination))
            if family == "regression":
                valid = type(params["fit_intercept"]) is bool
            elif family == "arima":
                order = params["order"]
                valid = (
                    isinstance(order, list) and len(order) == 3
                    and all(type(value) is int and 0 <= value <= 2 for value in order)
                    and params["trend"] == "n"
                )
            else:
                valid = all(
                    type(params[key]) is int and lower <= params[key] <= upper
                    for key, lower, upper in (
                        ("n_estimators", 1, 300), ("max_depth", 1, 5), ("min_samples_leaf", 1, 52),
                    )
                )
                rate = params["learning_rate"]
                valid = valid and type(rate) in (int, float) and math.isfinite(rate) and 0.001 <= rate <= 1
                params["random_state"] = 42
            if not valid:
                raise ValueError(
                    f"{family}: invalid parameter values. ARIMA p,d,q must be 0-2 with trend 'n'; "
                    "boosting trees 1-300, depth 1-5, leaf 1-52, rate 0.001-1; intercept must be boolean."
                )
            if params not in result:
                result.append(params)
        return result

    def as_dict(self) -> dict:
        values = asdict(self)
        for key in ("training_start", "tuning_start", "evaluation_start", "evaluation_end"):
            values[key] = getattr(self, key).isoformat()
        values["models"] = list(self.models)
        values["scope_keys"] = list(self.scope_keys)
        values["review_periods"] = [dict(period) for period in self.review_periods]
        values["aggregation_levels"] = list(self.aggregation_levels)
        values["split_customers"] = list(self.split_customers)
        return values


def _planned_growth(raw) -> float | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise ValueError("Planned growth: enter a percentage, e.g. 9.1.")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("Planned growth: enter a percentage, e.g. 9.1.") from exc
    if not math.isfinite(value) or not -50 <= value <= 100:
        raise ValueError("Planned growth: choose -50% to 100%.")
    return value


def _flag(raw, label: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("", "0", "false", "off"):
        return False
    if isinstance(raw, str) and raw.strip().lower() in ("1", "true", "on"):
        return True
    raise ValueError(f"{label}: choose on or off.")


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}: enter text.")
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{label}: use no more than {limit} characters.")
    return value


def parse_review_periods(raw) -> tuple[dict, ...]:
    """Parse "Label, start, end" lines; MM-DD dates recur every year, YYYY-MM-DD dates do not."""
    if isinstance(raw, str):
        entries = []
        for number, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split(",")]
            if len(parts) != 3 or not all(parts):
                raise ValueError(f"Review period line {number}: enter Label, start, end.")
            entries.append({"label": parts[0], "start": parts[1], "end": parts[2]})
    elif isinstance(raw, (list, tuple)):
        entries = list(raw)
    else:
        raise ValueError("Enter review periods as Label, start, end lines.")
    if len(entries) > MAX_REVIEW_PERIODS:
        raise ValueError(f"Enter no more than {MAX_REVIEW_PERIODS} review periods.")
    periods, labels = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Enter review periods as Label, start, end lines.")
        label = _text(entry.get("label", ""), "Review period label", 60)
        start, end = entry.get("start"), entry.get("end")
        if not label or label.casefold() in labels:
            raise ValueError("Each review period needs a unique label.")
        labels.add(label.casefold())
        if not isinstance(start, str) or not isinstance(end, str):
            raise ValueError(f"{label}: enter valid dates.")
        recurring = len(start) == len(end) == 5
        try:
            if recurring:
                # 2000 is a leap year, so 02-29 is accepted as a recurring boundary.
                date.fromisoformat(f"2000-{start}")
                date.fromisoformat(f"2000-{end}")
            elif date.fromisoformat(start) > date.fromisoformat(end):
                raise ValueError(f"{label}: the start date must not be after the end date.")
        except ValueError as exc:
            if str(exc).startswith(label):
                raise
            raise ValueError(
                f"{label}: use YYYY-MM-DD for a one-off period or MM-DD for every year."
            ) from exc
        periods.append({"label": label, "start": start, "end": end, "recurring": recurring})
    return tuple(periods)


def in_review_period(period: dict, week_start: date) -> bool:
    """Match by target week start; recurring periods may wrap over the year end."""
    if not period["recurring"]:
        return date.fromisoformat(period["start"]) <= week_start <= date.fromisoformat(period["end"])
    key = week_start.strftime("%m-%d")
    start, end = period["start"], period["end"]
    return start <= key <= end if start <= end else key >= start or key <= end
