"""Serializable controls for bounded, retrospective rolling experiments."""

import importlib.util
import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from itertools import product

from .model_comparison import BOOSTING_PARAMS, SARIMA_ORDER, SARIMA_SEASONAL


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
    "sarimax": "SARIMAX (rolling order search)",
    "gradient_boosting_live": "Gradient boosting (financial week + last year)",
    "auto_arima": "Auto ARIMA (pmdarima, Fourier seasonality)",
}
# Saved configurations of one model type are separate methods keyed "<model>#<n>", e.g. "sarimax#2".
INSTANCE_KEY = re.compile(r"^([a-z0-9_]+)#([1-9][0-9]?)$")
# A live model searched with this grid value is locked to its live specification (one fixed candidate).
LOCKED_GRID = "live"
MAX_LABEL = 80
INFORMATION_CRITERIA = ("aic", "aicc", "bic")
PRIMARY_MODELS = (
    "regression", "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start",
    "sarimax", "gradient_boosting_live",
)
# The live Weekly forecast's own settings. The first candidate of each of these models reproduces them, so the
# "Default" variant is the live specification and every other method challenges it on identical pairs.
LIVE_SPECIFICATIONS = {
    "sarimax": {"order": list(SARIMA_ORDER), "seasonal_order": list(SARIMA_SEASONAL), "trend": "n"},
    "gradient_boosting_live": {"min_samples_leaf": 1, **BOOSTING_PARAMS},
}
LIVE_LABELS = {
    "seasonal_naive": "Same week last year",
    "sarimax": "SARIMA",
    "gradient_boosting_live": "Gradient boosting",
}
PURPOSES = {"explore": "Exploratory", "confirm": "Sealed confirmation"}
# Final complete weeks before capture that exploratory runs may not score; see sealed_window().
SEALED_TEST_WEEKS = 26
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
    "sarimax": {
        "order": [[1, 0, 1], [1, 1, 1], [1, 0, 0], [0, 0, 1]],
        "seasonal_order": [[1, 1, 0, 52]], "trend": ["n"],
    },
    "boosting": {
        "n_estimators": [30, 100], "learning_rate": [0.05],
        "max_depth": [2], "min_samples_leaf": [3],
    },
    "auto_arima": {
        "max_p": [2], "max_d": [1], "max_q": [2], "fourier_terms": [2], "information_criterion": ["aic"],
    },
}
# The research form starts with live methods selected plus saved configurations to challenge them.
CORE_MODELS = ("sarimax", "gradient_boosting_live")
OPTIONAL_METHODS = {
    "previous_week": "Previous week",
    "four_week_mean": "Four-week average",
    "sarimax": "Live SARIMA",
    "gradient_boosting_live": "Live gradient boosting",
    "seasonal_growth": "Last year + recent growth",
    "combined": "Combined",
}
DEFAULT_INCLUDED_METHODS = tuple(OPTIONAL_METHODS)
# Combined selects from this fixed set, independent of the configurations being compared.
COMBINED_PARTNER_MODELS = (
    "regression", "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal",
    "gradient_boosting_lag1_year_start",
)
DEFAULT_MODELS = (
    *CORE_MODELS, "sarimax#1", "regression#1", "gradient_boosting_lag1#1",
    "gradient_boosting_lag1_seasonal#1", "gradient_boosting_lag1_year_start#1",
)
DEFAULT_MODEL_SEARCH = {
    **{model: LOCKED_GRID for model in CORE_MODELS},
    "sarimax#1": DEFAULT_SEARCH["sarimax"],
    "regression#1": DEFAULT_SEARCH["regression"],
    **{
        f"{model}#1": DEFAULT_SEARCH["boosting"]
        for model in ("gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start")
    },
}
DEFAULT_MODEL_LABELS = {"sarimax#1": "SARIMA order search"}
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
    tuning_retrain_every: int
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
    purpose: str = "explore"
    model_labels: dict = field(default_factory=dict)
    included_methods: tuple[str, ...] = DEFAULT_INCLUDED_METHODS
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
        if not isinstance(models, (list, tuple)) or not models or any(not valid_model_key(key) for key in models):
            raise ValueError("Select at least one supported model.")
        models = tuple(dict.fromkeys(models))
        included_methods = values.get("included_methods", DEFAULT_INCLUDED_METHODS)
        if isinstance(included_methods, str):
            included_methods = [included_methods]
        if not isinstance(included_methods, (list, tuple)) or any(
            not isinstance(method, str) or method not in OPTIONAL_METHODS for method in included_methods
        ):
            raise ValueError("Choose valid optional reference methods.")
        included_methods = tuple(dict.fromkeys(included_methods))
        bases = {base_model(key) for key in models}
        if "gradient_boosting_events" in bases and "gradient_boosting_seasonal" not in bases:
            raise ValueError("Include seasonal boosting as the event-free comparator for business events.")
        if "auto_arima" in bases and importlib.util.find_spec("pmdarima") is None:
            raise ValueError("Auto ARIMA needs the pmdarima package: install requirements-forecasting.txt.")
        segmentation_model = values.get("segmentation_model", "")
        if not isinstance(segmentation_model, str) or (
            segmentation_model and (
                base_model(segmentation_model) not in SEGMENTATION_MODELS or segmentation_model not in models
            )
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
        if not isinstance(search, dict) or any(
            key not in DEFAULT_SEARCH and not valid_model_key(key) for key in search
        ):
            raise ValueError("Parameter search supports model or regression, ARIMA, SARIMAX and boosting grids only.")
        model_labels = _model_labels(values.get("model_labels", {}), models)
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
        purpose = values.get("purpose") or "explore"
        if purpose not in PURPOSES:
            raise ValueError("Choose an exploratory run or a sealed confirmation.")
        config = cls(
            *dates, values["window"], integer("window_weeks", 52, 520),
            integer("horizon", 1, 13), integer("retrain_every", 1, 13),
            # Runs saved before this setting selected parameters on every evaluation-cadence origin.
            integer("tuning_retrain_every", 1, 52, str(values.get("retrain_every", "4"))),
            values["metric"], integer("fit_budget", 1, MAX_FITS), models, search, segmentation_model,
            name, question, scope, scope_keys, parse_review_periods(values.get("review_periods", [])),
            levels, integer("customer_limit", 0, 100, 5 if legacy_customers else 0),
            _planned_growth(values.get("planned_growth")),
            _flag(values.get("shutdown_zero", False), "Shutdown weeks as zero"),
            split_customers,
            purpose,
            model_labels,
            included_methods,
        )
        if purpose == "confirm" and (
            config.window != "expanding" or config.horizon != 12 or config.retrain_every != 1
        ):
            raise ValueError(
                "Sealed confirmation must match the live forecast design: expanding window, "
                "12-week horizon and weekly refits."
            )
        if config.tuning_retrain_every < config.retrain_every:
            raise ValueError("Parameter-selection cadence cannot be shorter than the evaluation origin cadence.")
        for model in models:
            config.candidates(model)
        return config

    def candidates(self, model: str) -> list[dict]:
        family = model_family(model)
        grid = model_grid(self.search, model)
        allowed = DEFAULT_SEARCH[family]
        label = self.label(model)
        if grid == LOCKED_GRID:
            if model not in LIVE_SPECIFICATIONS:
                raise ValueError(f"{label}: only the live SARIMA and live boosting models can be locked to live.")
            return [dict(LIVE_SPECIFICATIONS[model])]
        if not isinstance(grid, dict) or set(grid) != set(allowed):
            raise ValueError(f"{label}: provide exactly these parameter lists: {', '.join(allowed)}.")
        if any(not isinstance(items, list) or not 1 <= len(items) <= 8 for items in grid.values()):
            raise ValueError(f"{label}: each parameter needs 1 to 8 candidate values.")
        total = math.prod(len(items) for items in grid.values())
        if total > 32:
            raise ValueError(f"{label}: the Cartesian search must not exceed 32 candidates.")
        result = [dict(LIVE_SPECIFICATIONS[model])] if model in LIVE_SPECIFICATIONS else []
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
            elif family == "sarimax":
                order, seasonal_order = params["order"], params["seasonal_order"]
                valid = (
                    isinstance(order, list) and len(order) == 3
                    and all(type(value) is int and 0 <= value <= 2 for value in order)
                    and isinstance(seasonal_order, list) and len(seasonal_order) == 4
                    and all(type(value) is int and 0 <= value <= 2 for value in seasonal_order[:3])
                    and seasonal_order[3] == 52 and params["trend"] == "n"
                )
            elif family == "auto_arima":
                valid = all(
                    type(params[key]) is int and 0 <= params[key] <= upper
                    for key, upper in (("max_p", 3), ("max_d", 2), ("max_q", 3), ("fourier_terms", 6))
                ) and params["information_criterion"] in INFORMATION_CRITERIA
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
                    f"{label}: invalid parameter values. ARIMA p,d,q must be 0-2 with trend 'n'; "
                    "SARIMAX seasonal p,d,q must be 0-2 with period 52; "
                    "Auto ARIMA max p and q 0-3, max d 0-2, Fourier pairs 0-6, criterion aic, aicc or bic; "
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
        values["included_methods"] = list(self.included_methods)
        values["model_labels"] = dict(self.model_labels)
        if not values["model_labels"]:
            # Keeps settings saved before named configurations (and the frozen cohort) byte-identical.
            del values["model_labels"]
        return values

    def label(self, model: str) -> str:
        return self.model_labels.get(model) or default_label(model, self.search)


def base_model(model: str) -> str:
    match = INSTANCE_KEY.match(model) if isinstance(model, str) else None
    return match.group(1) if match else model


def valid_model_key(model) -> bool:
    return isinstance(model, str) and base_model(model) in MODEL_NAMES


def default_label(model: str, search: dict | None = None) -> str:
    base = base_model(model)
    name = MODEL_NAMES.get(base, base)
    if model in LIVE_LABELS and model_grid(search or {}, model) == LOCKED_GRID:
        name = f"{LIVE_LABELS[model]} (live specification)"
    return f"{name} #{model.split('#', 1)[1]}" if base != model else name


def method_labels(settings: dict | None) -> dict[str, str]:
    """Display names for a saved run's model keys, including named configurations."""
    settings = settings or {}
    saved = settings.get("model_labels") or {}
    search = settings.get("search") or {}
    return {model: saved.get(model) or default_label(model, search) for model in settings.get("models", [])}


def _model_labels(raw, models: tuple[str, ...]) -> dict[str, str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as exc:
            raise ValueError("Model names must be valid JSON.") from exc
    if not isinstance(raw, dict):
        raise ValueError("Model names must map each model to a name.")
    labels, seen = {}, set()
    for model, value in raw.items():
        if model not in models:
            raise ValueError("Name only models that are in the experiment.")
        label = _text(value, "Model name", MAX_LABEL)
        if not label:
            continue
        if label.casefold() in seen:
            raise ValueError(f"Model name {label!r} is used twice: give each configuration its own name.")
        seen.add(label.casefold())
        labels[model] = label
    return labels


def model_family(model: str) -> str:
    model = base_model(model)
    return "boosting" if model.startswith("gradient_boosting") else model


def combined_partner_candidates(model: str) -> list[dict]:
    if model not in COMBINED_PARTNER_MODELS:
        raise ValueError(f"{model}: not a supported Combined partner.")
    family = model_family(model)
    grid = DEFAULT_SEARCH[family]
    candidates = [
        dict(zip(grid, combination))
        for combination in product(*(grid[key] for key in grid))
    ]
    if family == "boosting":
        for candidate in candidates:
            candidate["random_state"] = 42
    return candidates


def model_grid(search: dict, model: str):
    """A model's own grid, falling back to its shared family grid (all boosting variants share "boosting")."""
    if model in search:
        return search[model]
    grid = search.get(model_family(model))
    # "sarimax" is both the core model and the SARIMAX family; its lock does not apply to other configurations.
    return None if grid == LOCKED_GRID else grid


def sealed_window(captured_on: date) -> tuple[date, date]:
    """The final SEALED_TEST_WEEKS complete Monday-Sunday weeks before the capture week.

    Exploratory runs must finish before this window; a confirmation run scores only inside it.
    """
    end = captured_on - timedelta(days=captured_on.weekday() + 1)
    return end + timedelta(days=1) - timedelta(weeks=SEALED_TEST_WEEKS), end


def live_variants(settings: dict, event_types) -> dict[tuple[str, str], str]:
    """Saved (model, variant) pairs that reproduce a live Weekly forecast method, with display labels."""
    promotion = " + promotion" if "promotion" in (event_types or ()) else ""
    variants = {("seasonal_naive", "Baseline"): LIVE_LABELS["seasonal_naive"]}
    models = settings.get("models", [])
    search = settings.get("search", {})
    included = settings.get("included_methods", DEFAULT_INCLUDED_METHODS)
    for model in ("sarimax", "gradient_boosting_live"):
        if model not in included:
            continue
        if model not in models:
            continue
        grid = model_grid(search, model) or {}
        if grid == LOCKED_GRID:
            variants[(model, "Default")] = LIVE_LABELS[model] + (promotion if model == "sarimax" else "")
            continue
        first = {key: values[0] for key, values in grid.items() if values}
        # Runs saved before the live specification was always the first candidate only qualify on a match.
        if model == "sarimax" and first != LIVE_SPECIFICATIONS["sarimax"] and not settings.get("purpose"):
            continue
        variants[(model, "Default")] = LIVE_LABELS[model] + (promotion if model == "sarimax" else "")
    return variants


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
