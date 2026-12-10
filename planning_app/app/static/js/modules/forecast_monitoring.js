document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("monitoring-focus");
    const group = document.getElementById("monitoring-group");
    if (group) group.addEventListener("change", () => {
        const lead = document.getElementById("monitoring-lead");
        if (lead) lead.disabled = true;
        form.requestSubmit();
    });

    const status = document.getElementById("monitoring-status");
    if (status) status.addEventListener("change", () => {
        const rows = [...document.querySelectorAll("[data-monitoring-state]")];
        let visible = 0;
        rows.forEach(row => {
            row.hidden = status.value !== "all" && row.dataset.monitoringState !== status.value;
            if (!row.hidden) visible += 1;
        });
        document.getElementById("monitoring-record-count").textContent = `${visible} entries`;
        document.getElementById("monitoring-no-matches").hidden = visible !== 0;
    });

    const canvas = document.getElementById("monitoring-intake-chart");
    if (!canvas) return;
    const message = document.getElementById("monitoring-chart-status");
    if (typeof Chart === "undefined") {
        message.textContent = "Charts could not load. Use Weekly records below for the exact values.";
        return;
    }
    const records = JSON.parse(document.getElementById("monitoring-chart-data").textContent);
    const methods = [...new Set(records.map(row => row.method))];
    const dates = [...new Set(records.map(row => row.week))].sort();
    const weeks = [];
    for (let date = new Date(`${dates[0]}T00:00:00Z`); date.toISOString().slice(0, 10) <= dates.at(-1); date.setUTCDate(date.getUTCDate() + 7)) {
        weeks.push(date.toISOString().slice(0, 10));
    }
    const labels = weeks.map(week => `${week.slice(8, 10)}/${week.slice(5, 7)}/${week.slice(0, 4)}`);
    const actuals = new Map(records.filter(row => row.actual !== null).map(row => [row.week, Number(row.actual)]));
    const byMethod = new Map(methods.map(method => [
        method, new Map(records.filter(row => row.method === method).map(row => [row.week, row])),
    ]));
    const preferred = methods.filter(method => /combined|same.week.last.year/i.test(method));
    const defaults = new Set([...new Set([...preferred, ...methods])].slice(0, 2));
    const controls = document.getElementById("monitoring-method-options");
    const inputs = methods.map((method, index) => {
        const label = document.createElement("label");
        label.className = "form-check-label small";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.className = "form-check-input me-1";
        input.checked = defaults.has(method);
        input.value = String(index);
        label.append(input, document.createTextNode(method));
        controls.append(label);
        return input;
    });
    const exact = new Intl.NumberFormat("en-GB", {style: "currency", currency: "GBP", maximumFractionDigits: 2});
    const compact = new Intl.NumberFormat("en-GB", {notation: "compact"});
    let intakeChart;
    let errorChart;
    const originalMessage = message.textContent;

    function render() {
        if (intakeChart) intakeChart.destroy();
        if (errorChart) errorChart.destroy();
        const colour = getComputedStyle(document.body).color;
        const root = getComputedStyle(document.documentElement);
        const datasets = inputs.flatMap((input, index) => {
            if (!input.checked) return [];
            const method = methods[index];
            const values = byMethod.get(method);
            return [{
                label: method,
                data: weeks.map(week => values.has(week) ? Number(values.get(week).forecast) : null),
                borderColor: root.getPropertyValue(`--ai-year-${index % 6 + 1}`).trim() || "#0d6efd",
                backgroundColor: root.getPropertyValue(`--ai-year-${index % 6 + 1}`).trim() || "#0d6efd",
                borderDash: index >= 6 ? [5, 3] : [],
                borderWidth: 2, pointRadius: 3, spanGaps: false,
            }];
        });
        message.textContent = datasets.length ? originalMessage : "Choose a chart method to compare with actual intake.";
        function options(error) {
            return {
                responsive: true, maintainAspectRatio: false,
                interaction: {mode: "index", intersect: false},
                plugins: {
                    legend: {labels: {color: colour}},
                    tooltip: {callbacks: {label: item => `${item.dataset.label}: ${exact.format(item.parsed.y)}`}},
                },
                scales: {
                    x: {ticks: {color: colour, maxTicksLimit: 12}, title: {display: true, text: "Target week starting", color: colour}},
                    y: {beginAtZero: true, ticks: {color: colour, callback: value => `\u00a3${compact.format(value)}`},
                        title: {display: true, text: error ? "Forecast minus actual (GBP)" : "Weekly intake (GBP)", color: colour}},
                },
            };
        }
        intakeChart = new Chart(canvas, {
            type: "line",
            data: {labels, datasets: [{
                label: "Actual intake", data: weeks.map(week => actuals.get(week) ?? null),
                borderColor: colour, backgroundColor: colour, borderWidth: 3,
                pointStyle: "rectRot", pointRadius: 4, spanGaps: false,
            }, ...datasets]},
            options: options(false),
        });
        const errorCanvas = document.getElementById("monitoring-error-chart");
        if (errorCanvas) errorChart = new Chart(errorCanvas, {
            type: "bar",
            data: {labels, datasets: datasets.map(dataset => ({
                ...dataset,
                data: weeks.map(week => {
                    const row = byMethod.get(dataset.label).get(week);
                    return row && row.error !== null ? Number(row.error) : null;
                }),
            }))},
            options: options(true),
        });
    }
    inputs.forEach(input => input.addEventListener("change", render));
    render();
    new MutationObserver(render).observe(document.documentElement, {
        attributes: true, attributeFilter: ["data-bs-theme", "data-theme"],
    });
});
