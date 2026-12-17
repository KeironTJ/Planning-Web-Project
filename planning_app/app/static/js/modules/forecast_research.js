// Model research views: refresh run status, draw evaluation timelines and check experiment settings.
document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-experiment-row-link]").forEach(link => {
        link.closest("tr").addEventListener("click", event => {
            if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey
                || event.shiftKey || event.target.closest("a, button") || window.getSelection()?.type === "Range") return;
            window.location.assign(link.href);
        });
    });

    const progress = document.getElementById("research-progress");
    if (progress) {
        const state = progress.querySelector("[data-run-state]");
        const step = progress.querySelector("[data-run-step]");
        const blocks = progress.querySelector("[data-run-blocks]");
        const count = progress.querySelector("[data-run-count]");
        const bar = progress.querySelector("progress");
        const milestone = progress.querySelector("[data-run-milestone]");
        const time = milestone.querySelector("time");
        const quiet = progress.querySelector("[data-run-quiet]");
        const unavailable = progress.querySelector("[data-run-unavailable]");
        const stopping = progress.querySelector("[data-run-stopping]");
        const cancel = progress.querySelector("[data-cancel-run]");
        const release = progress.querySelector("[data-release-run]");
        const setText = (node, text) => {
            if (node.textContent !== text) node.textContent = text;
        };
        async function refreshStatus() {
            try {
                if (!document.hidden) {
                    const response = await fetch(progress.dataset.statusUrl, {
                        headers: {Accept: "application/json"},
                        signal: AbortSignal.timeout(10000),
                    });
                    if (!response.ok) throw new Error(`Status request failed: ${response.status}`);
                    const run = await response.json();
                    if (["completed", "failed", "cancelled"].includes(run.status)) {
                        window.location.reload();
                        return;
                    }
                    const position = run.position === null ? "" : ` (position ${run.position})`;
                    setText(state, `Run ${progress.dataset.runId} is ${run.status}${position}.`);
                    setText(step, run.message);
                    blocks.hidden = !run.total;
                    if (run.total) {
                        setText(count, `${run.completed} of ${run.total}`);
                        if (bar.max !== run.total) bar.max = run.total;
                        if (bar.value !== run.completed) bar.value = run.completed;
                    }
                    milestone.hidden = !run.updated_at;
                    if (run.updated_at && time.dateTime !== run.updated_at) {
                        time.dateTime = run.updated_at;
                        setText(time, `${run.updated_at.slice(0, 19).replace("T", " ")} UTC`);
                    }
                    quiet.hidden = !run.quiet;
                    stopping.hidden = run.status !== "cancelling";
                    if (cancel) cancel.hidden = run.status === "cancelling";
                    if (release) release.hidden = !run.quiet;
                    unavailable.hidden = true;
                }
            } catch {
                unavailable.hidden = false;
            }
            window.setTimeout(refreshStatus, 5000);
        }
        window.setTimeout(refreshStatus, 5000);
    }

    const DAY = 86400000;
    const parse = value => (value ? new Date(`${value}T00:00:00Z`) : null);
    const ukDate = date => date.toISOString().slice(0, 10).split("-").reverse().join("/");
    const after = value => (value ? new Date(value.getTime() + DAY) : null);
    function segmentsFor(d) {
        const confirm = d.sealedStart && d.evaluationStart >= d.sealedStart;
        return [
            ["Training only", d.trainingStart, d.tuningStart, "bg-secondary", "text-bg-secondary"],
            [confirm ? "Parameter selection" : "First tuning block", d.tuningStart, d.evaluationStart, "bg-info", "text-bg-info"],
            [confirm ? "Evaluation on the sealed final test" : "Evaluation", d.evaluationStart, after(d.evaluationEnd),
                confirm ? "bg-warning" : "bg-primary", confirm ? "text-bg-warning" : "text-bg-primary"],
            ...(confirm ? [] : [
                ["Not used", after(d.evaluationEnd), d.sealedStart, "bg-body-secondary", "text-bg-light"],
                ["Sealed final test", d.sealedStart, after(d.sealedEnd), "bg-warning", "text-bg-warning"],
            ]),
        ];
    }

    function draw(timeline, dates) {
        const bar = timeline.querySelector(".research-timeline-bar");
        const values = Object.values(dates).filter(Boolean);
        if (!bar || values.some(value => Number.isNaN(value.getTime())) || !dates.trainingStart || !dates.evaluationEnd) return;
        const start = dates.trainingStart.getTime();
        const end = (dates.sealedEnd || dates.evaluationEnd).getTime() + DAY;
        if (end <= start) return;
        bar.replaceChildren();
        const legend = [];
        for (const [label, from, to, colour, badge] of segmentsFor(dates)) {
            if (!from || !to || Number.isNaN(to.getTime()) || to <= from) continue;
            const left = Math.max(from.getTime(), start);
            const right = Math.min(to.getTime(), end);
            if (right <= left) continue;
            const part = document.createElement("div");
            part.className = `${colour} h-100`;
            part.style.width = `${(100 * (right - left)) / (end - start)}%`;
            part.title = `${label}: ${ukDate(new Date(left))} to ${ukDate(new Date(right - DAY))}`;
            bar.append(part);
            legend.push([label, badge, new Date(left), new Date(right - DAY)]);
        }
        const text = timeline.querySelector(".research-timeline-text");
        if (timeline.dataset.live !== undefined && text) {
            text.replaceChildren();
            legend.forEach(([label, badge, from, to], index) => {
                const tag = document.createElement("span");
                tag.className = `badge ${badge}`;
                tag.textContent = label;
                text.append(...(index ? [" \u00b7 "] : []), tag, ` ${ukDate(from)}\u2013${ukDate(to)}`);
            });
        }
        if (dates.sealedStart && dates.evaluationEnd >= dates.sealedStart && timeline.dataset.purpose !== "confirm") {
            bar.classList.add("border-danger");
        } else {
            bar.classList.remove("border-danger");
        }
    }

    function datesFrom(source) {
        return {
            trainingStart: parse(source.trainingStart), tuningStart: parse(source.tuningStart),
            evaluationStart: parse(source.evaluationStart), evaluationEnd: parse(source.evaluationEnd),
            sealedStart: parse(source.sealedStart), sealedEnd: parse(source.sealedEnd),
        };
    }

    document.querySelectorAll(".research-timeline").forEach(timeline => draw(timeline, datesFrom(timeline.dataset)));

    const form = document.getElementById("research-form");
    if (!form) return;
    const advanced = form.querySelector("[data-targets-url]");
    if (advanced) {
        const panels = [...advanced.querySelectorAll("[data-needs-targets]")];
        const feedback = advanced.querySelector("[data-targets-feedback]");
        const status = feedback.querySelector('[role="status"]');
        const retry = feedback.querySelector("button");
        let requested = false;
        async function loadTargets() {
            if (requested) return;
            requested = true;
            feedback.hidden = false;
            retry.hidden = true;
            status.textContent = "Loading customers and groups…";
            try {
                const response = await fetch(advanced.dataset.targetsUrl, {
                    headers: {Accept: "application/json"},
                    signal: AbortSignal.timeout(15000),
                });
                if (!response.ok) throw new Error(`Target request failed: ${response.status}`);
                const choices = await response.json();
                const lists = [...advanced.querySelectorAll("[data-target-choices]")].map(select => [
                    select,
                    choices[select.dataset.targetChoices].map(([key, label]) => new Option(label, key)),
                ]);
                for (const [select, options] of lists) {
                    select.replaceChildren(...options);
                    select.disabled = false;
                }
                advanced.querySelectorAll("[data-target-option]").forEach(option => { option.disabled = false; });
                feedback.hidden = true;
            } catch {
                status.textContent = "Could not load customers and groups.";
                retry.hidden = false;
                requested = false;
            }
        }
        function loadForOpenPanel() {
            if (advanced.open && panels.some(panel => panel.open)) loadTargets();
        }
        [advanced, ...panels].forEach(panel => panel.addEventListener("toggle", loadForOpenPanel));
        retry.addEventListener("click", loadTargets);
        loadForOpenPanel();
    }

    form.addEventListener("invalid", event => {
        let panel = event.target.closest("details");
        while (panel) {
            panel.open = true;
            panel = panel.parentElement.closest("details");
        }
    }, true);
    const field = name => form.elements.namedItem(name);
    const live = form.querySelector(".research-timeline[data-live]");
    const purpose = () => form.querySelector('input[name="purpose"]:checked')?.value || "explore";

    function redraw() {
        if (!live) return;
        live.dataset.purpose = purpose();
        draw(live, datesFrom({
            ...live.dataset,
            trainingStart: field("training_start").value, tuningStart: field("tuning_start").value,
            evaluationStart: field("evaluation_start").value, evaluationEnd: field("evaluation_end").value,
        }));
    }

    const saved = {start: field("evaluation_start").value, end: field("evaluation_end").value};
    function applyPurpose(initial) {
        const confirm = purpose() === "confirm";
        const start = field("evaluation_start");
        const end = field("evaluation_end");
        if (confirm) {
            if (!initial) Object.assign(saved, {start: start.value, end: end.value});
            start.value = form.dataset.sealedStart;
            end.value = form.dataset.sealedEnd;
        } else if (!initial) {
            start.value = saved.start;
            end.value = saved.end >= form.dataset.sealedStart ? form.dataset.exploreEnd : saved.end;
        }
        start.readOnly = end.readOnly = confirm;
        form.querySelectorAll("[data-purpose-note]").forEach(note => {
            note.hidden = note.dataset.purposeNote !== purpose();
        });
        redraw();
    }
    form.querySelectorAll('input[name="purpose"]').forEach(input => input.addEventListener("change", () => applyPurpose(false)));
    ["training_start", "tuning_start", "evaluation_start", "evaluation_end"].forEach(name => field(name).addEventListener("change", redraw));
    applyPurpose(true);

    const button = document.getElementById("estimate-run");
    const output = document.getElementById("estimate-result");
    button?.addEventListener("click", async () => {
        button.disabled = true;
        output.className = "small mt-2 text-muted";
        output.textContent = "Checking dates, data and grid…";
        try {
            const response = await fetch(button.dataset.url, {method: "POST", body: new FormData(form), credentials: "same-origin"});
            const data = await response.json();
            output.replaceChildren();
            if (!response.ok) {
                output.className = "small mt-2 text-danger";
                output.textContent = data.error || "The settings could not be checked.";
                return;
            }
            output.className = `small mt-2 ${data.within_budget ? "text-success" : "text-danger"}`;
            const headline = document.createElement("p");
            headline.className = "mb-1 fw-semibold";
            headline.textContent = `${data.fits.toLocaleString()} fits at most (budget ${data.budget.toLocaleString()})${data.within_budget ? "." : ": raise the budget or shrink the grid."}`;
            const detail = document.createElement("ul");
            detail.className = "mb-1 text-body";
            for (const [model, fits] of Object.entries(data.by_model)) {
                const item = document.createElement("li");
                item.textContent = `${model}: ${fits.toLocaleString()}`;
                detail.append(item);
            }
            const folds = document.createElement("p");
            folds.className = "mb-0 text-muted";
            const foldText = data.folds.map(fold => `${fold.year}: ${fold.tuning_origins} tuning / ${fold.evaluation_origins} evaluation origins`).join("; ");
            const previous = data.previous
                ? ` Last completed run (${data.previous.id}) had ${data.previous.fits.toLocaleString()} fits and took about ${data.previous.minutes} minutes; time scales roughly with fits, and SARIMAX and Auto ARIMA fits are the slowest.`
                : "";
            folds.textContent = `${foldText}.${previous}`;
            output.append(headline, detail, folds);
        } catch (error) {
            output.className = "small mt-2 text-danger";
            output.textContent = "The size check could not reach the server.";
        } finally {
            button.disabled = false;
        }
    });

    if (form.dataset.focus && !window.location.hash) {
        document.getElementById("new-experiment")?.scrollIntoView();
    }
});
