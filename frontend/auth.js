// Saving and downloading need a session created on ../home/. Client-side only: a deterrent, not real security.
(function () {
  const signedIn = () => {
    try { return JSON.parse(localStorage.getItem("px_session")).exp > Date.now(); } catch { return false; }
  };
  const block = (e) => {
    if (signedIn()) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (confirm("Sign in to save or download your map. Go to the sign-in page?")) window.top.location.href = "../home/#signin";
  };
  document.addEventListener("click", (e) => {
    if (e.target.closest("#downloadPngBtn, #downloadJsonBtn, #copyJsonBtn")) block(e);
  }, true);
  document.addEventListener("contextmenu", (e) => { if (e.target.closest("canvas, svg")) block(e); }, true);
  document.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") block(e); }, true);
})();
