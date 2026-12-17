// Model research form: selectable live methods plus a review list of saved configurations.
// Each configuration is one method ("<model>#<n>") with its own values; the list is saved as hidden
// "models", "search" and "model_labels" fields.
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("research-form");
    const dataNode = document.getElementById("model-builder-data");
    const rows = document.getElementById("config-rows");
    if (!form || !dataNode || !rows) return;
    const data = JSON.parse(dataNode.textContent);
    const searchInput = document.getElementById("search");
    const labelsInput = document.getElementById("model_labels");
    const hiddenModels = document.getElementById("model-hidden-inputs");
    const preview = document.getElementById("search-preview");
    const typePicker = document.getElementById("add-model-type");
    const addButton = document.getElementById("add-model-button");
    const editor = document.getElementById("config-editor");
    const problem = document.getElementById("config-problem");
    const empty = document.getElementById("config-empty");
    const counter = document.getElementById("config-count");
    const segmentation = document.getElementById("segmentation_model");
    const includedMethods = [...form.querySelectorAll('input[name="included_methods"]')];
    const MAX_VALUES = 8;
    const MAX_CANDIDATES = 32;
    const MAX_NAME = 80;

    const ORDER = {kind: "order", parts: ["p", "d", "q"]};
    const integer = (key, label, min, max, step = 1, short) => ({key, label, short, kind: "number", min, max, step, integer: true});
    const PARAMS = {
        regression: [{key: "fit_intercept", label: "Intercept", kind: "choice", options: [[true, "With intercept"], [false, "Without intercept"]]}],
        arima: [{...ORDER, key: "order", label: "Order (p, d, q)"}, {key: "trend", kind: "fixed", value: "n"}],
        sarimax: [
            {...ORDER, key: "order", label: "Non-seasonal order (p, d, q)", short: "Order"},
            {key: "seasonal_order", label: "Annual seasonal order (P, D, Q) \u00d7 52 weeks", short: "Seasonal \u00d752", kind: "order", parts: ["P", "D", "Q"], period: 52},
            {key: "trend", kind: "fixed", value: "n"},
        ],
        boosting: [
            integer("n_estimators", "Trees", 1, 300, 10),
            {key: "learning_rate", label: "Learning rate", short: "Rate", kind: "number", min: 0.001, max: 1, step: 0.01},
            integer("max_depth", "Tree depth", 1, 5, 1, "Depth"),
            integer("min_samples_leaf", "Minimum weeks per leaf", 1, 52, 1, "Leaf"),
        ],
        auto_arima: [
            integer("max_p", "Largest autoregressive order p", 0, 3, 1, "Max p"),
            integer("max_d", "Largest differencing d", 0, 2, 1, "Max d"),
            integer("max_q", "Largest moving-average order q", 0, 3, 1, "Max q"),
            integer("fourier_terms", "Fourier pairs for the annual cycle", 0, 6, 1, "Fourier pairs"),
            {key: "information_criterion", label: "Information criterion", short: "Criterion", kind: "choice", options: [["aic", "AIC"], ["aicc", "AICc"], ["bic", "BIC"]]},
        ],
    };
    const BOOSTING = [
        "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start",
        "gradient_boosting", "gradient_boosting_week", "gradient_boosting_seasonal", "gradient_boosting_events",
        "gradient_boosting_live",
    ].filter(base => data.models[base]);
    const INPUT_HELP = {
        gradient_boosting_lag1: "Lag 1 uses the latest weekly value only.",
        gradient_boosting_lag1_seasonal: "The latest weekly value plus a sine/cosine position in the financial year.",
        gradient_boosting_lag1_year_start: "As seasonal, plus a flag for the opening weeks of the financial year.",
        gradient_boosting: "The recent run of weekly values (the lag window).",
        gradient_boosting_week: "The lag window plus the financial week number.",
        gradient_boosting_seasonal: "The lag window plus a sine/cosine position in the financial year.",
        gradient_boosting_events: "The lag window, seasonal position and business-calendar flags (shutdowns and promotions).",
        gradient_boosting_live: "The inputs used by the live boosting forecast: financial week and the same week last year.",
    };
    const TYPES = {
        boosting: {label: "Gradient boosting", bases: BOOSTING,
            help: "Choose the inputs, then the tree settings. Seed 42 keeps runs repeatable."},
        sarimax: {label: "SARIMA / SARIMAX (orders you choose)", bases: ["sarimax"],
            help: "Fits each order you list with an annual (52-week) seasonal part and the company shutdown flag; several orders are tuned on earlier weeks."},
        auto_arima: {label: "Auto ARIMA (pmdarima)", bases: ["auto_arima"],
            help: "Searches ARIMA orders automatically at every refit, up to the limits below, using Fourier terms for the annual cycle and the shutdown flag as inputs. Slow: allow several seconds per fit."},
        regression: {label: "Linear regression (previous week)", bases: ["regression"],
            help: "Predicts next week from the latest complete week."},
        arima: {label: "ARIMA (no seasonal part)", bases: ["arima"],
            help: "Short-memory ARIMA without seasonality; a weak reference for weekly intake."},
    };
    for (const [type, info] of Object.entries(TYPES)) {
        if (!info.bases.length) delete TYPES[type];
    }

    const baseOf = key => key.split("#")[0];
    const family = base => (base.startsWith("gradient_boosting") ? "boosting" : base);
    const clone = value => JSON.parse(JSON.stringify(value));
    const keyOf = value => JSON.stringify(value);
    const unique = values => [...new Map(values.map(value => [keyOf(value), value])).values()];
    const parseJson = (text, fallback) => {
        try {
            const value = JSON.parse(text || "");
            return value && typeof value === "object" ? value : fallback;
        } catch (error) {
            return fallback;
        }
    };

    function normalise(base, grid) {
        const result = {};
        const defaults = data.defaults[family(base)];
        for (const param of PARAMS[family(base)]) {
            let values = grid && Array.isArray(grid[param.key]) && grid[param.key].length ? grid[param.key] : defaults[param.key];
            if (param.kind === "order") values = values.map(value => value.slice(0, 3));
            result[param.key] = clone(values);
        }
        return result;
    }

    function serialisedGrid(base, grid) {
        const result = {};
        for (const param of PARAMS[family(base)]) {
            if (param.kind === "fixed") result[param.key] = [param.value];
            else if (param.kind === "order") result[param.key] = unique(grid[param.key].map(value => (param.period ? [...value, param.period] : [...value])));
            else result[param.key] = unique(grid[param.key]);
        }
        return result;
    }

    const candidateCount = config => Object.values(serialisedGrid(config.base, config.grid)).reduce((total, values) => total * values.length, 1);

    function defaultName(key) {
        const base = baseOf(key);
        return `${data.models[base] || base}${key.includes("#") ? ` #${key.split("#")[1]}` : ""}`;
    }

    // Load locked live specifications separately from editable model configurations.
    const savedSearch = parseJson(searchInput.value, {});
    const savedLabels = parseJson(labelsInput.value, {});
    const savedKeys = [...hiddenModels.querySelectorAll('input[name="models"]')].map(input => input.value)
        .filter(key => data.models[baseOf(key)]);
    const configs = [];
    const nextKey = base => {
        const used = [...configs.map(config => config.key), ...savedKeys]
            .filter(key => baseOf(key) === base && key.includes("#"))
            .map(key => Number(key.split("#")[1]));
        return `${base}#${Math.max(0, ...used) + 1}`;
    };
    const savedGrid = key => {
        if (key in savedSearch) return savedSearch[key];
        const shared = savedSearch[family(baseOf(key))];
        return shared === "live" ? undefined : shared;
    };
    const converted = [];
    for (const key of savedKeys) {
        if (data.core.includes(key)) {
            const grid = savedGrid(key);
            // Runs saved before the core was locked searched the live models too; keep that search as a configuration.
            if (grid && grid !== "live") converted.push({key, grid});
            continue;
        }
        const base = baseOf(key);
        configs.push({key, base, name: savedLabels[key] || defaultName(key), grid: normalise(base, savedGrid(key))});
    }
    for (const {key, grid} of converted) {
        let name = savedLabels[key] || `${data.models[key]} (from earlier run)`;
        if (configs.some(config => config.name.toLowerCase() === name.toLowerCase())) name = `${name} ${nextKey(key).split("#")[1]}`;
        configs.push({key: nextKey(key), base: key, name, grid: normalise(key, grid)});
    }
    let segmentationChoice = data.segmentation_selected;
    let draft = null;

    const element = (tag, className, text) => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    };
    const button = (text, className, label) => {
        const node = element("button", `btn ${className}`, text);
        node.type = "button";
        if (label) node.setAttribute("aria-label", label);
        return node;
    };

    function liveText(model) {
        const spec = data.live[model];
        if (!spec) return "";
        if (spec.order) return `Order (${spec.order.join(", ")}) \u00d7 seasonal (${spec.seasonal_order.join(", ")}), company shutdown flag`;
        return `Financial week + same week last year + shutdown; ${spec.n_estimators} trees, rate ${spec.learning_rate}, depth ${spec.max_depth}, leaf ${spec.min_samples_leaf}`;
    }
    document.querySelectorAll("[data-live-settings]").forEach(cell => { cell.textContent = liveText(cell.dataset.liveSettings); });

    function valueText(param, value) {
        if (param.kind === "order") return `(${value.join(",")})`;
        if (param.kind === "choice") return (param.options.find(([option]) => option === value) || [value, String(value)])[1];
        return String(value);
    }

    function settingsSummary(config) {
        const parts = PARAMS[family(config.base)].filter(param => param.kind !== "fixed")
            .map(param => `${param.short || param.label}: ${unique(config.grid[param.key]).map(value => valueText(param, value)).join(" / ")}`);
        return parts.join(" \u00b7 ");
    }

    function typeText(config) {
        const type = TYPES[family(config.base)];
        if (family(config.base) !== "boosting") return type ? type.label : config.base;
        return `${type.label}: ${(data.models[config.base] || config.base).replace(/^Gradient boosting\s*/, "").replace(/^\((.*)\)$/, "$1").replace(/^\+\s*/, "") || "four lagged weeks"}`;
    }

    function sync() {
        const search = {};
        const labels = {};
        const selectedMethods = new Set(includedMethods.filter(input => input.checked).map(input => input.value));
        const activeCore = data.core.filter(key => selectedMethods.has(key));
        const keys = [...activeCore, ...configs.map(config => config.key)];
        hiddenModels.replaceChildren(...keys.map(key => {
            const input = document.createElement("input");
            Object.assign(input, {type: "hidden", name: "models", value: key});
            return input;
        }));
        activeCore.forEach(key => { search[key] = "live"; });
        configs.forEach(config => {
            search[config.key] = serialisedGrid(config.base, config.grid);
            labels[config.key] = config.name;
        });
        searchInput.value = JSON.stringify(search);
        labelsInput.value = JSON.stringify(labels);
        if (preview) preview.textContent = JSON.stringify({models: keys, model_labels: labels, search}, null, 2);
        empty.hidden = configs.length > 0;
        counter.textContent = `${configs.length} saved`;
        syncSegmentation();
        const estimate = document.getElementById("estimate-result");
        if (estimate && estimate.textContent) {
            estimate.className = "small mt-2 text-muted";
            estimate.textContent = "Models changed: check run size again.";
        }
    }

    function syncSegmentation() {
        if (!segmentation) return;
        const eligible = configs.filter(config => data.segmentation.includes(config.base));
        if (!eligible.some(config => config.key === segmentationChoice)) segmentationChoice = eligible[0]?.key || "";
        segmentation.replaceChildren(...(eligible.length
            ? eligible.map(config => new Option(config.name, config.key, false, config.key === segmentationChoice))
            : [new Option("Add a gradient boosting configuration first", "", true, true)]));
        segmentation.disabled = !eligible.length;
    }
    segmentation?.addEventListener("change", () => { segmentationChoice = segmentation.value; });

    const reuseButtons = form.querySelectorAll("[data-shortlist]");

    function renderRows() {
        rows.replaceChildren(...configs.map((config, index) => {
            const row = element("tr");
            const count = candidateCount(config);
            row.dataset.config = config.key;
            row.append(
                element("td", "fw-semibold", config.name),
                element("td", "small", typeText(config)),
                element("td", "small text-muted", settingsSummary(config)),
                element("td", `text-end small ${count > MAX_CANDIDATES ? "text-danger" : ""}`, count === 1 ? "1 (fixed)" : `${count} (tuned)`),
            );
            const actions = element("td", "text-end text-nowrap");
            const group = element("div", "btn-group btn-group-sm");
            const edit = button("Edit", "btn-outline-primary", `Edit ${config.name}`);
            const copy = button("Duplicate", "btn-outline-secondary", `Duplicate ${config.name}`);
            const remove = button("Delete", "btn-outline-danger", `Delete ${config.name}`);
            [edit, copy, remove].forEach(node => { node.disabled = Boolean(draft); });
            edit.addEventListener("click", () => openEditor({...clone(config), index}));
            copy.addEventListener("click", () => openEditor({...clone(config), key: null, index: null, name: copyName(config.name)}));
            remove.addEventListener("click", () => {
                if (!window.confirm(`Delete ${config.name}?`)) return;
                configs.splice(index, 1);
                renderRows();
            });
            group.append(edit, copy, remove);
            actions.append(group);
            row.append(actions);
            return row;
        }));
        typePicker.disabled = addButton.disabled = Boolean(draft);
        reuseButtons.forEach(node => { node.disabled = Boolean(draft); });
        sync();
    }

    function copyName(name) {
        for (let n = 1; ; n += 1) {
            const suffix = n === 1 ? " (copy)" : ` (copy ${n})`;
            const candidate = name.slice(0, MAX_NAME - suffix.length) + suffix;
            if (!configs.some(config => config.name.toLowerCase() === candidate.toLowerCase())) return candidate;
        }
    }

    function clamp(param, raw) {
        let value = Number(raw);
        if (!Number.isFinite(value)) value = param.min;
        value = Math.min(param.max, Math.max(param.min, value));
        return param.integer ? Math.round(value) : Math.round(value * 1000) / 1000;
    }

    function numberEditor(values, param, label) {
        const list = element("div", "d-flex flex-wrap gap-2 align-items-center");
        values.forEach((value, index) => {
            const group = element("div", "input-group input-group-sm flex-nowrap");
            group.style.width = "10.5rem";
            const minus = button("\u2212", "btn-outline-secondary", `Decrease ${label} value ${index + 1}`);
            const input = element("input", "form-control text-center");
            Object.assign(input, {type: "number", min: param.min, max: param.max, step: param.integer ? 1 : "any", value});
            input.setAttribute("aria-label", `${label} value ${index + 1}`);
            const plus = button("+", "btn-outline-secondary", `Increase ${label} value ${index + 1}`);
            const remove = button("\u00d7", "btn-outline-danger", `Remove ${label} value ${index + 1}`);
            remove.disabled = values.length === 1;
            const set = next => {
                values[index] = clamp(param, next);
                input.value = values[index];
                updateDraftCount();
            };
            minus.addEventListener("click", () => set(Number(input.value) - param.step));
            plus.addEventListener("click", () => set(Number(input.value) + param.step));
            input.addEventListener("change", () => set(input.value));
            remove.addEventListener("click", () => {
                values.splice(index, 1);
                renderEditor();
            });
            group.append(minus, input, plus, remove);
            list.append(group);
        });
        const add = button("+ Add value", "btn-sm btn-outline-primary");
        add.disabled = values.length >= MAX_VALUES;
        add.addEventListener("click", () => {
            const taken = new Set(values);
            let next = clamp(param, values[values.length - 1] + param.step);
            for (let tries = 0; taken.has(next) && tries < 400; tries += 1) {
                const candidate = clamp(param, next + param.step);
                next = candidate === next ? clamp(param, param.min + tries * param.step) : candidate;
            }
            if (!taken.has(next)) values.push(next);
            renderEditor();
        });
        const spreadToggle = button("Spread\u2026", "btn-sm btn-link");
        spreadToggle.title = "Fill evenly spaced values between two limits";
        list.append(add, spreadToggle);
        const spread = element("div", "input-group input-group-sm mt-2");
        spread.style.maxWidth = "28rem";
        spread.hidden = true;
        const fields = [["From", Math.min(...values)], ["to", Math.max(...values)], ["values", Math.min(MAX_VALUES, Math.max(3, values.length))]].map(([text, value]) => {
            const input = element("input", "form-control");
            Object.assign(input, {type: "number", value, step: "any"});
            input.setAttribute("aria-label", `${label} spread ${text}`);
            spread.append(element("span", "input-group-text", text), input);
            return input;
        });
        const apply = button("Apply", "btn-outline-primary");
        spread.append(apply);
        spreadToggle.addEventListener("click", () => { spread.hidden = !spread.hidden; });
        apply.addEventListener("click", () => {
            const [low, high] = [clamp(param, fields[0].value), clamp(param, fields[1].value)].sort((a, b) => a - b);
            const count = Math.min(MAX_VALUES, Math.max(1, Math.round(Number(fields[2].value) || 1)));
            const generated = count === 1 ? [low] : Array.from({length: count}, (_, i) => clamp(param, low + ((high - low) * i) / (count - 1)));
            values.splice(0, values.length, ...unique(generated));
            renderEditor();
        });
        const wrapper = element("div");
        wrapper.append(list, spread);
        return wrapper;
    }

    function orderEditor(values, param, label) {
        const list = element("div", "d-flex flex-wrap gap-2 align-items-center");
        values.forEach((value, index) => {
            const group = element("div", "input-group input-group-sm flex-nowrap w-auto");
            param.parts.forEach((part, position) => {
                group.append(element("span", "input-group-text", part));
                const select = element("select", "form-select");
                select.setAttribute("aria-label", `${label} ${index + 1} ${part}`);
                for (const option of [0, 1, 2]) select.append(new Option(option, option, false, value[position] === option));
                select.addEventListener("change", () => {
                    value[position] = Number(select.value);
                    updateDraftCount();
                });
                group.append(select);
            });
            if (param.period) group.append(element("span", "input-group-text", `\u00d7 ${param.period}`));
            const remove = button("\u00d7", "btn-outline-danger", `Remove ${label} ${index + 1}`);
            remove.disabled = values.length === 1;
            remove.addEventListener("click", () => {
                values.splice(index, 1);
                renderEditor();
            });
            group.append(remove);
            list.append(group);
        });
        const add = button("+ Add order", "btn-sm btn-outline-primary");
        add.disabled = values.length >= MAX_VALUES;
        add.addEventListener("click", () => {
            const taken = new Set(values.map(keyOf));
            const combos = [0, 1, 2].flatMap(a => [0, 1, 2].flatMap(b => [0, 1, 2].map(c => [a, b, c])));
            values.push(combos.find(combo => !taken.has(keyOf(combo))) || [...values[values.length - 1]]);
            renderEditor();
        });
        list.append(add);
        return list;
    }

    function choiceEditor(values, param, id) {
        const list = element("div");
        param.options.forEach(([value, text], position) => {
            const wrap = element("div", "form-check form-check-inline");
            const input = element("input", "form-check-input");
            Object.assign(input, {type: "checkbox", id: `${id}-${position}`, checked: values.includes(value)});
            input.addEventListener("change", () => {
                const next = param.options.map(([option]) => option)
                    .filter(option => (option === value ? input.checked : values.includes(option)));
                if (!next.length) {
                    input.checked = true;
                    return;
                }
                values.splice(0, values.length, ...next);
                updateDraftCount();
            });
            const labelNode = element("label", "form-check-label", text);
            labelNode.htmlFor = input.id;
            wrap.append(input, labelNode);
            list.append(wrap);
        });
        return list;
    }

    function updateDraftCount() {
        const node = editor.querySelector("[data-draft-count]");
        if (!draft || !node) return;
        const count = candidateCount(draft);
        node.className = `small mb-2 ${count > MAX_CANDIDATES ? "text-danger fw-semibold" : "text-muted"}`;
        node.textContent = count > MAX_CANDIDATES
            ? `${count} combinations: remove values to get to ${MAX_CANDIDATES} or fewer.`
            : count === 1
                ? "1 candidate: a fixed configuration, scored as it stands."
                : `${count} combinations: tuned on earlier weeks only, then the winner is scored.`;
    }

    function openEditor(next) {
        draft = next;
        problem.hidden = true;
        renderEditor();
        renderRows();
        editor.scrollIntoView({behavior: "smooth", block: "nearest"});
        editor.querySelector("input")?.focus();
    }

    function closeEditor() {
        draft = null;
        editor.hidden = true;
        editor.replaceChildren();
        renderRows();
    }

    function renderEditor() {
        if (!draft) return;
        const type = TYPES[family(draft.base)];
        editor.hidden = false;
        const header = element("div", "card-header fw-semibold", draft.index === null || draft.index === undefined ? `Add ${type.label}` : `Edit ${draft.name}`);
        const body = element("div", "card-body");
        const nameRow = element("div", "row g-2 mb-2");
        const nameCol = element("div", "col-md-6");
        const nameLabel = element("label", "form-label", "Name");
        nameLabel.htmlFor = "config-name";
        const name = element("input", "form-control");
        Object.assign(name, {id: "config-name", maxLength: MAX_NAME, value: draft.name, placeholder: "e.g. Boosting, deeper trees"});
        name.addEventListener("input", () => { draft.name = name.value; });
        nameCol.append(nameLabel, name);
        nameRow.append(nameCol);
        if (type.bases.length > 1) {
            const inputCol = element("div", "col-md-6");
            const inputLabel = element("label", "form-label", "Inputs");
            inputLabel.htmlFor = "config-inputs";
            const inputs = element("select", "form-select");
            inputs.id = "config-inputs";
            type.bases.forEach(base => inputs.append(new Option(data.models[base], base, false, base === draft.base)));
            inputs.addEventListener("change", () => {
                const previous = defaultName(draft.base);
                draft.base = inputs.value;
                if (!draft.name || draft.name === previous) draft.name = defaultName(draft.base);
                renderEditor();
            });
            inputCol.append(inputLabel, inputs);
            nameRow.append(inputCol);
        }
        body.append(nameRow, element("p", "small text-muted", [type.help, INPUT_HELP[draft.base]].filter(Boolean).join(" ")));
        for (const param of PARAMS[family(draft.base)]) {
            if (param.kind === "fixed") continue;
            const row = element("div", "mb-2");
            row.append(element("div", "small fw-semibold mb-1", param.label + (param.kind === "number" ? ` (${param.min}\u2013${param.max})` : "")));
            const values = draft.grid[param.key];
            if (param.kind === "number") row.append(numberEditor(values, param, param.label));
            else if (param.kind === "order") row.append(orderEditor(values, param, param.label));
            else row.append(choiceEditor(values, param, `config-${param.key}`));
            body.append(row);
        }
        const count = element("p", "small mb-2");
        count.dataset.draftCount = "";
        const error = element("p", "small text-danger mb-2");
        error.hidden = true;
        error.setAttribute("role", "alert");
        const actions = element("div", "d-flex gap-2");
        const save = button("Save configuration", "btn-primary");
        const cancel = button("Cancel", "btn-outline-secondary");
        const reset = button("Reset values", "btn-link btn-sm ms-auto");
        save.addEventListener("click", () => {
            const message = saveDraft();
            if (message) {
                error.textContent = message;
                error.hidden = false;
            }
        });
        cancel.addEventListener("click", closeEditor);
        reset.addEventListener("click", () => {
            draft.grid = normalise(draft.base, data.defaults[family(draft.base)]);
            renderEditor();
        });
        actions.append(save, cancel, reset);
        body.append(count, error, actions);
        editor.replaceChildren(header, body);
        updateDraftCount();
    }

    function saveDraft() {
        const name = draft.name.trim();
        if (!name) return "Give this configuration a name.";
        const editing = draft.index !== null && draft.index !== undefined;
        const others = configs.filter((_, index) => !editing || index !== draft.index);
        if (others.some(config => config.name.toLowerCase() === name.toLowerCase())) return `${name} is already in the list: use a different name.`;
        if (candidateCount(draft) > MAX_CANDIDATES) return `Remove values: at most ${MAX_CANDIDATES} combinations per configuration.`;
        const previous = editing ? configs[draft.index] : null;
        const key = previous && previous.base === draft.base ? previous.key : nextKey(draft.base);
        const saved = {key, base: draft.base, name, grid: clone(draft.grid)};
        if (previous) {
            if (segmentationChoice === previous.key) segmentationChoice = key;
            configs.splice(draft.index, 1, saved);
        } else {
            configs.push(saved);
        }
        closeEditor();
        return "";
    }

    Object.entries(TYPES).forEach(([type, info]) => typePicker.append(new Option(info.label, type)));
    addButton.addEventListener("click", () => {
        const base = TYPES[typePicker.value].bases[0];
        openEditor({key: null, index: null, base, name: copyNameFor(defaultName(nextKey(base))), grid: normalise(base, data.defaults[family(base)])});
    });
    includedMethods.forEach(input => input.addEventListener("change", sync));
    const copyNameFor = name => (configs.some(config => config.name.toLowerCase() === name.toLowerCase()) ? copyName(name) : name);
    reuseButtons.forEach(node => node.addEventListener("click", () => {
        const item = data.shortlist[node.dataset.shortlist];
        const mode = node.dataset.mode;
        const suffix = ` (run ${item.run_id}, ${mode})`;
        const name = copyNameFor(item.name.slice(0, MAX_NAME - suffix.length) + suffix);
        openEditor({base: item.base, name, grid: normalise(item.base, item[mode])});
    }));

    form.addEventListener("submit", event => {
        let message = "";
        const bases = new Set(configs.map(config => config.base));
        if (draft) message = "Save or cancel the configuration you are editing first.";
        else if (configs.some(config => candidateCount(config) > MAX_CANDIDATES)) message = `A configuration has more than ${MAX_CANDIDATES} combinations: edit it first.`;
        else if (bases.has("gradient_boosting_events") && !bases.has("gradient_boosting_seasonal")) {
            message = "Business-event boosting needs a seasonal-cycle boosting configuration as its event-free comparator.";
        }
        if (message) {
            event.preventDefault();
            problem.textContent = message;
            problem.hidden = false;
            document.getElementById("model-builder-fieldset").scrollIntoView({behavior: "smooth"});
            return;
        }
        sync();
    });
    renderRows();
});
