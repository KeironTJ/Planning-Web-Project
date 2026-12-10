(() => {
    const indicator = document.createElement("div");
    indicator.className = "ai-loading";
    indicator.setAttribute("role", "status");
    indicator.setAttribute("aria-live", "polite");
    indicator.innerHTML = '<span class="ai-loading-bar"></span><span class="ai-loading-text"></span>';
    document.body.append(indicator);
    let timer;

    const start = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
            indicator.classList.add("is-active");
            indicator.querySelector(".ai-loading-text").textContent = "Loading…";
        }, 400);
    };
    const stop = () => {
        clearTimeout(timer);
        indicator.classList.remove("is-active");
        indicator.querySelector(".ai-loading-text").textContent = "";
    };

    document.addEventListener("click", (event) => {
        const link = event.target.closest("a[href]");
        if (!link || event.defaultPrevented || event.button !== 0
            || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
            || link.target || link.hasAttribute("download")) return;
        const url = new URL(link.href, location.href);
        if (url.origin !== location.origin) return;
        if (url.pathname === location.pathname && url.search === location.search && url.hash) return;
        start();
    });
    document.addEventListener("submit", (event) => {
        if (!event.defaultPrevented) start();
    });
    window.addEventListener("pageshow", stop);
})();
