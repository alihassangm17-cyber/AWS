/* Scroll and motion effects. Progressive: without JS (or with reduced motion) everything is simply visible. */
(function () {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const bar = document.createElement("div"); bar.id = "scroll-progress"; document.body.appendChild(bar);
  let ticking = false;
  function onScroll() {
    if (ticking) return; ticking = true;
    requestAnimationFrame(() => {
      const h = document.documentElement, max = h.scrollHeight - h.clientHeight;
      bar.style.transform = `scaleX(${max > 0 ? Math.min(1, scrollY / max) : 0})`;
      document.querySelectorAll(".topbar").forEach(t => t.classList.toggle("scrolled", scrollY > 8));
      if (!reduce) document.documentElement.style.setProperty("--py", (scrollY * 0.12).toFixed(1) + "px");   // parallax for the sun
      ticking = false;
    });
  }
  addEventListener("scroll", onScroll, { passive: true }); onScroll();

  const io = "IntersectionObserver" in window && !reduce ? new IntersectionObserver(es => es.forEach(e => {
    if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); if (e.target.dataset.count) countUp(e.target); }
  }), { threshold: 0.12, rootMargin: "0px 0px -40px 0px" }) : null;

  function countUp(el) {
    const end = parseFloat(el.dataset.count); if (isNaN(end)) return;
    const t0 = performance.now(), dur = 900;
    (function step(t) { const p = Math.min(1, (t - t0) / dur), v = Math.round(end * (1 - Math.pow(1 - p, 3))); el.textContent = v; if (p < 1) requestAnimationFrame(step); })(t0);
  }
  function arm(scope) {
    // Cards and sections reveal on scroll with a stagger. The paper editor is excluded: it is re-rendered constantly by HTMX.
    const sel = ".card, .hero, .stat, [data-reveal]";
    scope.querySelectorAll(sel).forEach((el, i) => {
      if (el.closest("#editor") || el.closest(".modal") || el.dataset.armed) return;
      el.dataset.armed = "1";
      if (!io) { return; }
      el.classList.add("reveal"); el.style.setProperty("--d", Math.min(i % 6, 5) * 70 + "ms"); io.observe(el);
    });
    scope.querySelectorAll("[data-count]").forEach(el => { if (!io) return; el.dataset.final = el.textContent; io.observe(el); });
  }
  // Failsafe: anything already on screen (or above it) must never stay hidden, even if the observer is delayed.
  function failsafe() {
    document.querySelectorAll(".reveal:not(.in)").forEach(el => {
      if (el.getBoundingClientRect().top < innerHeight) { el.classList.add("in"); if (el.dataset.count && io) { io.unobserve(el); countUp(el); } }
    });
  }
  document.addEventListener("DOMContentLoaded", () => { arm(document); setTimeout(failsafe, 1200); });
  document.addEventListener("htmx:afterSwap", e => arm(e.target));
})();
