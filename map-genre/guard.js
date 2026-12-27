// Only signed-in users may use the planner; the server also checks every request.
(() => {
  const API = ["localhost", "127.0.0.1"].includes(location.hostname) ? "http://127.0.0.1:8002" : "https://pyxelplot-backend.onrender.com";
  const token = localStorage.getItem("pp_token");
  const leave = () => { localStorage.removeItem("pp_token"); location.replace("/home/?signin=1"); };
  if (!token) return leave();
  const real = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    if (!String(url).startsWith(API)) return real(url, opts);
    const res = await real(url, { ...opts, headers: { ...opts.headers, Authorization: `Bearer ${token}` } });
    if (res.status === 401) leave();
    return res;
  };
  window.fetch(`${API}/auth/me`).catch(() => {});
})();
