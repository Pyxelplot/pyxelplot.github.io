const API_BASE = ((window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") ? "http://127.0.0.1:8002" : "https://pyxelplot-backend.onrender.com");
let currentData = null;
const MAX_OPTIONS = 5;

const FLOOR_FIELDS = [
  "bedrooms", "bathrooms", "living_rooms",
  "kitchens", "dining_rooms", "balconies",
  "study_rooms", "store_rooms", "cars_to_park",
];

function defaultFloorConfig(floorNum) {
  if (floorNum === 1) {
    return {
      floor: 1, bedrooms: 3, bathrooms: 2, living_rooms: 1,
      kitchens: 1, dining_rooms: 1, balconies: 1,
      study_rooms: 0, store_rooms: 0, cars_to_park: 1,
    };
  }
  return {
    floor: floorNum, bedrooms: 2, bathrooms: 1, living_rooms: 0,
    kitchens: 0, dining_rooms: 0, balconies: 1,
    study_rooms: 0, store_rooms: 0, cars_to_park: 0,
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
    title.textContent = activeFloor === 1 ? "Floor 1 (Ground) Rooms" : `Floor ${activeFloor} Rooms`;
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
  const parts = [
    `${sum("bedrooms")} Bed`,
    `${sum("bathrooms")} Bath`,
    `${sum("living_rooms")} Living`,
    `${sum("kitchens")} Kitchen`,
  ];
  if (sum("dining_rooms")) parts.push(`${sum("dining_rooms")} Dining`);
  if (sum("balconies")) parts.push(`${sum("balconies")} Balcony`);
  if (sum("study_rooms")) parts.push(`${sum("study_rooms")} Study`);
  if (sum("store_rooms")) parts.push(`${sum("store_rooms")} Store`);
  const carsN = sum("cars_to_park"); if (carsN) parts.push(`${carsN} Car${carsN === 1 ? "" : "s"} (~${carsN * 6}m²)`);
  if (el("has_garden")?.checked) parts.push("Garden");
  const prefix = cfgs.length === 1 ? "Floor 1 total" : `Total (${cfgs.length} floors)`;
  box.textContent = `${prefix}: ${parts.join(" · ")}`;
}

function renderFloorTabs() {
  const bar = el("floorTabs");
  if (!bar) return;
  const n = getFloorCount();
  if (activeFloor > n) activeFloor = n;
  let html = "";
  for (let f = 1; f <= n; f++) {
    getFloorConfig(f);
    const label = f === 1 ? "Floor 1 (G)" : `Floor ${f}`;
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

function syncTerrainControl() {
  const isSloped = el("terrain").value === "sloped";
  const slopeInput = el("slope_angle_deg");
  slopeInput.disabled = !isSloped;
  if (!isSloped) {
    slopeInput.value = "0";
  } else if (Number(slopeInput.value) === 0) {
    slopeInput.value = "10";
  }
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
    if (!needsAny) {
      hint.textContent = "No staircase selected for a 1-floor plan without terrace access.";
    } else if (!needsMain) {
      hint.textContent = "1 floor: only Top Floor to Terrace applies. Default width ≈ 4 ft (1.22 m); bends and mid-landings are added automatically as needed.";
    } else {
      hint.textContent = "Default width ≈ 4 ft (1.22 m). Floor-to-floor applies between levels; bends (90°/180°) and mid-landings are added automatically as needed.";
    }
  }
}

async function checkBackend() {
  const pill = el("backendStatus");
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (!res.ok) throw new Error("Unhealthy");
    pill.textContent = "Server online";
    pill.className = "status-pill online";
  } catch {
    pill.textContent = "Server offline";
    pill.className = "status-pill offline";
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
    terrain: el("terrain").value,
    slope_angle_deg: Number(el("slope_angle_deg").value || 0),
    weather: el("weather").value,
    facing: el("facing").value,
    location: el("location").value.trim(),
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
    corridor_preference: el("corridor_preference")?.value || "auto",
    dining_room: dining_rooms > 0,
    has_balcony: balconies > 0,
    study_room: study_rooms > 0,
    has_garden: Boolean(el("has_garden")?.checked),
    vastu_preference: el("vastu_preference").checked,
    architectural_style: el("architectural_style").value,
    stair_main_location: el("stair_main_location")?.value || "inside",
    stair_terrace_location: el("stair_terrace_location")?.value || "outside",
    stair_width: Number(el("stair_width")?.value || (unit === "ft" ? 4.0 : 1.22)),
    stair_shape: el("stair_shape")?.value || "auto",
    setback_front: Number(el("setback_front").value || 0),
    setback_rear: Number(el("setback_rear").value || 0),
    setback_left: Number(el("setback_left").value || 0),
    setback_right: Number(el("setback_right").value || 0),
    wall_height: Number(el("wall_height").value || 3),
    user_notes: el("user_notes").value.trim(),
  };
}

function formatOpenings(list, unit) {
  if (!Array.isArray(list) || list.length === 0) {
    return "—";
  }
  return list
    .map((o) => {
      const extra = o.connects_to ? ` → ${esc(o.connects_to)}` : o.shading_overhang != null ? ` (ovh ${esc(o.shading_overhang)}${esc(unit)})` : "";
      return `<div><span class="mono">${esc(o.wall)}</span> ${esc(o.width)}×${esc(o.height)}${esc(unit)} @${esc(o.offset)}${esc(unit)}${extra}</div>`;
    })
    .join("");
}

function formatStairMeta(r, unit) {
  if (r.type !== "staircase" || !r.stair_shape) return "";
  const loc = r.is_exterior ? "Outside" : "Inside";
  const shapeLabel = {
    straight: "Straight",
    u_shape: "U-180°",
    l_shape: "L-90°",
  }[r.stair_shape] || r.stair_shape;
  const parts = [loc, shapeLabel];
  if (r.risers != null) parts.push(`${r.risers}R`);
  if (r.stair_width != null) parts.push(`${r.stair_width}${unit} wide`);
  if (r.in_setback) parts.push("in setback");
  return `<div class="mono" style="font-size:0.75em;color:#475569;">${esc(parts.join(" · "))}</div>`;
}

function populateFloorFilter(rooms) {
  const select = el("floorFilter");
  const prev = select.value;
  const floors = [...new Set(rooms.map((r) => r.floor))].sort((a, b) => a - b);
  select.innerHTML = `<option value="all">All Floors (${rooms.length})</option>` +
    floors.map((f) => {
      const count = rooms.filter((r) => r.floor === f).length;
      return `<option value="${esc(f)}">Floor ${esc(f)} (${count})</option>`;
    }).join("");
  if (prev !== "all" && floors.includes(Number(prev))) {
    select.value = prev;
  }
}

function renderRoomsTable(rooms, unit) {
  const tbody = el("roomsTbody");
  const filterVal = el("floorFilter").value;
  const filtered = filterVal === "all" ? rooms : rooms.filter((r) => String(r.floor) === filterVal);
  el("roomCountBadge").textContent = `${filtered.length} room${filtered.length === 1 ? "" : "s"}`;

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty-cell">No rooms match this filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((r) => {
      const area = r.area ?? Math.round(r.width * r.height * 100) / 100;
      const label = r.label || r.type.replace(/_/g, " ");
      const stairMeta = formatStairMeta(r, unit);
      return `<tr>
        <td class="mono">${esc(r.id)}</td>
        <td><strong>${esc(label)}</strong>${stairMeta}</td>
        <td class="mono">${esc(r.type)}</td>
        <td>${esc(r.floor)}</td>
        <td class="mono">${esc(r.x)} ${esc(unit)}</td>
        <td class="mono">${esc(r.y)} ${esc(unit)}</td>
        <td class="mono">${esc(r.width)} ${esc(unit)}</td>
        <td class="mono">${esc(r.height)} ${esc(unit)}</td>
        <td class="mono">${esc(area)} ${esc(unit)}²</td>
        <td class="opening-list">${formatOpenings(r.doors, unit)}</td>
        <td class="opening-list">${formatOpenings(r.windows, unit)}</td>
      </tr>`;
    })
    .join("");
}

const PLAN_FILL = {
  living_room: "#bfdbfe", dining: "#fed7aa", kitchen: "#fde68a", bedroom: "#c7d2fe",
  master_bedroom: "#ddd6fe", bathroom: "#a5f3fc", dressing: "#f3e8d8", store: "#eee7dc",
  balcony: "#bbf7d0", garden: "#d9f99d", garage: "#cbd5e1", study: "#f5d0fe", staircase: "#e2e8f0",
};

function thumbnail(option) {
  const { plot_width: w, plot_length: h } = option.summary;
  const sw = w / 150;
  const rects = option.rooms.filter((r) => r.floor === 1).map((r) => {
    const isExtStair = r.type === "staircase" && r.is_exterior;
    const fill = isExtStair ? "#e0f2fe" : (PLAN_FILL[r.type] || "#eef2f8");
    const dash = (isExtStair || r.type === "garden") ? ` stroke-dasharray="${sw * 4},${sw * 2}"` : "";
    if (Array.isArray(r.polygon) && r.polygon.length >= 3) {
      const pts = r.polygon.map(([px, py]) => `${Number(px)},${h - Number(py)}`).join(" ");
      return `<polygon points="${pts}" fill="${fill}" stroke="#14213d" stroke-width="${sw}"${dash}/>`;
    }
    return `<rect x="${Number(r.x)}" y="${h - r.y - r.height}" width="${Number(r.width)}" height="${Number(r.height)}" fill="${fill}" stroke="#14213d" stroke-width="${sw}"${dash}/>`;
  }).join("");
  const ps = Math.max(w, h) / 48;
  const dots = (option.pillars || []).filter((p) => (p.floors || [1]).includes(1)).map((p) =>
    `<rect x="${Number(p.x) - ps / 2}" y="${h - Number(p.y) - ps / 2}" width="${ps}" height="${ps}" fill="${p.kind === "transfer" ? "#dc2626" : "#0f172a"}"/>`).join("");
  return `<svg viewBox="0 0 ${Number(w)} ${Number(h)}" aria-hidden="true">${rects}${dots}</svg>`;
}

function renderOptions(data) {
  const options = data.options || [];
  el("optionBar").innerHTML = options.map((o, i) => {
    const pList = Array.isArray(o.pillars) ? o.pillars : [];
    const tr = pList.filter((p) => p.kind === "transfer").length;
    const pLabel = pList.length ? `<span>${esc(pList.length)} pillars${tr ? ` (${esc(tr)} transfer)` : ""}</span>` : "";
    return `<button type="button" class="option-card${i === (data.selected || 0) ? " active" : ""}" data-i="${i}">
      ${thumbnail(o)}<strong>Design ${i + 1}: ${esc(o.name)}</strong>
      <span>Score ${esc(o.score)}/100</span>${(o.summary.warnings || []).some((w) => /shrunk|minimum/.test(w)) ? "<span>Some rooms are tight</span>" : ""}${pLabel}<span>Corridor ${esc(o.summary.circulation_pct)}% of floor area</span>
      <span>Window to room area ${esc(o.summary.daylight_pct)}%</span></button>`;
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
    const localHint = API_BASE.startsWith("http://127.0.0.1") ? " (make sure your local backend is running on port 8002)" : "";
    setStatus(`Backend error: ${err.message}${localHint}`, "err");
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

  const warningBox = el("warningBox");
  if (Array.isArray(s.warnings) && s.warnings.length > 0) {
    warningBox.textContent = s.warnings.join(" ");
    warningBox.classList.remove("hidden");
  } else {
    warningBox.classList.add("hidden");
  }

  let plotVal = "—";
  if (s.plot_area != null) {
    plotVal = s.unused_pct != null
      ? `${s.plot_area} ${unit}² (${s.unused_pct}% unused)`
      : `${s.plot_area} ${unit}²`;
  }

  let buildableVal = "—";
  if (s.buildable_width != null) {
    buildableVal = s.ground_coverage_pct != null
      ? `${s.buildable_width} × ${s.buildable_length} ${unit} (${s.ground_coverage_pct}% cov.)`
      : `${s.buildable_width} × ${s.buildable_length} ${unit}`;
  }

  let builtVal = "—";
  if (s.total_built_area != null) {
    builtVal = s.exterior_stair_area > 0
      ? `${s.total_built_area} ${unit}² (incl. ${s.exterior_stair_area} ext. stair)`
      : `${s.total_built_area} ${unit}²`;
  }

  const pillarsVal = Array.isArray(data.pillars)
    ? `${data.pillars.length} (${data.pillars.filter((p) => p.kind === "transfer").length} transfer)`
    : (s.pillar_count != null ? `${s.pillar_count} (${s.transfer_pillar_count || 0} transfer)` : "—");

  const cards = [
    ["Plot Area", plotVal],
    ["Buildable Footprint", buildableVal],
    ["Total Built Area", builtVal],
    ["Floors", s.floors ?? "—"],
    ["Pillars", pillarsVal],
    ["Foundation", s.foundation_type ?? "—"],
    ["Roof System", s.roof_type ?? "—"],
  ];
  el("summaryGrid").innerHTML = cards
    .map(([label, val]) => `<div class="kpi-card"><div class="kpi-label">${esc(label)}</div><div class="kpi-val">${esc(val)}</div></div>`)
    .join("");

  const notes = Array.isArray(s.climate_recommendations) ? s.climate_recommendations : [];
  el("climateList").innerHTML = notes.map((n) => `<span class="note-chip">${esc(n)}</span>`).join("");

  renderOptions(data);
  populateFloorFilter(data.rooms);
  renderRoomsTable(data.rooms, unit);
  el("jsonPreview").textContent = JSON.stringify(data, null, 2);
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
  setStatus("Drawing your plan… the free server can take a minute to wake up.");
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
    setStatus(`Generated ${data.rooms.length} rooms. The floor plan is updated.`, "ok");
    checkBackend();
  } catch (err) {
    const localHint = API_BASE.startsWith("http://127.0.0.1") ? " (make sure your local backend is running on port 8002)" : "";
    setStatus(`Backend error: ${err.message}${localHint}`, "err");
  } finally {
    btn.disabled = false;
  }
}

async function loadLatestJsonFile() {
  try {
    const res = await fetch(`./output.json?t=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    renderDesign(data);
    saveDesign(data);
    fillForm(data.input);
    setStatus("Loaded the sample design.", "ok");
  } catch (err) {
    setStatus(`Could not load ./output.json: ${err.message}`, "err");
  }
}

function downloadOutputJson() {
  if (!currentData) {
    setStatus("Nothing to download yet.", "err");
    return;
  }
  const blob = new Blob([JSON.stringify(currentData, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "output.json";
  a.click();
  URL.revokeObjectURL(url);
}

function switchTab(mode) {
  [["plan", "Plan"], ["table", "Table"], ["json", "Json"]].forEach(([key, name]) => {
    el(`tab${name}`).classList.toggle("active", key === mode);
    el(`panel${name}`).classList.toggle("hidden", key !== mode);
  });
  el("copyJsonBtn").classList.toggle("hidden", mode !== "json");
  el("floorFilter").parentElement.classList.toggle("hidden", mode !== "table");
  if (mode === "plan" && currentData) {
    refreshPlanFrame();
  }
}

const STORE = "pyxelplot:design:v5";
const THEME_KEY = "pyxelplot:theme";
try { localStorage.removeItem("pyxelplot:design"); localStorage.removeItem("pyxelplot:design:v3"); localStorage.removeItem("pyxelplot:design:v4"); } catch {}

function applyTheme(theme) {
  const mode = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = mode;
  const btn = el("themeToggleBtn");
  if (btn) btn.textContent = mode === "dark" ? "Light mode" : "Dark mode";
  try { localStorage.setItem(THEME_KEY, mode); } catch {}
  try {
    const win = el("panelPlan")?.contentWindow;
    if (win && typeof win.applyTheme === "function") win.applyTheme(mode);
  } catch {}
}

function initTheme() {
  let savedTheme = "light";
  try { savedTheme = localStorage.getItem(THEME_KEY) || "light"; } catch {}
  applyTheme(savedTheme);
  el("themeToggleBtn")?.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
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
  if (Array.isArray(input.floor_configs) && input.floor_configs.length > 0) {
    input.floor_configs.forEach((fc, i) => {
      const f = i + 1;
      floorCache[f] = {
        ...defaultFloorConfig(f),
        ...fc,
        floor: f,
        cars_to_park: f === 1 ? Number(fc.cars_to_park ?? fc.parking_spaces ?? 0) : 0,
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
    };
    for (let f = 2; f <= nFloors; f++) {
      floorCache[f] = defaultFloorConfig(f);
    }
  }
  activeFloor = 1;
  initTheme();
syncUnitLabels();
  el("slope_angle_deg").disabled = el("terrain").value !== "sloped";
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
el("terrain").addEventListener("change", syncTerrainControl);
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
el("loadLatestBtn").addEventListener("click", loadLatestJsonFile);
el("downloadJsonBtn").addEventListener("click", downloadOutputJson);
el("floorFilter").addEventListener("change", () => {
  if (currentData) {
    const unit = currentData.summary?.unit || currentData.input?.unit || "m";
    renderRoomsTable(currentData.rooms, unit);
  }
});
el("tabPlan").addEventListener("click", () => switchTab("plan"));
el("tabTable").addEventListener("click", () => switchTab("table"));
el("tabJson").addEventListener("click", () => switchTab("json"));
el("copyJsonBtn").addEventListener("click", async () => {
  if (!currentData) return;
  try {
    await navigator.clipboard.writeText(JSON.stringify(currentData, null, 2));
    setStatus("Copied JSON to clipboard.", "ok");
  } catch {
    setStatus("Clipboard copy blocked by browser.", "err");
  }
});
el("jsonUpload").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    renderDesign(parsed);
    saveDesign(parsed);
    fillForm(parsed.input);
    setStatus(`Loaded ${file.name} into table.`, "ok");
  } catch (err) {
    setStatus(`Invalid JSON file: ${err.message}`, "err");
  } finally {
    e.target.value = "";
  }
});

syncUnitLabels();
syncTerrainControl();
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
if (saved && saved.summary && saved.summary.unused_setback_area != null && Array.isArray(saved.pillars)) {
  renderDesign(saved);
  fillForm(saved.input);
} else {
  try { localStorage.removeItem(STORE); } catch {}
  loadLatestJsonFile();
}
