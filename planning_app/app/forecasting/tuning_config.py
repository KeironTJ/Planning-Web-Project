"""Serializable controls for bounded, retrospective rolling experiments."""

import json
import math
from dataclasses import asdict, dataclass
from datetime import date
from itertools import product


MODEL_NAMES = {
    "regression": "Linear regression",
    "arima": "ARIMA",
    "gradient_boosting": "Gradient boosting",
    "gradient_boosting_week": "Gradient boosting + financial week",
    "gradient_boosting_seasonal": "Gradient boosting + seasonal cycle",
    "gradient_boosting_events": "Gradient boosting + business events",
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
SEGMENTATION_MODELS = {
    key: MODEL_NAMES[key]
    for key in ("gradient_boosting", "gradient_boosting_week", "gradient_boosting_seasonal")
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

    @classmethod
    def parse(cls, values) -> "RollingSettings":
        def integer(key: str, minimum: int, maximum: int) -> int:
            raw = values.get(key, "")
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
        raw_search = values.get("search", {})
        try:
            search = json.loads(raw_search) if isinstance(raw_search, str) else raw_search
        except json.JSONDecodeError as exc:
            raise ValueError(f"Parameter search must be valid JSON: {exc.msg}.") from exc
        if not isinstance(search, dict) or set(search) - set(DEFAULT_SEARCH):
            raise ValueError("Parameter search supports regression, arima and boosting objects only.")
        config = cls(
            *dates, values["window"], integer("window_weeks", 52, 520),
            integer("horizon", 1, 13), integer("retrain_every", 1, 13),
            values["metric"], integer("fit_budget", 1, MAX_FITS), models, search, segmentation_model,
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
        return values
