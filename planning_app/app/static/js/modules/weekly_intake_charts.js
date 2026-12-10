document.addEventListener("DOMContentLoaded", () => {
    const dataElement = document.getElementById("weekly-intake-data");
    if (!dataElement) return;
    const status = document.getElementById("intake-chart-status");
    if (typeof Chart === "undefined") {
        status.textContent = "Charts could not load. Open Weekly values below for every week.";
        return;
    }

    const data = JSON.parse(dataElement.textContent);
    const selected = String(data.selected);
    const yearKeys = [selected, ...Object.keys(data.years).filter(year => year !== selected).sort().reverse()];
    const weekCount = Math.max(...yearKeys.map(year => data.years[year].length));
    const labels = Array.from({length: weekCount}, (_, index) => index + 1);
    const measures = {
        gbp: {label: "Net GBP", money: true},
        ytd: {label: "Year to date net GBP", money: true},
        orders: {label: "Orders", money: false},
        average: {label: "GBP per order", money: true},
    };
    const money = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 0});
    const exact = new Intl.NumberFormat("en-GB", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    const ukDate = iso => iso.split("-").reverse().join("/");

    function colour(year) {
        const index = (data.styles[year] ?? 0) % 6 + 1;
        return getComputedStyle(document.documentElement).getPropertyValue(`--ai-year-${index}`).trim() || "#0d6efd";
    }
    function fade(value, alpha) {
        const probe = document.createElement("span");
        probe.style.color = value;
        document.body.appendChild(probe);
        const rgb = getComputedStyle(probe).color.match(/\d+(\.\d+)?/g) || [13, 110, 253];
        probe.remove();
        return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
    }

    function values(year, measure) {
        let total = 0;
        return data.years[year].map(week => {
            if (measure === "ytd") {
                total += week.gbp ?? 0;
                return total;
            }
            if (measure === "gbp") return week.gbp;
            if (measure === "orders") return week.gbp === null && !week.investigate ? null : week.orders;
            return week.gbp !== null && week.orders ? week.gbp / week.orders : null;
        });
    }
    function smooth(series) {
        return series.map((value, index) => {
            if (value === null) return null;
            const window = series.slice(Math.max(0, index - 3), index + 1).filter(item => item !== null);
            return window.reduce((sum, item) => sum + item, 0) / window.length;
        });
    }
    function investigate(year, index) {
        const week = data.years[year][index];
        if (!week || !week.investigate) return;
        const url = new URL(data.investigate, window.location.origin);
        url.pathname = url.pathname.replace(/\/0$/, `/${week.week}`);
        url.searchParams.set("year", year);
        window.location.href = url.toString();
    }
    function notes(week) {
        const items = [];
        if (week.shutdown) items.push(`Shutdown: ${week.shutdown}`);
        if (week.partial) items.push("Partial week");
        if (week.flagged) items.push("Flagged: exceptions excluded");
        if (week.gbp === null && !week.shutdown) items.push("No usable observations");
        return items;
    }

    const textColour = () => getComputedStyle(document.body).color;
    const gridColour = () => fade(textColour(), 0.12);
    let trend;
    let concentration;

    function renderTrend() {
        const measure = document.querySelector("input[name='intake-measure']:checked").value;
        const smoothed = document.getElementById("intake-smooth").checked;
        const asLines = measure === "ytd";
        const datasets = yearKeys.map(year => {
            const isSelected = year === selected;
            let series = values(year, measure);
            if (!isSelected || asLines) {
                series = series.map((value, index) => data.years[year][index].partial && measure !== "ytd" ? null : value);
            }
            if (smoothed && measure !== "ytd") series = smooth(series);
            const base = colour(year);
            if (isSelected && !asLines) {
                return {
                    type: "bar", label: `SOI ${year}`, data: series, year, order: 2,
                    backgroundColor: data.years[year].map(week => fade(base, week.partial || week.flagged ? 0.3 : 0.85)),
                    borderColor: base, borderWidth: data.years[year].map(week => week.partial || week.flagged ? 1 : 0),
                    borderRadius: 2,
                };
            }
            return {
                type: "line", label: `SOI ${year}`, data: series, year, order: 1,
                borderColor: base, backgroundColor: fade(base, 0.15),
                borderWidth: isSelected ? 3 : 2, pointRadius: isSelected ? 2 : 0, pointHoverRadius: 4,
                fill: isSelected && asLines, spanGaps: false, tension: 0.25,
            };
        });
        if (trend) trend.destroy();
        trend = new Chart(document.getElementById("intake-trend-chart"), {
            data: {labels, datasets},
            options: {
                maintainAspectRatio: false,
                interaction: {mode: "index", intersect: false},
                onClick: (event, elements, chart) => {
                    const hit = chart.getElementsAtEventForMode(event, "index", {intersect: false}, false)[0];
                    if (hit) investigate(selected, hit.index);
                },
                onHover: (event, elements, chart) => {
                    const hit = chart.getElementsAtEventForMode(event, "index", {intersect: false}, false)[0];
                    const week = hit && data.years[selected][hit.index];
                    event.native.target.style.cursor = week && week.investigate ? "pointer" : "default";
                },
                scales: {
                    x: {title: {display: true, text: "Financial week", color: textColour()}, ticks: {color: textColour()}, grid: {display: false}},
                    y: {
                        beginAtZero: true,
                        title: {display: true, text: measures[measure].label + (smoothed && measure !== "ytd" ? " (4-week average)" : ""), color: textColour()},
                        ticks: {color: textColour(), callback: value => money.format(value)},
                        grid: {color: gridColour()},
                    },
                },
                plugins: {
                    legend: {labels: {color: textColour(), usePointStyle: true}},
                    tooltip: {
                        callbacks: {
                            title: items => `Week ${labels[items[0].dataIndex]}`,
                            label: item => {
                                const week = data.years[item.dataset.year][item.dataIndex];
                                if (!week || item.raw === null) return null;
                                const value = measures[measure].money ? `${exact.format(item.raw)} GBP` : money.format(item.raw);
                                return `SOI ${item.dataset.year} (${ukDate(week.start)}): ${value}`;
                            },
                            afterLabel: item => {
                                const week = data.years[item.dataset.year][item.dataIndex];
                                return week ? notes(week).join("; ") : "";
                            },
                            footer: items => {
                                const week = data.years[selected][items[0].dataIndex];
                                return week && week.investigate ? "Click to investigate this week" : "";
                            },
                        },
                    },
                },
            },
        });
    }

    function renderConcentration() {
        const canvas = document.getElementById("intake-concentration-chart");
        if (!canvas || !data.concentration) return;
        const base = colour(selected);
        const points = data.concentration.filter(point => point.share !== null);
        if (concentration) concentration.destroy();
        concentration = new Chart(canvas, {
            type: "line",
            data: {
                datasets: [{
                    label: `Top five share, SOI ${selected}`,
                    data: points.map(point => ({x: point.week, y: point.share})),
                    borderColor: base, backgroundColor: base, showLine: true, tension: 0.25,
                    pointBackgroundColor: points.map(point => point.flagged ? fade(base, 0.25) : base),
                    pointRadius: 3,
                }],
            },
            options: {
                maintainAspectRatio: false,
                onClick: (event, elements) => {
                    if (elements.length) {
                        const week = points[elements[0].index].week;
                        investigate(selected, data.years[selected].findIndex(item => item.week === week));
                    }
                },
                scales: {
                    x: {type: "linear", min: 1, max: weekCount, title: {display: true, text: "Financial week", color: textColour()}, ticks: {color: textColour(), stepSize: 4}, grid: {display: false}},
                    y: {min: 0, max: 100, ticks: {color: textColour(), callback: value => `${value}%`}, grid: {color: gridColour()}},
                },
                plugins: {
                    legend: {display: false},
                    tooltip: {
                        callbacks: {
                            title: items => `Week ${items[0].raw.x}`,
                            label: item => `${item.raw.y.toFixed(1)}%${points[item.dataIndex].flagged ? " (flagged)" : ""}`,
                        },
                    },
                },
            },
        });
    }

    function renderAll() {
        renderTrend();
        renderConcentration();
    }
    document.querySelectorAll("input[name='intake-measure']").forEach(input => input.addEventListener("change", renderTrend));
    document.getElementById("intake-smooth").addEventListener("change", renderTrend);
    new MutationObserver(renderAll).observe(document.documentElement, {attributes: true, attributeFilter: ["data-bs-theme"]});
    renderAll();
});
