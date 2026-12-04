document.addEventListener("DOMContentLoaded", () => {
    const dataElement = document.getElementById("rolling-chart-data");
    if (!dataElement) return;

    const status = document.getElementById("rolling-chart-status");
    if (typeof Chart === "undefined") {
        status.textContent = "Charts could not load. The saved scores and predictions remain available in the tables below.";
        return;
    }

    const data = JSON.parse(dataElement.textContent);
    const methodSelect = document.getElementById("rolling-method");
    const leadSelect = document.getElementById("rolling-lead");
    const periodSelect = document.getElementById("rolling-period");
    const defaultsToggle = document.getElementById("rolling-defaults");
    const allMethods = [];
    for (const row of data.predictions) {
        if (!allMethods.some(method => method.model === row.model && method.variant === row.variant)) {
            allMethods.push({model: row.model, variant: row.variant});
        }
    }
    let methods = [];
    function populateMethods(preferred) {
        methods = allMethods.filter(method => !defaultsToggle || defaultsToggle.checked || method.variant !== "Default");
        methodSelect.replaceChildren();
        methods.forEach((method, index) => {
            methodSelect.add(new Option(`${data.names[method.model] || method.model} — ${method.variant}`, index));
        });
        const index = preferred ? methods.findIndex(method =>
            method.model === preferred.model && method.variant === preferred.variant
        ) : -1;
        if (index >= 0) methodSelect.value = String(index);
        methodSelect.disabled = !methods.length;
    }
    populateMethods(data.preferred);
    for (let lead = 1; lead <= data.horizon; lead++) {
        leadSelect.add(new Option(`${lead} week${lead === 1 ? "" : "s"} ahead`, lead));
    }

    let actualChart;
    let leadChart;
    let monthChart;
    function render() {
        const method = methods[Number(methodSelect.value)];
        if (!method) {
            status.textContent = "No tuned methods or benchmarks are available. Enable configured defaults or review the run errors.";
            return;
        }
        const lead = Number(leadSelect.value);
        const period = (data.review_periods || []).find(item => periodSelect && item.group === periodSelect.value);
        const inPeriod = row => {
            if (!period) return true;
            if (row.reviews) return row.reviews.includes(period.group);
            const key = period.recurring ? row.target.slice(5) : row.target;
            return period.start <= period.end
                ? period.start <= key && key <= period.end
                : key >= period.start || key <= period.end;
        };
        const rows = data.predictions.filter(row =>
            row.model === method.model && row.variant === method.variant && row.lead === lead && inPeriod(row)
        ).sort((a, b) => a.target.localeCompare(b.target));
        const byTarget = new Map(rows.map(row => [row.target, row]));
        const labels = [];
        if (rows.length) {
            const date = new Date(`${rows[0].target}T00:00:00Z`);
            const end = rows[rows.length - 1].target;
            while (date.toISOString().slice(0, 10) <= end) {
                labels.push(date.toISOString().slice(0, 10));
                date.setUTCDate(date.getUTCDate() + 7);
            }
        }
        const score = (model, variant, n) => {
            const group = period ? `${period.group} / Lead ${n}` : `Lead ${n}`;
            const row = data.scores.find(item =>
                item.model === model && item.variant === variant && item.group === group
            );
            return row && row.wape !== null ? Number(row.wape) : null;
        };
        const leads = Array.from({length: data.horizon}, (_, index) => index + 1);
        const styles = getComputedStyle(document.documentElement);
        const textColour = styles.getPropertyValue("--bs-body-color").trim();
        const gridColour = styles.getPropertyValue("--bs-border-color").trim();
        const actualColour = styles.getPropertyValue("--bs-primary-text-emphasis").trim();
        const predictedColour = styles.getPropertyValue("--bs-warning-text-emphasis").trim();
        const axis = text => ({
            ticks: {color: textColour}, grid: {color: gridColour},
            title: {display: true, text, color: textColour}
        });
        const plugins = {legend: {labels: {color: textColour}}};
        const translucent = colour => /^#[0-9a-f]{6}$/i.test(colour) ? `${colour}33` : colour;
        const ranged = rows.filter(row => row.low !== undefined && row.high !== undefined);
        const band = ranged.length ? [
            {label: "80% range (low)", data: labels.map(label => byTarget.has(label) && byTarget.get(label).low !== undefined ? Number(byTarget.get(label).low) : null), borderColor: "transparent", backgroundColor: "transparent", pointRadius: 0},
            {label: "80% range", data: labels.map(label => byTarget.has(label) && byTarget.get(label).high !== undefined ? Number(byTarget.get(label).high) : null), borderColor: "transparent", backgroundColor: translucent(predictedColour), pointRadius: 0, fill: "-1"}
        ] : [];
        if (actualChart) actualChart.destroy();
        if (leadChart) leadChart.destroy();
        if (monthChart) monthChart.destroy();
        actualChart = new Chart(document.getElementById("rolling-actual-chart"), {
            type: "line",
            data: {
                labels,
                datasets: [
                    {label: "Actual GBP", data: labels.map(label => byTarget.has(label) ? Number(byTarget.get(label).actual) : null), borderColor: actualColour, backgroundColor: actualColour, pointRadius: 2},
                    {label: "Predicted GBP", data: labels.map(label => byTarget.has(label) ? Number(byTarget.get(label).prediction) : null), borderColor: predictedColour, backgroundColor: predictedColour, borderDash: [5, 3], pointRadius: 2},
                    ...band
                ]
            },
            options: {responsive: true, maintainAspectRatio: false, spanGaps: false,
                plugins: {...plugins, legend: {labels: {color: textColour, filter: item => item.text !== "80% range (low)"}}},
                scales: {y: axis("Weekly net GBP"), x: axis("Target week starting")}}
        });
        leadChart = new Chart(document.getElementById("rolling-lead-chart"), {
            type: "bar",
            data: {
                labels: leads.map(String),
                datasets: [
                    {label: "Selected method", data: leads.map(n => score(method.model, method.variant, n)), backgroundColor: actualColour},
                    {label: "Same financial week last year", data: leads.map(n => score("seasonal_naive", "Baseline", n)), backgroundColor: predictedColour},
                    {label: "Repeat previous week", data: leads.map(n => score("previous_week", "Baseline", n)), backgroundColor: styles.getPropertyValue("--bs-secondary-color").trim()}
                ]
            },
            options: {responsive: true, maintainAspectRatio: false, plugins,
                scales: {y: {...axis("WAPE (%)"), beginAtZero: true}, x: axis("Lead (weeks)")}}
        });
        const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
        const monthErrors = months.map(() => []);
        for (const row of data.predictions) {
            if (row.model === method.model && row.variant === method.variant && inPeriod(row)) {
                monthErrors[Number(row.target.slice(5, 7)) - 1].push(Number(row.prediction) - Number(row.actual));
            }
        }
        monthChart = new Chart(document.getElementById("rolling-month-chart"), {
            type: "bar",
            data: {
                labels: months,
                datasets: [{
                    label: "Average error GBP (+ over, − under)",
                    data: monthErrors.map(values => values.length ? values.reduce((a, b) => a + b, 0) / values.length : null),
                    backgroundColor: monthErrors.map(values => values.length && values.reduce((a, b) => a + b, 0) > 0 ? predictedColour : actualColour)
                }]
            },
            options: {responsive: true, maintainAspectRatio: false, plugins,
                scales: {y: axis("Average error (GBP)"), x: axis("Target month")}}
        });
        status.textContent = rows.length
            ? `${rows.length} eligible forecast pairs shown at lead ${lead}${period ? ` in ${period.label}` : ""}. Lines break at unavailable target weeks.`
            : `No eligible forecast pairs at lead ${lead}${period ? ` in ${period.label}` : ""}.`;
        if (ranged.length) {
            const hits = ranged.filter(row => Number(row.low) <= Number(row.actual) && Number(row.actual) <= Number(row.high)).length;
            status.textContent += ` Shaded 80% range uses only errors known before each forecast: ${hits} of ${ranged.length} actuals fell inside.`;
        }
        if (period && !data.scores.some(row => row.group.startsWith(`${period.group} / Lead `))) {
            status.textContent += " This older run has no saved lead-by-period scores; rerun to populate that comparison.";
        }
    }
    methodSelect.addEventListener("change", render);
    leadSelect.addEventListener("change", render);
    if (periodSelect) periodSelect.addEventListener("change", render);
    if (defaultsToggle) defaultsToggle.addEventListener("change", () => {
        const selected = methods[Number(methodSelect.value)];
        populateMethods(selected);
        render();
    });
    render();
    new MutationObserver(render).observe(document.documentElement, {
        attributes: true, attributeFilter: ["data-bs-theme"]
    });
});
