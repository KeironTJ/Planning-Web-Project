const businessEventScope = document.getElementById("scope");
const businessEventTargets = document.querySelectorAll("#event-form [data-event-scope]");

function updateBusinessEventScope() {
    for (const field of businessEventTargets) {
        const selected = field.dataset.eventScope === businessEventScope.value;
        const select = field.querySelector("select");
        field.hidden = !selected;
        select.disabled = !selected;
        select.required = selected;
    }
}

businessEventScope.addEventListener("change", updateBusinessEventScope);
updateBusinessEventScope();
