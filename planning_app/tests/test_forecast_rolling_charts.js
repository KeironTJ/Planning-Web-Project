const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "..", "app", "static", "js", "modules", "forecast_rolling_charts.js"), "utf8");

function setup(chartAvailable = true, customise = () => {}) {
    const data = {
        horizon: 2,
        names: {regression: "Regression", seasonal_naive: "Seasonal baseline"},
        predictions: [
            {model: "regression", variant: "Tuned", lead: 1, target: "2026-01-05", actual: "100", prediction: "90"},
            {model: "regression", variant: "Tuned", lead: 1, target: "2026-01-19", actual: "120", prediction: "130"},
            {model: "regression", variant: "Tuned", lead: 2, target: "2026-01-12", actual: "110", prediction: "105"},
            {model: "seasonal_naive", variant: "Baseline", lead: 1, target: "2026-01-05", actual: "100", prediction: "80"}
        ],
        scores: [
            {model: "regression", variant: "Tuned", group: "Lead 1", wape: "10"},
            {model: "regression", variant: "Tuned", group: "Lead 2", wape: null},
            {model: "seasonal_naive", variant: "Baseline", group: "Lead 1", wape: "20"}
        ]
    };
    customise(data);
    const elements = {};
    for (const id of ["rolling-chart-data", "rolling-chart-status", "rolling-method", "rolling-lead", "rolling-actual-chart", "rolling-lead-chart", "rolling-month-chart", "rolling-period", "rolling-defaults"]) {
        elements[id] = {
            value: "", checked: false, options: [], listeners: {},
            replaceChildren() { this.options = []; this.value = ""; },
            add(option) { this.options.push(option); if (this.options.length === 1) this.value = String(option.value); },
            addEventListener(event, callback) { this.listeners[event] = callback; }
        };
    }
    elements["rolling-chart-data"].textContent = JSON.stringify(data);
    const charts = [];
    class Chart {
        constructor(element, config) { this.element = element; this.config = config; charts.push(this); }
        destroy() { this.destroyed = true; }
    }
    const theme = {
        "--bs-body-color": "#212529", "--bs-border-color": "#dee2e6",
        "--bs-primary-text-emphasis": "#052c65", "--bs-warning-text-emphasis": "#664d03",
        "--bs-secondary-color": "#6c757d"
    };
    let themeChanged;
    const context = {
        document: {
            getElementById: id => elements[id],
            addEventListener: (event, callback) => callback()
        },
        getComputedStyle: () => ({getPropertyValue: name => theme[name]}),
        MutationObserver: class {
            constructor(callback) { themeChanged = callback; }
            observe() {}
        },
        Option: class { constructor(text, value) { this.text = text; this.value = value; } },
        ...(chartAvailable ? {Chart} : {})
    };
    vm.runInNewContext(script, context);
    return {elements, charts, setTheme: next => { Object.assign(theme, next); themeChanged(); }};
}

test("plots saved values at a selected lead, with gaps and the seasonal comparator", () => {
    const {elements, charts} = setup();
    assert.deepEqual(Array.from(charts[0].config.data.labels), ["2026-01-05", "2026-01-12", "2026-01-19"]);
    assert.deepEqual(Array.from(charts[0].config.data.datasets[0].data), [100, null, 120]);
    assert.deepEqual(Array.from(charts[0].config.data.datasets[1].data), [90, null, 130]);
    assert.deepEqual(Array.from(charts[1].config.data.datasets[0].data), [10, null]);
    assert.deepEqual(Array.from(charts[1].config.data.datasets[1].data), [20, null]);
    elements["rolling-lead"].value = "2";
    elements["rolling-lead"].listeners.change();
    assert.equal(charts[0].destroyed, true);
    assert.deepEqual(Array.from(charts[3].config.data.datasets[1].data), [105]);
    assert.match(elements["rolling-chart-status"].textContent, /1 eligible forecast pairs/);
    elements["rolling-method"].value = "1";
    elements["rolling-method"].listeners.change();
    assert.match(elements["rolling-chart-status"].textContent, /No eligible forecast pairs/);
});

test("explains when the chart library is unavailable", () => {
    const {elements, charts} = setup(false);
    assert.equal(charts.length, 0);
    assert.match(elements["rolling-chart-status"].textContent, /could not load/);
});

test("filters the selected period and compares both lag-one and seasonal baselines at each lead", () => {
    const {elements, charts} = setup(true, data => {
        data.review_periods = [{label: "Early January", group: "Review: Early January", start: "01-01", end: "01-12", recurring: true}];
        data.scores.push(
            {model: "regression", variant: "Tuned", group: "Review: Early January / Lead 1", wape: "10"},
            {model: "seasonal_naive", variant: "Baseline", group: "Review: Early January / Lead 1", wape: "20"},
            {model: "previous_week", variant: "Baseline", group: "Review: Early January / Lead 1", wape: "5"}
        );
    });
    elements["rolling-period"].value = "Review: Early January";
    elements["rolling-period"].listeners.change();
    assert.deepEqual(Array.from(charts[3].config.data.labels), ["2026-01-05"]);
    assert.deepEqual(Array.from(charts[4].config.data.datasets[0].data), [10, null]);
    assert.deepEqual(Array.from(charts[4].config.data.datasets[2].data), [5, null]);
    assert.match(elements["rolling-chart-status"].textContent, /in Early January/);
});

test("defaults are retained but hidden until requested, and the preferred method is selected", () => {
    const {elements} = setup(true, data => {
        data.predictions.unshift({model: "regression", variant: "Default", lead: 1, target: "2026-01-05", actual: "100", prediction: "80"});
        data.preferred = {model: "seasonal_naive", variant: "Baseline"};
    });
    assert.equal(elements["rolling-method"].options.length, 2);
    assert.equal(elements["rolling-method"].value, "1");
    elements["rolling-defaults"].checked = true;
    elements["rolling-defaults"].listeners.change();
    assert.equal(elements["rolling-method"].options.length, 3);
    assert.equal(elements["rolling-method"].value, "2");
});

test("theme changes redraw both charts with readable labels without changing saved values", () => {
    const {charts, setTheme} = setup();
    setTheme({"--bs-body-color": "#dee2e6", "--bs-primary-text-emphasis": "#6ea8fe"});
    assert.equal(charts[0].destroyed, true);
    assert.equal(charts[1].destroyed, true);
    assert.equal(charts[2].destroyed, true);
    for (const chart of charts.slice(3)) {
        assert.equal(chart.config.options.plugins.legend.labels.color, "#dee2e6");
        assert.equal(chart.config.options.scales.y.ticks.color, "#dee2e6");
    }
    assert.equal(charts[3].config.data.datasets[0].borderColor, "#6ea8fe");
    assert.deepEqual(Array.from(charts[3].config.data.datasets[0].data), [100, null, 120]);
});

test("shades prior-only ranges, reports their hit rate and plots average error by month", () => {
    const {elements, charts} = setup(true, data => {
        data.predictions[0].low = 85;
        data.predictions[0].high = 95;
        data.predictions[1].low = 115;
        data.predictions[1].high = 140;
    });
    const band = charts[0].config.data.datasets[3];
    assert.equal(band.fill, "-1");
    assert.deepEqual(Array.from(band.data), [95, null, 140]);
    assert.deepEqual(Array.from(charts[0].config.data.datasets[2].data), [85, null, 115]);
    assert.match(elements["rolling-chart-status"].textContent, /1 of 2 actuals fell inside/);
    const months = Array.from(charts[2].config.data.datasets[0].data);
    assert.equal(months[0], (-10 + 10 - 5) / 3);
    assert.equal(months[1], null);
});

test("older runs without ranges keep two series and no range message", () => {
    const {elements, charts} = setup();
    assert.equal(charts[0].config.data.datasets.length, 2);
    assert.doesNotMatch(elements["rolling-chart-status"].textContent, /80% range/);
});
