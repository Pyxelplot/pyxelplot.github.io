// A looping pencil sketch shown while the server works on a plan.
(() => {
  const button = document.getElementById("generateBtn"), frame = document.getElementById("panelPlan");
  const stage = document.getElementById("stage");
  const box = document.createElement("div");
  box.className = "sketching hidden";
  box.setAttribute("role", "status");
  box.innerHTML = `<svg viewBox="0 0 200 160" aria-hidden="true">
    <path class="line" pathLength="1" d="M30 30H170V130H30V30M100 30V130M100 80H170M30 90H100"/>
    <g class="tip"><path d="M0 0L12-5V5Z" fill="#e8c39e"/><path d="M0 0L5-2V2Z" fill="#27272a"/><path d="M12-5H46V5H12Z" fill="#f5b301"/><path d="M46-5H54V5H46Z" fill="#f07c8c"/></g>
  </svg><p>Drawing your plan…</p>`;
  stage.append(box);
  let wait;
  new MutationObserver(() => {
    clearTimeout(wait);
    if (!button.disabled) return box.classList.add("hidden");
    wait = setTimeout(() => {
      document.getElementById("tabPlan").click();
      Object.assign(box.style, { left: `${frame.offsetLeft}px`, top: `${frame.offsetTop}px`, width: `${frame.offsetWidth}px`, height: `${frame.offsetHeight}px` });
      box.classList.remove("hidden");
      if (matchMedia("(max-width: 860px)").matches) stage.scrollIntoView({ behavior: "smooth" });
    }, 200);
  }).observe(button, { attributes: true, attributeFilter: ["disabled"] });
})();
