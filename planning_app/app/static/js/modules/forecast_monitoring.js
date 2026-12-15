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

    const waterfallElement = document.getElementById("monitoring-waterfall-data");
    const leadCanvas = document.getElementById("monitoring-lead-chart");
    let leadChart;
    function renderLeadChart() {
        if (!leadCanvas || !waterfallElement) return;
        const message = document.getElementById("monitoring-lead-chart-status");
        if (typeof Chart === "undefined") {
            message.textContent = "Charts could not load. Use the WAPE-by-lead table below.";
            return;
        }
        const data = JSON.parse(waterfallElement.textContent);
        if (leadChart) leadChart.destroy();
        const root = getComputedStyle(document.documentElement);
        const colour = getComputedStyle(document.body).color;
        const datasets = data.scores.map((row, index) => ({
            label: row.method,
            data: row.cells.map(cell => cell.wape),
            scoredWeeks: row.cells.map(cell => cell.scored),
            borderColor: root.getPropertyValue(`--ai-year-${index % 6 + 1}`).trim() || "#0d6efd",
            backgroundColor: root.getPropertyValue(`--ai-year-${index % 6 + 1}`).trim() || "#0d6efd",
            borderWidth: 2, pointRadius: row.cells.map(cell => cell.scored ? 3 : 0),
            spanGaps: false, tension: 0.2,
        }));
        leadChart = new Chart(leadCanvas, {
            type: "line",
            data: {
                labels: data.leads.map(lead => lead === 0 ? "Current week" : `${lead}d`),
                datasets,
            },
            options: {
                responsive: true, maintainAspectRatio: false,
                interaction: {mode: "index", intersect: false},
                plugins: {
                    legend: {labels: {color: colour}},
                    tooltip: {callbacks: {
                        label: item => {
                            const value = item.parsed.y;
                            const scored = item.dataset.scoredWeeks[item.dataIndex];
                            return `${item.dataset.label}: ${value === null ? "not scored" : `${Number(value).toFixed(1)}% WAPE`} (n=${scored})`;
                        },
                    }},
                },
                scales: {
                    x: {ticks: {color: colour}, title: {display: true, text: "Issue lead", color: colour}},
                    y: {beginAtZero: true, ticks: {color: colour, callback: value => `${value}%`},
                        title: {display: true, text: "WAPE (lower is better)", color: colour}},
                },
            },
        });
    }

    const vintageSelect = document.getElementById("monitoring-vintage-method");
    const vintageTable = document.getElementById("monitoring-vintage-table");
    if (waterfallElement && vintageSelect && vintageTable) {
        const data = JSON.parse(waterfallElement.textContent);
        const exact = new Intl.NumberFormat("en-GB", {
            style: "currency", currency: "GBP", maximumFractionDigits: 2,
        });
        const dateFormat = new Intl.DateTimeFormat("en-GB", {
            day: "2-digit", month: "short", year: "numeric", timeZone: "UTC",
        });
        data.methods.forEach(method => vintageSelect.add(new Option(method, method)));
        vintageSelect.value = data.methods.includes("SARIMA") ? "SARIMA" : data.methods[0];

        function renderVintageTable() {
            const head = vintageTable.querySelector("thead");
            const body = vintageTable.querySelector("tbody");
            head.replaceChildren();
            body.replaceChildren();
            const header = document.createElement("tr");
            const targetHeading = document.createElement("th");
            targetHeading.scope = "col";
            targetHeading.textContent = "Target week";
            header.append(targetHeading);
            data.issues.forEach(issue => {
                const th = document.createElement("th");
                th.scope = "col";
                th.textContent = issue.label;
                th.title = `Forecasts issued ${issue.title}`;
                header.append(th);
            });
            const actualHeading = document.createElement("th");
            actualHeading.scope = "col";
            actualHeading.textContent = "Actual";
            header.append(actualHeading);
            head.append(header);

            data.targets.forEach(target => {
                const row = document.createElement("tr");
                const targetCell = document.createElement("th");
                targetCell.scope = "row";
                targetCell.textContent = dateFormat.format(new Date(`${target.target}T00:00:00Z`));
                row.append(targetCell);
                data.issues.forEach(issue => {
                    const cell = document.createElement("td");
                    cell.className = "text-end";
                    const forecast = target.forecasts[issue.key]?.[vintageSelect.value];
                    if (forecast) {
                        const amount = Number(forecast.value);
                        cell.append(document.createTextNode(exact.format(amount)));
                        const detail = document.createElement("div");
                        detail.className = "small";
                        detail.textContent = `Lead ${forecast.lead}d`;
                        cell.append(detail);
                        if (target.actual !== null) {
                            const actual = Number(target.actual);
                            const error = amount - actual;
                            const band = Math.abs(actual) * 0.1;
                            let label;
                            if (actual === 0) {
                                label = "Zero actual; % n/a";
                                cell.classList.add("table-secondary");
                            } else if (Math.abs(error) <= band) {
                                label = "Within 10%";
                                cell.classList.add("table-success");
                            } else if (error > 0) {
                                label = "Over >10%";
                                cell.classList.add("table-danger");
                            } else {
                                label = "Under >10%";
                                cell.classList.add("table-warning");
                            }
                            detail.textContent += ` · ${label}`;
                            cell.title = `${label}; forecast error ${exact.format(error)}`;
                        } else {
                            const label = target.actual_state === "excluded" ? "Needs data review" : "Awaiting actual";
                            detail.textContent += ` · ${label}`;
                            cell.title = target.actual_status;
                        }
                    } else {
                        cell.textContent = "—";
                        cell.setAttribute("aria-label", "This issue did not forecast this target week");
                    }
                    row.append(cell);
                });
                const actualCell = document.createElement("td");
                actualCell.className = "text-end";
                if (target.actual !== null) {
                    actualCell.textContent = exact.format(Number(target.actual));
                } else {
                    actualCell.textContent = target.actual_state === "excluded" ? "Needs review" : "Awaiting";
                    actualCell.title = target.actual_status;
                }
                row.append(actualCell);
                body.append(row);
            });
        }
        vintageSelect.addEventListener("change", renderVintageTable);
        renderVintageTable();
    }
    renderLeadChart();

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
    new MutationObserver(() => {
        render();
        renderLeadChart();
    }).observe(document.documentElement, {
        attributes: true, attributeFilter: ["data-bs-theme", "data-theme"],
    });
});
