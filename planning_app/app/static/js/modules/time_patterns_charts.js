document.addEventListener("DOMContentLoaded", () => {
    const table = document.querySelector(".ai-seasonality-table");
    const cellStatus = document.getElementById("seasonality-cell-status");
    if (table && cellStatus) {
        function showCell(event) {
            const cell = event.target.closest("td[title]");
            if (!cell) return;
            const link = cell.querySelector("a");
            cellStatus.textContent = link ? link.getAttribute("aria-label") : cell.title;
        }
        table.addEventListener("mouseover", showCell);
        table.addEventListener("focusin", showCell);
    }

    const seasonalityCanvas = document.getElementById("seasonality-chart");
    const seasonalityStatus = document.getElementById("seasonality-chart-status");
    const lagCanvas = document.getElementById("lag-profile-chart");
    const lagStatus = document.getElementById("lag-profile-status");
    if (!seasonalityCanvas && !lagCanvas) return;

    if (typeof Chart === "undefined") {
        if (seasonalityStatus) seasonalityStatus.textContent = "The chart could not load. The heatmap and weekly records remain available below.";
        if (lagStatus) lagStatus.textContent = "The chart could not load. The selected lag results are available below.";
        return;
    }

    const seasonality = seasonalityCanvas
        ? JSON.parse(document.getElementById("seasonality-data").textContent) : [];
    const profileData = seasonalityCanvas
        ? JSON.parse(document.getElementById("seasonality-profile-data").textContent) : [];
    const lagData = lagCanvas
        ? JSON.parse(document.getElementById("lag-profile-data").textContent) : null;
    const exact = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 2});
    const compact = new Intl.NumberFormat("en-GB", {notation: "compact", maximumFractionDigits: 1});
    const yearInputs = [...document.querySelectorAll("input[name='seasonality-year']")];
    const measureInputs = [...document.querySelectorAll("input[name='seasonality-measure']")];
    const profileToggle = document.getElementById("seasonality-profile-toggle");
    const root = getComputedStyle(document.documentElement);
    const textColour = getComputedStyle(document.body).color;
    let seasonalityChart;
    let lagChart;

    function colour(index) {
        return root.getPropertyValue(`--ai-year-${index % 6 + 1}`).trim() || "#0d6efd";
    }

    function rgba(rgb, alpha) {
        return `rgba(${rgb}, ${alpha})`;
    }

    function quantile(sorted, probability) {
        if (sorted.length === 1) return sorted[0];
        const index = (sorted.length - 1) * probability;
        const lower = Math.floor(index);
        const fraction = index - lower;
        return sorted[lower] + (sorted[lower + 1] - sorted[lower]) * fraction;
    }

    function renderSeasonality() {
        if (!seasonalityCanvas) return;
        const measure = document.querySelector("input[name='seasonality-measure']:checked").value;
        const selectedYears = new Set(yearInputs.filter(input => input.checked).map(input => input.value));
        const showProfile = profileToggle.checked;
        const allYearsSelected = selectedYears.size === yearInputs.length;
        const annualDatasets = seasonality.map((series, index) => {
            const seriesColour = colour(index);
            return {
                label: `SOI ${series.year}`,
                year: series.year,
                data: series.weeks.map(week => week[measure]),
                hidden: !selectedYears.has(String(series.year)),
                borderColor: seriesColour,
                backgroundColor: seriesColour,
                borderWidth: 2,
                borderDash: index >= 6 ? [5, 3] : [],
                pointRadius: 2,
                pointHoverRadius: 5,
                pointHitRadius: 7,
                pointBackgroundColor: context => series.weeks[context.dataIndex]?.flagged
                    ? root.getPropertyValue("--bs-body-bg").trim() : seriesColour,
                pointBorderColor: seriesColour,
                spanGaps: false,
                tension: 0,
            };
        });
        const summaryPoints = profileData.map((_week, index) => {
            const overall = profileData[index][measure];
            if (allYearsSelected) {
                return {...overall, value: overall.median};
            }
            const values = seasonality
                .filter(series => selectedYears.has(String(series.year)))
                .map(series => {
                    const point = series.weeks[index];
                    return point && !point.flagged ? point[measure] : null;
                })
                .filter(value => value !== null);
            values.sort((a, b) => a - b);
            const median = values.length ? quantile(values, 0.5) : null;
            return {
                median,
                lower: values.length ? quantile(values, 0.25) : null,
                upper: values.length ? quantile(values, 0.75) : null,
                count: values.length,
                value: median,
            };
        });
        const profileIndex = annualDatasets.length;
        const profileVisible = showProfile && selectedYears.size > 0;
        const bandColour = rgba(root.getPropertyValue("--bs-primary-rgb").trim(), 0.14);
        const profileDatasets = [
            {
                label: "Typical range lower",
                data: summaryPoints.map(point => point.lower),
                borderColor: "transparent",
                pointRadius: 0,
                fill: false,
                hidden: !profileVisible,
            },
            {
                label: "Typical range upper",
                data: summaryPoints.map(point => point.upper),
                borderColor: "transparent",
                pointRadius: 0,
                fill: {target: profileIndex, above: bandColour, below: bandColour},
                hidden: !profileVisible,
            },
            {
                label: "Typical weekly value",
                data: summaryPoints.map(point => point.value),
                borderColor: root.getPropertyValue("--bs-primary").trim(),
                backgroundColor: root.getPropertyValue("--bs-primary").trim(),
                borderWidth: 3,
                borderDash: [6, 3],
                pointRadius: 0,
                pointHitRadius: 0,
                fill: false,
                hidden: !profileVisible,
            },
        ];
        if (seasonalityChart) seasonalityChart.destroy();
        seasonalityChart = new Chart(seasonalityCanvas, {
            type: "line",
            data: {
                labels: seasonality[0]?.weeks.map((_, index) => index + 1) ?? [],
                datasets: [...annualDatasets, ...profileDatasets],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                interaction: {mode: "nearest", intersect: true},
                onClick: (_event, elements) => {
                    if (!elements.length || elements[0].datasetIndex >= annualDatasets.length) return;
                    const element = elements[0];
                    const url = new URL(seasonalityCanvas.dataset.investigate, window.location.origin);
                    url.pathname = url.pathname.replace(/\/0$/, `/${element.index + 1}`);
                    url.searchParams.set("year", seasonality[element.datasetIndex].year);
                    window.location.assign(url.toString());
                },
                scales: {
                    x: {
                        title: {display: true, text: "Financial week", color: textColour},
                        ticks: {color: textColour, maxTicksLimit: 14},
                        grid: {display: false},
                    },
                    y: {
                        title: {
                            display: true,
                            text: measure === "ratio" ? "% of annual median" : "Net GBP",
                            color: textColour,
                        },
                        ticks: {
                            color: textColour,
                            callback: value => measure === "ratio" ? `${compact.format(value)}%` : compact.format(value),
                        },
                    },
                },
                plugins: {
                    legend: {display: false},
                    tooltip: {
                        filter: item => item.datasetIndex < annualDatasets.length
                            || item.datasetIndex === annualDatasets.length + 2,
                        callbacks: {
                            title: items => `Financial week ${items[0].label}`,
                            label: context => {
                                const summary = summaryPoints[context.dataIndex];
                                if (context.dataset.label === "Typical weekly value") {
                                    const unit = measure === "ratio" ? "%" : " GBP";
                                    const result = [`Typical (${summary.count} years): ${exact.format(summary.median)}${unit}`];
                                    if (summary.count > 1) {
                                        result.push(`Middle 50%: ${exact.format(summary.lower)} to ${exact.format(summary.upper)}${unit}`);
                                    }
                                    return result;
                                }
                                const week = seasonality[context.datasetIndex].weeks[context.dataIndex];
                                const date = week.start.split("-").reverse().join("/");
                                const value = measure === "ratio" ? `${exact.format(week.ratio)}%` : `${exact.format(week.gbp)} GBP`;
                                return `${context.dataset.label}: ${value} (${date})${week.flagged ? " - quality flagged" : ""}`;
                            },
                        },
                    },
                },
            },
        });
        const visibleCount = selectedYears.size;
        seasonalityStatus.textContent = visibleCount === 0
            ? "Select at least one year to display."
            : `${visibleCount} selected ${visibleCount === 1 ? "year" : "years"}. The profile line shows the median and the shaded band the middle 50% of selected years. Hover for values; select a yearly point to investigate.`;
    }

    function renderLags() {
        if (!lagCanvas || !lagData) return;
        const allColour = root.getPropertyValue("--ai-year-1").trim();
        const cleanColour = root.getPropertyValue("--ai-year-2").trim();
        if (lagChart) lagChart.destroy();
        lagChart = new Chart(lagCanvas, {
            type: "line",
            data: {
                labels: lagData.lags,
                datasets: [
                    {
                        label: "All eligible weeks",
                        data: lagData.all,
                        pairs: lagData.all_pairs,
                        borderColor: allColour,
                        pointBackgroundColor: allColour,
                        borderWidth: 2,
                        pointRadius: 2,
                        pointHoverRadius: 5,
                        spanGaps: false,
                    },
                    {
                        label: "Without unusual weeks",
                        data: lagData.without_outliers,
                        pairs: lagData.without_outliers_pairs,
                        borderColor: cleanColour,
                        pointBackgroundColor: cleanColour,
                        borderDash: [5, 3],
                        borderWidth: 2,
                        pointRadius: 2,
                        pointHoverRadius: 5,
                        spanGaps: false,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                interaction: {mode: "nearest", intersect: false},
                scales: {
                    x: {
                        title: {display: true, text: "Weeks back", color: textColour},
                        ticks: {color: textColour, maxTicksLimit: 14},
                        grid: {display: false},
                    },
                    y: {
                        min: -1,
                        max: 1,
                        title: {display: true, text: "Correlation", color: textColour},
                        ticks: {color: textColour, stepSize: 0.5},
                    },
                },
                plugins: {
                    legend: {
                        display: true,
                        labels: {color: textColour, usePointStyle: true, pointStyle: "line"},
                    },
                    tooltip: {
                        callbacks: {
                            title: items => `${items[0].label} weeks back`,
                            label: context => `${context.dataset.label}: ${
                                context.parsed.y === null ? "Unavailable" : context.parsed.y.toFixed(2)
                            } (${context.dataset.pairs[context.dataIndex]} pairs)`,
                        },
                    },
                },
            },
        });
        lagStatus.textContent = "Higher positive values mean the two weeks tend to move together. Hover over the chart for pair counts.";
    }

    [...yearInputs, ...measureInputs, profileToggle].filter(Boolean)
        .forEach(input => input.addEventListener("change", renderSeasonality));
    new MutationObserver(() => {
        renderSeasonality();
        renderLags();
    }).observe(document.documentElement, {
        attributes: true, attributeFilter: ["data-bs-theme"],
    });
    renderSeasonality();
    renderLags();
});
