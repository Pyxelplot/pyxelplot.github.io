// Ask for sign-in only when someone downloads the PNG.
(() => {
  const API = ["localhost", "127.0.0.1"].includes(location.hostname) ? "http://127.0.0.1:8002" : "https://pyxelplot-backend.onrender.com";
  let allowed = false, frame = null;
  const close = () => { frame?.remove(); frame = null; };
  const download = () => { close(); allowed = true; document.getElementById("downloadPngBtn").click(); allowed = false; };
  const signedIn = () => fetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${localStorage.getItem("pp_token")}` } })
    .then((r) => r.ok).catch(() => false);
  document.addEventListener("click", async (e) => {
    if (allowed || !e.target.closest("#downloadPngBtn")) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (await signedIn()) return download();
    if (frame) return;
    frame = document.createElement("iframe");
    frame.src = "/home/?embed=1";
    frame.style.cssText = "position:fixed;inset:0;width:100%;height:100%;border:0;z-index:999";
    document.body.append(frame);
  }, true);
  addEventListener("storage", (e) => { if (frame && e.key === "pp_token" && e.newValue) download(); });
  addEventListener("message", (e) => { if (e.origin === location.origin && e.data === "pp-close") close(); });
})();
