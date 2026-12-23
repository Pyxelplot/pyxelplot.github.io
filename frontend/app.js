const API_BASE = ((window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost") ? "http://127.0.0.1:8002" : "https://pyxelplot-backend.onrender.com");
let currentData = null;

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

const LENGTH_FIELDS = ["plot_width", "plot_length", "setback_front", "setback_rear", "setback_left", "setback_right", "wall_height"];

function convertLengths() {
  const factor = el("unit").value === "ft" ? 1 / 0.3048 : 0.3048;
  LENGTH_FIELDS.forEach((id) => {
    const input = el(id);
    input.step = "any";
    if (id.startsWith("plot_")) input.min = el("unit").value === "ft" ? "9.84" : "3";
    if (id === "wall_height") input.min = el("unit").value === "ft" ? "7.87" : "2.4";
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

async function checkBackend() {
  const pill = el("backendStatus");
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (!res.ok) throw new Error("Unhealthy");
    pill.textContent = "Backend :8002 Online";
    pill.className = "status-pill online";
  } catch {
    pill.textContent = "Backend :8002 Offline";
    pill.className = "status-pill offline";
  }
}

function collectInputPayload() {
  return {
    plot_width: Number(el("plot_width").value),
    plot_length: Number(el("plot_length").value),
    unit: el("unit").value,
    terrain: el("terrain").value,
    slope_angle_deg: Number(el("slope_angle_deg").value || 0),
    weather: el("weather").value,
    facing: el("facing").value,
    location: el("location").value.trim(),
    bedrooms: parseInt(el("bedrooms").value, 10),
    bathrooms: parseInt(el("bathrooms").value, 10),
    floors: parseInt(el("floors").value, 10),
    living_rooms: parseInt(el("living_rooms").value, 10),
    kitchens: parseInt(el("kitchens").value, 10),
    dining_room: el("dining_room").checked,
    parking_spaces: parseInt(el("parking_spaces").value, 10),
    has_balcony: el("has_balcony").checked,
    study_room: el("study_room").checked,
    vastu_preference: el("vastu_preference").checked,
    architectural_style: el("architectural_style").value,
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
      return `<tr>
        <td class="mono">${esc(r.id)}</td>
        <td><strong>${esc(label)}</strong></td>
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

  const cards = [
    ["Plot Area", s.plot_area != null ? `${s.plot_area} ${unit}²` : "—"],
    ["Buildable Footprint", s.buildable_width != null ? `${s.buildable_width} × ${s.buildable_length} ${unit}` : "—"],
    ["Total Built Area", s.total_built_area != null ? `${s.total_built_area} ${unit}²` : "—"],
    ["Floors", s.floors ?? "—"],
    ["Foundation", s.foundation_type ?? "—"],
    ["Roof System", s.roof_type ?? "—"],
  ];
  el("summaryGrid").innerHTML = cards
    .map(([label, val]) => `<div class="kpi-card"><div class="kpi-label">${esc(label)}</div><div class="kpi-val">${esc(val)}</div></div>`)
    .join("");

  const notes = Array.isArray(s.climate_recommendations) ? s.climate_recommendations : [];
  el("climateList").innerHTML = notes.map((n) => `<span class="note-chip">${esc(n)}</span>`).join("");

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
  setStatus("Sending input JSON to backend :8002...");
  try {
    const res = await fetch(`${API_BASE}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    renderDesign(data);
    setStatus(`Generated ${data.rooms.length} rooms and saved output.json.`, "ok");
    checkBackend();
  } catch (err) {
    setStatus(`Backend error: ${err.message}`, "err");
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
    setStatus("Loaded ./output.json into table.", "ok");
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
  const showTable = mode === "table";
  el("tabTable").classList.toggle("active", showTable);
  el("tabJson").classList.toggle("active", !showTable);
  el("panelTable").classList.toggle("hidden", !showTable);
  el("panelJson").classList.toggle("hidden", showTable);
  el("copyJsonBtn").classList.toggle("hidden", showTable);
}

el("unit").addEventListener("change", () => {
  syncUnitLabels();
  convertLengths();
});
el("terrain").addEventListener("change", syncTerrainControl);
el("designForm").addEventListener("submit", handleGenerate);
el("loadLatestBtn").addEventListener("click", loadLatestJsonFile);
el("downloadJsonBtn").addEventListener("click", downloadOutputJson);
el("floorFilter").addEventListener("change", () => {
  if (currentData) {
    const unit = currentData.summary?.unit || currentData.input?.unit || "m";
    renderRoomsTable(currentData.rooms, unit);
  }
});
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
    setStatus(`Loaded ${file.name} into table.`, "ok");
  } catch (err) {
    setStatus(`Invalid JSON file: ${err.message}`, "err");
  } finally {
    e.target.value = "";
  }
});

syncUnitLabels();
syncTerrainControl();
checkBackend();
loadLatestJsonFile();
