/* Count one anonymous page view on the published site. Offline copies do not include this file.
   Only the fields below are sent, never the address, because shared links hold a viewer's filters. */
(() => {
  if (location.hostname !== "adelanovic.github.io" || window !== window.top || navigator.webdriver) return;
  const count = () => {
    if (document.visibilityState !== "visible") return;
    document.removeEventListener("visibilitychange", count);
    let from = "";
    try { from = new URL(document.referrer).origin; } catch {}
    const image = new Image();
    image.referrerPolicy = "strict-origin";
    image.src = "https://oneida911.goatcounter.com/count?" + new URLSearchParams({
      p: "/oneida-county-911-data/", t: "Oneida County 911 Call Map",
      r: from === location.origin ? "" : from, s: screen.width, b: 0, rnd: Math.random().toString(36).slice(2, 9)
    });
  };
  document.addEventListener("visibilitychange", count);
  count();
})();
