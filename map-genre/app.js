const API_BASE = ((window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") ? "http://127.0.0.1:8002" : "https://pyxelplot-backend.onrender.com");
let currentData = null;
const MAX_OPTIONS = 5;

const FLOOR_FIELDS = [
  "bedrooms", "bathrooms", "living_rooms",
  "kitchens", "dining_rooms", "balconies",
  "study_rooms", "store_rooms", "cars_to_park",
  "corridors",
];

function defaultFloorConfig(floorNum) {
  if (floorNum === 1) {
    return {
      floor: 1, bedrooms: 3, bathrooms: 2, living_rooms: 1,
      kitchens: 1, dining_rooms: 1, balconies: 1,
      study_rooms: 0, store_rooms: 0, cars_to_park: 1,
      corridors: 1,
    };
  }
  return {
    floor: floorNum, bedrooms: 2, bathrooms: 1, living_rooms: 0,
    kitchens: 0, dining_rooms: 0, balconies: 1,
    study_rooms: 0, store_rooms: 0, cars_to_park: 0,
    corridors: 1,
  };
}

const floorCache = { 1: defaultFloorConfig(1) };
let activeFloor = 1;

function getFloorCount() {
  const n = parseInt(el("floors")?.value, 10);
  return Number.isFinite(n) ? Math.min(5, Math.max(1, n)) : 1;
}

function getFloorConfig(floorNum) {
  if (!floorCache[floorNum]) floorCache[floorNum] = defaultFloorConfig(floorNum);
  floorCache[floorNum].floor = floorNum;
  if (floorNum > 1) floorCache[floorNum].cars_to_park = 0;
  return floorCache[floorNum];
}

function getActiveFloorConfigs() {
  const n = getFloorCount();
  const list = [];
  for (let f = 1; f <= n; f++) {
    const c = getFloorConfig(f);
    list.push({ ...c, floor: f, parking_spaces: f === 1 ? (c.cars_to_park || 0) : 0 });
  }
  return list;
}

function saveActiveFloorFromInputs() {
  const cfg = getFloorConfig(activeFloor);
  FLOOR_FIELDS.forEach((field) => {
    const input = el(field);
    if (!input) return;
    if (field === "cars_to_park" && activeFloor > 1) {
      cfg[field] = 0;
      return;
    }
    const min = Number(input.min || 0);
    const max = Number(input.max || 99);
    const v = parseInt(input.value, 10);
    cfg[field] = Number.isFinite(v) ? Math.min(max, Math.max(min, v)) : 0;
  });
  renderFloorTotals();
}

function loadActiveFloorToInputs() {
  const cfg = getFloorConfig(activeFloor);
  const title = el("activeFloorTitle");
  if (title) {
    title.textContent = activeFloor === 1 ? "Ground floor" : `Floor ${activeFloor}`;
  }
  FLOOR_FIELDS.forEach((field) => {
    const input = el(field);
    if (!input) return;
    const isUpperPark = field === "cars_to_park" && activeFloor > 1;
    input.value = String(isUpperPark ? 0 : (cfg[field] ?? 0));
    input.disabled = isUpperPark;
    const stepper = input.closest(".stepper");
    if (stepper) {
      stepper.querySelectorAll("button").forEach((b) => { b.disabled = isUpperPark; });
    }
  });
  const pLabel = el("parkingLabel");
  if (pLabel) pLabel.style.opacity = activeFloor > 1 ? "0.55" : "1";
}

function renderFloorTotals() {
  const box = el("floorTotals");
  if (!box) return;
  const cfgs = getActiveFloorConfigs();
  const sum = (k) => cfgs.reduce((acc, c) => acc + (c[k] || 0), 0);
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  box.textContent = `${cfgs.length === 1 ? "In total" : `Across ${cfgs.length} floors`}: ${plural(sum("bedrooms"), "bedroom")}, ${plural(sum("bathrooms"), "bathroom")} · ${plural(sum("corridors"), "corridor")}.`;
}

function renderFloorTabs() {
  const bar = el("floorTabs");
  if (!bar) return;
  const n = getFloorCount();
  if (activeFloor > n) activeFloor = n;
  let html = "";
  for (let f = 1; f <= n; f++) {
    getFloorConfig(f);
    const label = f === 1 ? "Ground" : `Floor ${f}`;
    html += `<button type="button" role="tab" aria-selected="${f === activeFloor}" class="floor-tab${f === activeFloor ? " active" : ""}" data-floor="${f}">${label}</button>`;
  }
  bar.innerHTML = html;
  loadActiveFloorToInputs();
  renderFloorTotals();
}

function selectConfigFloor(floorNum) {
  saveActiveFloorFromInputs();
  activeFloor = Math.min(getFloorCount(), Math.max(1, floorNum));
  renderFloorTabs();
}

const el = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function setStatus(msg, kind = "") {
  const node = el("statusMessage");
  node.textContent = msg;
  node.className = `status-msg ${kind}`.trim();
}

function syncUnitLabels() {
  const unit = el("unit").value;
  document.querySelectorAll(".unit-label").forEach((span) => {
    span.textContent = unit;
  });
}

const LENGTH_FIELDS = [
  "plot_width", "plot_length",
  "setback_front", "setback_rear", "setback_left", "setback_right",
  "wall_height", "stair_width",
];

function convertLengths() {
  const isFt = el("unit").value === "ft";
  const factor = isFt ? 1 / 0.3048 : 0.3048;
  LENGTH_FIELDS.forEach((id) => {
    const input = el(id);
    if (!input) return;
    input.step = "any";
    if (id.startsWith("plot_")) input.min = isFt ? "9.84" : "3";
    if (id === "wall_height") input.min = isFt ? "7.87" : "2.4";
    if (id === "stair_width") input.min = isFt ? "2.95" : "0.9";
    if (input.value !== "") input.value = String(Math.round(Number(input.value) * factor * 100) / 100);
  });
}

function syncStairControls() {
  const mainSel = el("stair_main_location");
  const terraceSel = el("stair_terrace_location");
  const widthInput = el("stair_width");
  const shapeSel = el("stair_shape");
  const hint = el("stairHint");
  if (!mainSel || !terraceSel) return;

  const floors = parseInt(el("floors").value, 10) || 1;
  const needsMain = floors > 1;
  const needsAny = needsMain || terraceSel.value !== "none";

  mainSel.disabled = !needsMain;
  if (widthInput) widthInput.disabled = !needsAny;
  if (shapeSel) shapeSel.disabled = !needsAny;

  if (hint) {
    hint.textContent = !needsAny ? "A one-floor home with no terrace stairs has no staircase."
      : !needsMain ? "With one floor, only the terrace stairs apply." : "Bends and landings are added when needed.";
  }
}

async function checkBackend() {
  const pill = el("backendStatus");
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (!res.ok) throw new Error("Unhealthy");
    pill.textContent = "Server ready";
    pill.className = "status-pill online";
  } catch {
    pill.textContent = "Server not reachable";
    pill.className = "status-pill offline";
    pill.title = "The server may be waking up. Try again in a minute.";
  }
}

function collectInputPayload() {
  saveActiveFloorFromInputs();
  const unit = el("unit").value;
  const floor_configs = getActiveFloorConfigs();
  const total = (k) => floor_configs.reduce((acc, c) => acc + (c[k] || 0), 0);
  const dining_rooms = total("dining_rooms");
  const balconies = total("balconies");
  const study_rooms = total("study_rooms");
  const store_rooms = total("store_rooms");
  return {
    plot_width: Number(el("plot_width").value),
    plot_length: Number(el("plot_length").value),
    unit,
    weather: el("weather").value,
    facing: el("facing").value,
    floors: floor_configs.length,
    floor_configs,
    bedrooms: total("bedrooms"),
    bathrooms: total("bathrooms"),
    living_rooms: total("living_rooms"),
    kitchens: total("kitchens"),
    dining_rooms,
    balconies,
    study_rooms,
    store_rooms,
    cars_to_park: total("cars_to_park"),
    parking_spaces: total("cars_to_park"),
    corridors: total("corridors"),
    corridor_preference: total("corridors") === 0 ? "no" : "yes",
    dining_room: dining_rooms > 0,
    has_balcony: balconies > 0,
    study_room: study_rooms > 0,
    has_garden: Boolean(el("has_garden")?.checked),
    vastu_preference: el("vastu_preference").checked,
    stair_main_location: el("stair_main_location")?.value || "inside",
    stair_terrace_location: el("stair_terrace_location")?.value || "outside",
    stair_width: Number(el("stair_width")?.value || (unit === "ft" ? 4.0 : 1.22)),
    stair_shape: el("stair_shape")?.value || "auto",
    setback_front: Number(el("setback_front").value || 0),
    setback_rear: Number(el("setback_rear").value || 0),
    setback_left: Number(el("setback_left").value || 0),
    setback_right: Number(el("setback_right").value || 0),
    wall_height: Number(el("wall_height").value || 3),
  };
}

function populateFloorFilter(rooms) {
  const select = el("floorFilter");
  const prev = select.value;
  const floors = [...new Set(rooms.map((r) => r.floor))].sort((a, b) => a - b);
  select.innerHTML = `<option value="all">All floors</option>` +
    floors.map((f) => {
      return `<option value="${esc(f)}">${f === 1 ? "Ground" : `Floor ${esc(f)}`}</option>`;
    }).join("");
  if (prev !== "all" && floors.includes(Number(prev))) {
    select.value = prev;
  }
}

function renderRoomsTable(rooms, unit) {
  const tbody = el("roomsTbody");
  const filterVal = el("floorFilter").value;
  const filtered = filterVal === "all" ? rooms : rooms.filter((r) => String(r.floor) === filterVal);
  const nonCorr = filtered.filter((r) => r.type !== "corridor").length;
  const corrCnt = filtered.filter((r) => r.type === "corridor" && !r.lobby).length;
  el("roomCountBadge").textContent = `${nonCorr} room${nonCorr === 1 ? "" : "s"}${corrCnt ? ` + ${corrCnt} corridor${corrCnt === 1 ? "" : "s"}` : ""}`;

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">No rooms on this floor.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((r) => {
      const area = r.clear_area ?? r.area ?? Math.round(r.width * r.height * 100) / 100;
      const label = r.label || r.type.replace(/_/g, " ");
      return `<tr>
        <td><strong>${esc(label)}</strong></td>
        <td>${r.floor === 1 ? "Ground" : esc(r.floor)}</td>
        <td>${esc(r.clear_width ?? r.width)} × ${esc(r.clear_height ?? r.height)} ${esc(unit)}</td>
        <td>${esc(area)} ${esc(unit)}²</td>
        <td>${(r.doors || []).length}</td>
        <td>${(r.windows || []).length}</td>
      </tr>`;
    })
    .join("");
}

const PLAN_FILL = { bathroom: "#eef5f8", balcony: "#eef6ee", garden: "#e4f1dc", garage: "#ececea", staircase: "#f4f4f2", corridor: "#fafaf9" };

// One small drawing per floor, so a card shows the whole house.
function thumbnail(option) {
  const floors = [...new Set(option.rooms.map((r) => r.floor))].sort((a, b) => a - b);
  return `<span class="thumb-floors">${floors.map((f) =>
    `<span>${floorSketch(option, f)}${floors.length > 1 ? `<small>${f === 1 ? "Ground" : `Floor ${Number(f)}`}</small>` : ""}</span>`).join("")}</span>`;
}

function floorSketch(option, floor) {
  const { plot_width: w, plot_length: h } = option.summary;
  const sw = w / 150;
  const rects = option.rooms.filter((r) => r.floor === floor).map((r) => {
    const isExtStair = r.type === "staircase" && r.is_exterior;
    const fill = isExtStair ? "#e0f2fe" : (PLAN_FILL[r.type] || "#ffffff");
    const dash = (isExtStair || r.type === "garden") ? ` stroke-dasharray="${sw * 4},${sw * 2}"` : "";
    if (Array.isArray(r.polygon) && r.polygon.length >= 3) {
      const pts = r.polygon.map(([px, py]) => `${Number(px)},${h - Number(py)}`).join(" ");
      return `<polygon points="${pts}" fill="${fill}" stroke="#a1a1aa" stroke-width="${sw / 2}"${dash}/>`;
    }
    return `<rect x="${Number(r.x)}" y="${h - r.y - r.height}" width="${Number(r.width)}" height="${Number(r.height)}" fill="${fill}" stroke="#a1a1aa" stroke-width="${sw / 2}"${dash}/>`;
  }).join("");
  const f1Corrs = option.rooms.filter((r) => r.floor === floor && r.type === "corridor");
  const corrJoins = [];
  for (let i = 0; i < f1Corrs.length; i++) {
    for (let j = i + 1; j < f1Corrs.length; j++) {
      const a = f1Corrs[i], b = f1Corrs[j];
      const ox0 = Math.max(a.x, b.x), ox1 = Math.min(a.x + a.width, b.x + b.width);
      const oy0 = Math.max(a.y, b.y), oy1 = Math.min(a.y + a.height, b.y + b.height);
      if (Math.abs(ox0 - ox1) < 0.03 && oy1 - oy0 > 0.2) {
        corrJoins.push(`<line x1="${ox0}" y1="${h - oy0}" x2="${ox0}" y2="${h - oy1}" stroke="${PLAN_FILL.corridor}" stroke-width="${sw * 2.5}"/>`);
      } else if (Math.abs(oy0 - oy1) < 0.03 && ox1 - ox0 > 0.2) {
        corrJoins.push(`<line x1="${ox0}" y1="${h - oy0}" x2="${ox1}" y2="${h - oy0}" stroke="${PLAN_FILL.corridor}" stroke-width="${sw * 2.5}"/>`);
      }
    }
  }
  const walls = (option.walls || []).filter((wl) => wl.floor === floor).map((wl) =>
    `<line x1="${Number(wl.x1)}" y1="${h - wl.y1}" x2="${Number(wl.x2)}" y2="${h - wl.y2}" stroke="#27272a" stroke-width="${Number(wl.thickness)}" stroke-linecap="square"/>`).join("");
  const ps = Math.max(w, h) / 60;
  const dots = (option.pillars || []).filter((p) => (p.floors || [1]).includes(floor)).map((p) =>
    `<rect x="${Number(p.x) - ps / 2}" y="${h - Number(p.y) - ps / 2}" width="${ps}" height="${ps}" fill="${p.kind === "transfer" ? "#dc2626" : "#0f172a"}"/>`).join("");
  return `<svg viewBox="0 0 ${Number(w)} ${Number(h)}" aria-hidden="true">${rects}${corrJoins.join("")}${walls}${dots}</svg>`;
}

function renderOptions(data) {
  const options = data.options || [];
  el("optionBar").innerHTML = options.map((o, i) => {
    const tight = (o.summary.warnings || []).some((w) => /shrunk|minimum/.test(w));
    return `<button type="button" class="option-card${i === (data.selected || 0) ? " active" : ""}" aria-pressed="${i === (data.selected || 0)}" data-i="${i}">
      ${thumbnail(o)}<strong>${esc(o.name)}</strong>
      <span>Score ${esc(o.score)} of 100</span>${tight ? "<span>Some rooms are tight</span>" : ""}</button>`;
  }).join("");
  el("moreBtn").classList.toggle("hidden", !data.has_more || options.length >= MAX_OPTIONS);
}

function selectOption(index) {
  const { summary, rooms, pillars, walls } = currentData.options[index];
  const data = { ...currentData, summary, rooms, pillars: pillars || [], walls: walls || [], selected: index };
  renderDesign(data);
  saveDesign(data);
}

async function showMore() {
  const btn = el("moreBtn");
  const start = currentData.options.length;
  if (start >= MAX_OPTIONS) {
    currentData.has_more = false;
    renderOptions(currentData);
    return;
  }
  const need = Math.min(2, MAX_OPTIONS - start);
  const input = currentData.input;
  btn.disabled = true;
  setStatus(`Drawing ${need} more design${need === 1 ? "" : "s"}…`);
  try {
    const res = await fetch(`${API_BASE}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...input, option_offset: start, option_count: need }),
    });
    const extra = await res.json();
    if (!res.ok) throw new Error(extra.error || `HTTP ${res.status}`);
    if (currentData.input !== input) return;
    const added = (extra.options || []).slice(0, need);
    currentData.options.push(...added);
    currentData.has_more = Boolean(extra.has_more) && currentData.options.length < MAX_OPTIONS;
    if (added.length) selectOption(start);
    else renderOptions(currentData);
    setStatus(added.length ? `Added ${added.length} more (${currentData.options.length} of ${MAX_OPTIONS} total).` : "No more distinct designs for these inputs.", "ok");
  } catch (err) {
    setStatus(err instanceof TypeError ? "Cannot reach the server. Wait a minute and try again." : err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

function renderDesign(data) {
  if (!data || !Array.isArray(data.rooms)) {
    throw new Error("JSON must contain a 'rooms' array.");
  }
  currentData = data;
  const s = data.summary || {};
  const unit = s.unit || data.input?.unit || "m";

  // Footing notes and the engineering disclaimer are advice, so they sit under "Good to know".
  const all = Array.isArray(s.warnings) ? s.warnings : [];
  const warnings = all.filter((w) => !/^Boundary footings/.test(w));
  const warningBox = el("warningBox");
  warningBox.innerHTML = warnings.map((w) => `<p>${esc(w)}</p>`).join("");
  warningBox.classList.toggle("hidden", warnings.length === 0);

  const WALLS = { hot: [30, 11.5], humid: [23, 11.5], rainy: [30, 11.5], cold: [35, 15] };
  const [outer, inner] = WALLS[s.weather] || WALLS.hot;
  const rows = [
    ["Plot area", s.plot_area != null && `${s.plot_area} ${unit}²`],
    ["Built-up area", s.total_built_area != null && `${s.total_built_area} ${unit}²`],
    ["Footprint", s.buildable_width != null && `${s.buildable_width} × ${s.buildable_length} ${unit}`],
    ["Floors", s.floors],
    ["Outer walls", `${outer} cm`],
    ["Inner walls", `${inner} cm`],
    ["Pillars", Array.isArray(data.pillars) && data.pillars.length],
  ];
  el("summaryGrid").innerHTML = rows
    .map(([label, val]) => `<div><dt>${label}</dt><dd>${esc(val === false ? "—" : val ?? "—")}</dd></div>`)
    .join("");

  const notes = [...(Array.isArray(s.climate_recommendations) ? s.climate_recommendations : []), ...all.filter((w) => /^Boundary footings/.test(w))];
  el("climateList").innerHTML = notes.map((n) => `<li>${esc(n)}</li>`).join("");

  renderOptions(data);
  populateFloorFilter(data.rooms);
  renderRoomsTable(data.rooms, unit);
}

// Fetch the 3D viewer in the background once the 2D plan is on screen, so "3D view" opens quickly.
let viewerRequested = false;
function preload3D() {
  if (viewerRequested) return;
  viewerRequested = true;
  setTimeout(async () => { // leave time for the 2D drawing animation to finish
    try {
      const page = new DOMParser().parseFromString(await (await fetch("/3D/")).text(), "text/html");
      const map = JSON.parse(page.querySelector('script[type="importmap"]').textContent).imports;
      const add = (rel, href) => document.head.append(Object.assign(document.createElement("link"), { rel, href }));
      add("modulepreload", map.three);
      add("modulepreload", `${map["three/addons/"]}controls/OrbitControls.js`);
      page.querySelectorAll('script[type="module"][src]').forEach((s) => add("prefetch", `/3D/${s.getAttribute("src")}`));
    } catch {} // the 3D page still loads normally when opened
  }, 4000);
}

async function handleGenerate(event) {
  event.preventDefault();
  const btn = el("generateBtn");
  const payload = collectInputPayload();
  if (payload.plot_width <= 0 || payload.plot_length <= 0) {
    setStatus("Plot width and length must be greater than 0.", "err");
    return;
  }
  btn.disabled = true;
  setStatus("Drawing your plan… the first one can take a minute while the server wakes up.");
  try {
    const res = await fetch(`${API_BASE}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    renderDesign(data);
    saveDesign(data);
    switchTab("plan");
    setStatus("Your plan is ready.", "ok");
    preload3D();
    checkBackend();
    if (matchMedia("(max-width: 860px)").matches) el("stage").scrollIntoView({ behavior: "smooth" });
  } catch (err) {
    setStatus(err instanceof TypeError ? "Cannot reach the server. Wait a minute and try again." : err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function loadSample() {
  try {
    const res = await fetch(`./output.json?t=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderDesign(data);
    saveDesign(data);
    fillForm(data.input);
    setStatus("This is a sample. Change the details and generate your own.");
  } catch (err) {
    setStatus(`Could not load the sample plan. (${err.message})`, "err");
  }
}

function switchTab(mode) {
  [["plan", "Plan"], ["table", "Table"]].forEach(([key, name]) => {
    el(`tab${name}`).classList.toggle("active", key === mode);
    el(`panel${name}`).classList.toggle("hidden", key !== mode);
  });
  if (mode === "plan" && currentData) refreshPlanFrame();
}

const STORE = "pyxelplot:design:v6";
const THEME_KEY = "pyxelplot:theme";
try { localStorage.removeItem("pyxelplot:design"); localStorage.removeItem("pyxelplot:design:v3"); localStorage.removeItem("pyxelplot:design:v4"); localStorage.removeItem("pyxelplot:design:v5"); } catch {}

function applyTheme(theme) {
  const mode = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = mode;
  el("themeToggleBtn").textContent = mode === "dark" ? "Light mode" : "Dark mode";
  try {
    const win = el("panelPlan")?.contentWindow;
    if (win && typeof win.applyTheme === "function") win.applyTheme(mode);
  } catch {}
}

function initTheme() {
  applyTheme(document.documentElement.dataset.theme);
  el("themeToggleBtn").addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
    try { localStorage.setItem(THEME_KEY, document.documentElement.dataset.theme); } catch {}
  });
}

function refreshPlanFrame() {
  try {
    const win = el("panelPlan")?.contentWindow;
    if (win && typeof win.fetchOutputJson === "function") {
      win.fetchOutputJson();
    }
  } catch {}
}

function saveDesign(data) {
  try { localStorage.setItem(STORE, JSON.stringify(data)); } catch {}
  refreshPlanFrame();
}

function fillForm(input = {}) {
  Object.entries(input).forEach(([key, value]) => {
    if (FLOOR_FIELDS.includes(key) || key === "floor_configs") return;
    const node = el(key);
    if (!node) return;
    if (node.type === "checkbox") node.checked = Boolean(value);
    else {
      if (LENGTH_FIELDS.includes(key)) node.step = "any";
      node.value = value;
    }
  });
  const nFloors = Math.min(5, Math.max(1, parseInt(input.floors, 10) || 1));
  if (el("floors")) el("floors").value = String(nFloors);
  const fallbackCorr = input.corridor_preference === "no" ? 0 : 1;
  if (Array.isArray(input.floor_configs) && input.floor_configs.length > 0) {
    input.floor_configs.forEach((fc, i) => {
      const f = i + 1;
      floorCache[f] = {
        ...defaultFloorConfig(f),
        ...fc,
        floor: f,
        cars_to_park: f === 1 ? Number(fc.cars_to_park ?? fc.parking_spaces ?? 0) : 0,
        corridors: Number(fc.corridors ?? fallbackCorr),
      };
    });
  } else {
    floorCache[1] = {
      floor: 1,
      bedrooms: Number(input.bedrooms ?? 3),
      bathrooms: Number(input.bathrooms ?? 2),
      living_rooms: Number(input.living_rooms ?? 1),
      kitchens: Number(input.kitchens ?? 1),
      dining_rooms: Number(input.dining_rooms ?? (input.dining_room === false ? 0 : 1)),
      balconies: Number(input.balconies ?? (input.has_balcony === false ? 0 : 1)),
      study_rooms: Number(input.study_rooms ?? (input.study_room ? 1 : 0)),
      store_rooms: Number(input.store_rooms ?? 0),
      cars_to_park: Number(input.cars_to_park ?? input.parking_spaces ?? 1),
      corridors: Number(input.corridors ?? fallbackCorr),
    };
    for (let f = 2; f <= nFloors; f++) {
      floorCache[f] = { ...defaultFloorConfig(f), corridors: fallbackCorr };
    }
  }
  activeFloor = 1;
  syncUnitLabels();
  syncStairControls();
  renderFloorTabs();
}

function addSteppers() {
  ["floors", ...FLOOR_FIELDS].forEach((id) => {
    const input = el(id);
    if (!input) return;
    const box = document.createElement("span");
    box.className = "stepper";
    input.replaceWith(box);
    const button = (text, dir) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = text;
      b.setAttribute("aria-label", `${dir > 0 ? "More" : "Fewer"} ${id.replace("_", " ")}`);
      b.addEventListener("click", (e) => {
        e.preventDefault();
        if (input.disabled) return;
        input.value = String(Math.min(Number(input.max), Math.max(Number(input.min), Number(input.value) + dir)));
        if (id === "floors") {
          syncStairControls();
          renderFloorTabs();
        } else {
          saveActiveFloorFromInputs();
        }
      });
      return b;
    };
    box.append(button("−", -1), input, button("+", 1));
  });
}

el("unit").addEventListener("change", () => {
  syncUnitLabels();
  convertLengths();
});
el("floors").addEventListener("input", () => { syncStairControls(); renderFloorTabs(); });
el("floors").addEventListener("change", () => { syncStairControls(); renderFloorTabs(); });
el("floorTabs")?.addEventListener("click", (e) => {
  const btn = e.target.closest(".floor-tab");
  if (btn) selectConfigFloor(Number(btn.dataset.floor));
});
FLOOR_FIELDS.forEach((id) => {
  el(id)?.addEventListener("input", saveActiveFloorFromInputs);
  el(id)?.addEventListener("change", saveActiveFloorFromInputs);
});
el("has_garden")?.addEventListener("change", renderFloorTotals);
if (el("stair_terrace_location")) {
  el("stair_terrace_location").addEventListener("change", syncStairControls);
}
el("designForm").addEventListener("submit", handleGenerate);
el("floorFilter").addEventListener("change", () => {
  if (currentData) {
    const unit = currentData.summary?.unit || currentData.input?.unit || "m";
    renderRoomsTable(currentData.rooms, unit);
  }
});
el("tabPlan").addEventListener("click", () => switchTab("plan"));
el("tabTable").addEventListener("click", () => switchTab("table"));
// Sample plots. The home page links here with ?template=<key>.
const room = (floor, o) => ({ floor, bedrooms: 0, bathrooms: 0, living_rooms: 0, kitchens: 0, dining_rooms: 0,
  balconies: 0, study_rooms: 0, store_rooms: 0, cars_to_park: 0, corridors: 1, ...o });
const TEMPLATES = {
  compact: { title: "1 bedroom", plot: [7.5, 10], terrace: "none",
    floors: [room(1, { bedrooms: 1, bathrooms: 1, living_rooms: 1, kitchens: 1, cars_to_park: 1, corridors: 0 })] },
  family: { title: "2 bedrooms", plot: [9, 12], terrace: "outside",
    floors: [room(1, { bedrooms: 2, bathrooms: 2, living_rooms: 1, kitchens: 1, balconies: 1, cars_to_park: 1, corridors: 0 })] },
  large: { title: "3 bedrooms", plot: [12, 15], terrace: "outside",
    floors: [room(1, { bedrooms: 3, bathrooms: 2, living_rooms: 1, kitchens: 1, dining_rooms: 1, balconies: 1, cars_to_park: 1, corridors: 1 })] },
  duplex: { title: "Two floors", plot: [9, 15], terrace: "outside",
    floors: [room(1, { bedrooms: 1, bathrooms: 1, living_rooms: 1, kitchens: 1, dining_rooms: 1, cars_to_park: 1, corridors: 1 }),
      room(2, { bedrooms: 2, bathrooms: 2, living_rooms: 1, balconies: 1, corridors: 1 })] },
};

function useTemplate(key) {
  const t = TEMPLATES[key];
  if (!t) return;
  fillForm({
    unit: "m", plot_width: t.plot[0], plot_length: t.plot[1], facing: "north", weather: "hot",
    floors: t.floors.length, floor_configs: t.floors, has_garden: false, vastu_preference: false,
    stair_main_location: "inside", stair_terrace_location: t.terrace,
    stair_shape: "auto", stair_width: 1.22, wall_height: 3,
    setback_front: 0.305, setback_rear: 0.305, setback_left: 0.305, setback_right: 0.305,
  });
  el("designForm").requestSubmit();
}

el("templates").innerHTML = Object.entries(TEMPLATES).map(([key, t]) =>
  `<button type="button" data-key="${key}"><b>${t.title}</b><small>${t.plot[0]} × ${t.plot[1]} m plot</small></button>`).join("");
el("templates").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (button && !el("generateBtn").disabled) useTemplate(button.dataset.key);
});
// Open the collapsed section if a field inside it is invalid.
el("designForm").addEventListener("invalid", (e) => { const d = e.target.closest("details"); if (d) d.open = true; }, true);

syncUnitLabels();
initTheme();
addSteppers();
syncStairControls();
renderFloorTabs();
checkBackend();
el("moreBtn").addEventListener("click", showMore);
el("optionBar").addEventListener("click", (e) => {
  const card = e.target.closest(".option-card");
  if (card) selectOption(Number(card.dataset.i));
});
el("panelPlan")?.addEventListener("load", () => {
  applyTheme(document.documentElement.dataset.theme || "light");
  if (currentData) refreshPlanFrame();
});
switchTab("plan");
let saved = null;
try { saved = JSON.parse(localStorage.getItem(STORE)); } catch {}
let ready = Promise.resolve();
if (saved && saved.summary && saved.summary.unused_setback_area != null && Array.isArray(saved.pillars)) {
  renderDesign(saved);
  fillForm(saved.input);
} else {
  try { localStorage.removeItem(STORE); } catch {}
  ready = loadSample(); // finish this before a template, so it cannot overwrite the chosen plot
}
const wanted = new URLSearchParams(location.search).get("template");
if (TEMPLATES[wanted]) {
  history.replaceState(null, "", location.pathname);
  ready.then(() => useTemplate(wanted));
}
