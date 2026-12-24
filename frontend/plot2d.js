const FT_TO_M = 0.3048;

const ROOM_COLORS = {
  living_room: ["#dbeafe", "#1d4ed8"],
  master_bedroom: ["#ede9fe", "#6d28d9"],
  bedroom: ["#e0e7ff", "#4338ca"],
  bathroom: ["#cffafe", "#0e7490"],
  kitchen: ["#fef3c7", "#b45309"],
  dining: ["#ffedd5", "#c2410c"],
  garage: ["#e2e8f0", "#334155"],
  balcony: ["#dcfce7", "#15803d"],
  study: ["#fae8ff", "#a21caf"],
  staircase: ["#f1f5f9", "#475569"],
  corridor: ["#f8fafc", "#64748b"],
};

let currentModel = null;
let currentFloor = 1;
let lastRender = null;
let hoveredRoomId = null;
let hoveredPillarId = null;

const el = (id) => document.getElementById(id);

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtM(v, decimals = 2) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "0";
  const r = Number(n.toFixed(decimals));
  if (Math.abs(r - Math.round(r)) < 1e-9) return String(Math.round(r));
  return r.toFixed(decimals).replace(/\.?0+$/, "");
}

function gridSteps(maxDim) {
  if (maxDim <= 16) return [0.5, 1];
  if (maxDim <= 30) return [1, 2];
  if (maxDim <= 60) return [2, 5];
  return [5, 10];
}

function setStatus(msg, kind = "") {
  const node = el("statusMsg");
  node.textContent = msg;
  node.className = `status-msg ${kind}`.trim();
}

function normalizeToMeters(data) {
  if (!data || !Array.isArray(data.rooms)) {
    throw new Error("JSON must contain a 'rooms' array.");
  }
  const inp = data.input || {};
  const sum = data.summary || {};
  const unit = sum.unit || inp.unit || "m";
  const f = 1; // keep the unit chosen in the form
  const m = (v, fb = 0) => (Number.isFinite(Number(v)) ? Number(v) * f : fb * f);
  const u = unit;

  const rawRooms = data.rooms;
  let pw = m(sum.plot_width ?? inp.plot_width, 12);
  let pl = m(sum.plot_length ?? inp.plot_length, 15);
  if (pw <= 0) pw = Math.max(12, ...rawRooms.map((r) => m(r.x) + m(r.width))) + 1;
  if (pl <= 0) pl = Math.max(15, ...rawRooms.map((r) => m(r.y) + m(r.height))) + 1;

  let bx, by, bw, bh;
  if (rawRooms.length > 0) {
    const minX = Math.min(...rawRooms.map((r) => m(r.x)));
    const minY = Math.min(...rawRooms.map((r) => m(r.y)));
    const maxX = Math.max(...rawRooms.map((r) => m(r.x) + m(r.width)));
    const maxY = Math.max(...rawRooms.map((r) => m(r.y) + m(r.height)));
    bx = minX; by = minY; bw = maxX - minX; bh = maxY - minY;
  } else {
    bx = m(inp.setback_left, 1);
    by = m(inp.setback_front, 1.5);
    bw = Math.max(0, pw - bx - m(inp.setback_right, 1));
    bh = Math.max(0, pl - by - m(inp.setback_rear, 1));
  }

  const rooms = rawRooms.map((r) => {
    const width = m(r.width);
    const height = m(r.height);
    return {
      id: String(r.id || "RM"),
      type: String(r.type || "room"),
      label: String(r.label || (r.type || "Room").replace(/_/g, " ")),
      x: m(r.x),
      y: m(r.y),
      width,
      height,
      floor: Number(r.floor || 1),
      area: width * height,
      doors: (r.doors || []).map((d) => ({
        wall: d.wall || "south",
        offset: m(d.offset),
        width: m(d.width, 0.9),
        height: m(d.height, 2.1),
        connects_to: d.connects_to || "",
      })),
      windows: (r.windows || []).map((w) => ({
        wall: w.wall || "north",
        offset: m(w.offset),
        width: m(w.width, 1.2),
        height: m(w.height, 1.2),
        sill_height: m(w.sill_height, 0.9),
      })),
    };
  });

  const pillars = (Array.isArray(data.pillars) ? data.pillars : []).map((p, i) => ({
    id: String(p.id || `P${String(i + 1).padStart(2, "0")}`),
    x: m(p.x),
    y: m(p.y),
    size: m(p.size, unit === "ft" ? 0.3 / FT_TO_M : 0.3),
    kind: String(p.kind || "grid"),
    floors: Array.isArray(p.floors) ? p.floors.map(Number) : [1],
    top_floor: Number(p.top_floor || (Array.isArray(p.floors) && p.floors.length ? Math.max(...p.floors) : 1)),
    grounded: p.grounded !== false,
    inside_ground_room: p.inside_ground_room || null,
    reason: String(p.reason || "Structural column"),
  }));

  const floors = [...new Set(rooms.map((r) => r.floor))].sort((a, b) => a - b);
  return {
    sourceUnit: unit,
    terrain: sum.terrain || inp.terrain || "flat",
    slope: sum.slope_angle_deg ?? inp.slope_angle_deg ?? 0,
    weather: sum.weather || inp.weather || "hot",
    facing: sum.facing || inp.facing || "north",
    pw, pl, bx, by, bw, bh,
    rooms,
    pillars,
    floors: floors.length ? floors : [1],
  };
}

function drawPlan() {
  if (!currentModel) return;
  const model = currentModel;
  const floorRooms = model.rooms.filter((r) => r.floor === currentFloor);
  const u = model.sourceUnit;
  const pw = model.pw;
  const pl = model.pl;
  const maxDim = Math.max(pw, pl, 1);
  const [minorStep, majorStep] = gridSteps(maxDim);

  const scale = Math.max(4, Math.min(64, Math.min(680 / pw, 620 / pl)));
  const drawW = pw * scale;
  const drawH = pl * scale;
  const padLeft = 74;
  const padRight = 56;
  const padTop = 76;
  const padBottom = 88;
  const cssW = Math.ceil(padLeft + drawW + padRight);
  const cssH = Math.ceil(padTop + drawH + padBottom);

  const canvas = el("planCanvas");
  const dpr = Math.max(2, window.devicePixelRatio || 1);
  canvas.width = Math.round(cssW * dpr);
  canvas.height = Math.round(cssH * dpr);
  canvas.style.width = `${cssW}px`;
  canvas.style.height = `${cssH}px`;

  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const sx = (xM) => padLeft + xM * scale;
  const sy = (yM) => padTop + (pl - yM) * scale;

  ctx.fillStyle = "#f8fafc";
  ctx.fillRect(0, 0, cssW, cssH);

  // Title strip inside exported image
  ctx.fillStyle = "#0f172a";
  ctx.font = "700 15px Inter, system-ui, sans-serif";
  ctx.textAlign = "left";
  ctx.fillText(
    `Floor ${currentFloor} Top View — Plot ${fmtM(pw)} × ${fmtM(pl)} ${u} (Grid in ${u})`,
    padLeft,
    28
  );
  ctx.fillStyle = "#475569";
  ctx.font = "500 11px Inter, system-ui, sans-serif";
  ctx.fillText(
    `Facing: ${model.facing} | Terrain: ${model.terrain}${model.terrain === "sloped" ? ` (${fmtM(model.slope, 1)}°)` : ""} | Climate: ${model.weather}`,
    padLeft,
    46
  );

  // Diagonal hatch pattern for setback zone
  const patCanvas = document.createElement("canvas");
  patCanvas.width = 8; patCanvas.height = 8;
  const pctx = patCanvas.getContext("2d");
  pctx.strokeStyle = "#e2e8f0"; pctx.lineWidth = 1.2;
  pctx.beginPath(); pctx.moveTo(0, 8); pctx.lineTo(8, 0); pctx.stroke();
  const hatch = ctx.createPattern(patCanvas, "repeat");

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(padLeft, padTop, drawW, drawH);
  ctx.fillStyle = hatch;
  ctx.fillRect(padLeft, padTop, drawW, drawH);

  // Minor & major meter grid lines
  const eps = 1e-5;
  ctx.textBaseline = "middle";
  for (let x = 0; x <= pw + eps; x += minorStep) {
    const xx = sx(Math.min(x, pw));
    const isMajor = Math.abs(x / majorStep - Math.round(x / majorStep)) < 1e-4;
    ctx.strokeStyle = isMajor ? "#cbd5e1" : "#e2e8f0";
    ctx.lineWidth = isMajor ? 1.0 : 0.5;
    ctx.beginPath(); ctx.moveTo(xx, padTop); ctx.lineTo(xx, padTop + drawH); ctx.stroke();
    if (isMajor) {
      ctx.fillStyle = "#334155"; ctx.font = "600 10.5px Inter, sans-serif"; ctx.textAlign = "center";
      ctx.fillText(`${fmtM(x, 1)}${u}`, xx, padTop + drawH + 16);
      ctx.fillStyle = "#64748b"; ctx.font = "500 9.5px Inter, sans-serif";
      ctx.fillText(`${fmtM(x, 1)}${u}`, xx, padTop - 11);
      ctx.strokeStyle = "#475569"; ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(xx, padTop + drawH); ctx.lineTo(xx, padTop + drawH + 5); ctx.stroke();
    }
  }
  if (Math.abs(pw / majorStep - Math.round(pw / majorStep)) >= 1e-4) {
    ctx.fillStyle = "#0f172a"; ctx.font = "700 9.5px Inter, sans-serif"; ctx.textAlign = "center";
    ctx.fillText(`${fmtM(pw)}${u}`, sx(pw), padTop + drawH + 30);
  }

  for (let y = 0; y <= pl + eps; y += minorStep) {
    const yy = sy(Math.min(y, pl));
    const isMajor = Math.abs(y / majorStep - Math.round(y / majorStep)) < 1e-4;
    ctx.strokeStyle = isMajor ? "#cbd5e1" : "#e2e8f0";
    ctx.lineWidth = isMajor ? 1.0 : 0.5;
    ctx.beginPath(); ctx.moveTo(padLeft, yy); ctx.lineTo(padLeft + drawW, yy); ctx.stroke();
    if (isMajor) {
      ctx.fillStyle = "#334155"; ctx.font = "600 10.5px Inter, sans-serif"; ctx.textAlign = "right";
      ctx.fillText(`${fmtM(y, 1)}${u}`, padLeft - 9, yy);
      ctx.strokeStyle = "#475569"; ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(padLeft - 5, yy); ctx.lineTo(padLeft, yy); ctx.stroke();
    }
  }
  if (Math.abs(pl / majorStep - Math.round(pl / majorStep)) >= 1e-4) {
    ctx.fillStyle = "#0f172a"; ctx.font = "700 9.5px Inter, sans-serif"; ctx.textAlign = "right";
    ctx.fillText(`${fmtM(pl)}${u}`, padLeft - 9, sy(pl) - 10);
  }

  // Outer plot boundary (dashed)
  ctx.save();
  ctx.setLineDash([7, 5]);
  ctx.strokeStyle = "#0f172a"; ctx.lineWidth = 2;
  ctx.strokeRect(padLeft, padTop, drawW, drawH);
  ctx.restore();

  // Buildable area base
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(sx(model.bx), sy(model.by + model.bh), model.bw * scale, model.bh * scale);

  // Rooms
  for (const r of floorRooms) {
    const [fill, stroke] = ROOM_COLORS[r.type] || ["#f1f5f9", "#334155"];
    const rx = sx(r.x);
    const ry = sy(r.y + r.height);
    const rw = r.width * scale;
    const rh = r.height * scale;
    const isHovered = r.id === hoveredRoomId;

    ctx.fillStyle = fill;
    ctx.fillRect(rx, ry, rw, rh);
    if (isHovered) {
      ctx.fillStyle = "rgba(14, 165, 233, 0.18)";
      ctx.fillRect(rx, ry, rw, rh);
    }
    ctx.strokeStyle = isHovered ? "#0284c7" : "#1e293b";
    ctx.lineWidth = isHovered ? 3 : 2.1;
    ctx.strokeRect(rx, ry, rw, rh);

    if (rw > 10 && rh > 10) {
      ctx.strokeStyle = stroke;
      ctx.globalAlpha = 0.5;
      ctx.lineWidth = 0.9;
      ctx.strokeRect(rx + 2, ry + 2, rw - 4, rh - 4);
      ctx.globalAlpha = 1;
    }
  }

  // Doors & swing arcs
  for (const r of floorRooms) {
    for (const d of r.doors) {
      const off = Math.max(0, d.offset);
      const dw = Math.max(0.2, d.width);
      const rad = Math.min(dw * scale, r.width * scale * 0.72, r.height * scale * 0.72);
      let hx, hy, ex, ey, ox, oy, aStart, aEnd, ccw;
      if (d.wall === "south") {
        hx = sx(r.x + off); hy = sy(r.y); ex = sx(r.x + off + dw); ey = hy; ox = hx; oy = hy - rad;
        aStart = 0; aEnd = -Math.PI / 2; ccw = true;
      } else if (d.wall === "north") {
        hx = sx(r.x + off); hy = sy(r.y + r.height); ex = sx(r.x + off + dw); ey = hy; ox = hx; oy = hy + rad;
        aStart = 0; aEnd = Math.PI / 2; ccw = false;
      } else if (d.wall === "west") {
        hx = sx(r.x); hy = sy(r.y + off); ex = hx; ey = sy(r.y + off + dw); ox = hx + rad; oy = hy;
        aStart = -Math.PI / 2; aEnd = 0; ccw = false;
      } else {
        hx = sx(r.x + r.width); hy = sy(r.y + off); ex = hx; ey = sy(r.y + off + dw); ox = hx - rad; oy = hy;
        aStart = -Math.PI / 2; aEnd = -Math.PI; ccw = true;
      }
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 4.4;
      ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(ex, ey); ctx.stroke();
      if (d.width > (model.sourceUnit === "ft" ? 4.9 : 1.5)) {
        ctx.save(); ctx.setLineDash([6, 4]); ctx.strokeStyle = "#b45309"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(ex, ey); ctx.stroke();
        ctx.restore();
        continue;
      }
      ctx.strokeStyle = "#b45309"; ctx.lineWidth = 1.9;
      ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(ox, oy); ctx.stroke();
      ctx.save(); ctx.setLineDash([3, 2]); ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.arc(hx, hy, rad, aStart, aEnd, ccw); ctx.stroke();
      ctx.restore();
    }
  }

  // Windows
  for (const r of floorRooms) {
    for (const w of r.windows) {
      const off = Math.max(0, w.offset);
      const ww = Math.max(0.2, w.width);
      ctx.fillStyle = "#38bdf8"; ctx.strokeStyle = "#0369a1"; ctx.lineWidth = 1;
      if (w.wall === "south" || w.wall === "north") {
        const wy = w.wall === "south" ? sy(r.y) : sy(r.y + r.height);
        const x1 = sx(r.x + off);
        const seg = Math.max(2, ww * scale);
        ctx.fillRect(x1, wy - 3, seg, 6);
        ctx.strokeRect(x1, wy - 3, seg, 6);
      } else {
        const wx = w.wall === "west" ? sx(r.x) : sx(r.x + r.width);
        const y1 = sy(r.y + off + ww);
        const seg = Math.max(2, ww * scale);
        ctx.fillRect(wx - 3, y1, 6, seg);
        ctx.strokeRect(wx - 3, y1, 6, seg);
      }
    }
  }

  // Room labels & origin pins
  for (const r of floorRooms) {
    const [, stroke] = ROOM_COLORS[r.type] || ["#f1f5f9", "#334155"];
    const rx = sx(r.x);
    const ry = sy(r.y + r.height);
    const rw = r.width * scale;
    const rh = r.height * scale;
    const cx = rx + rw / 2;
    const cy = ry + rh / 2;

    const pinX = sx(r.x), pinY = sy(r.y);
    ctx.fillStyle = "#0f172a";
    ctx.beginPath(); ctx.arc(pinX, pinY, 2.7, 0, Math.PI * 2); ctx.fill();
    if (rw >= 72 && rh >= 42) {
      ctx.fillStyle = "#334155"; ctx.font = "500 8.5px ui-monospace, monospace";
      ctx.textAlign = "left"; ctx.textBaseline = "bottom";
      ctx.fillText(`(${fmtM(r.x)},${fmtM(r.y)})`, pinX + 4, pinY - 3);
    }

    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    if (rw >= 62 && rh >= 58) {
      ctx.fillStyle = "#0f172a"; ctx.font = `700 ${Math.max(9, Math.min(12, rw / 10))}px Inter, sans-serif`;
      ctx.fillText(r.label, cx, cy - 11);
      ctx.fillStyle = stroke; ctx.font = "600 9.5px Inter, sans-serif";
      ctx.fillText(`${fmtM(r.width)}×${fmtM(r.height)} ${u}`, cx, cy + 3);
      ctx.fillStyle = "#334155"; ctx.font = "500 9px Inter, sans-serif";
      ctx.fillText(`${fmtM(r.area, 1)} ${u}²`, cx, cy + 16);
    } else if (rw >= 40 && rh >= 32) {
      ctx.fillStyle = "#0f172a"; ctx.font = "700 8.5px Inter, sans-serif";
      ctx.fillText(r.id, cx, cy - 4);
      ctx.fillStyle = stroke; ctx.font = "600 8px Inter, sans-serif";
      ctx.fillText(`${fmtM(r.width)}×${fmtM(r.height)}${u}`, cx, cy + 7);
    } else {
      ctx.fillStyle = "#0f172a"; ctx.font = "700 7.5px Inter, sans-serif";
      ctx.fillText(r.id, cx, cy);
    }
  }

  // Structural pillars (grounded from Floor 1)
  const floorPillars = model.pillars.filter((p) => p.floors.includes(currentFloor));
  for (const p of floorPillars) {
    const px = sx(p.x), py = sy(p.y);
    const ps = Math.max(7, p.size * scale);
    const isHovered = p.id === hoveredPillarId;
    const isTransfer = p.kind === "transfer";
    ctx.fillStyle = isTransfer ? "#dc2626" : "#0f172a";
    ctx.strokeStyle = isHovered ? "#0284c7" : "#ffffff";
    ctx.lineWidth = isHovered ? 2.5 : 1.2;
    ctx.fillRect(px - ps / 2, py - ps / 2, ps, ps);
    ctx.strokeRect(px - ps / 2, py - ps / 2, ps, ps);
    if (isTransfer) {
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(px - ps / 2 + 1.5, py - ps / 2 + 1.5);
      ctx.lineTo(px + ps / 2 - 1.5, py + ps / 2 - 1.5);
      ctx.moveTo(px + ps / 2 - 1.5, py - ps / 2 + 1.5);
      ctx.lineTo(px - ps / 2 + 1.5, py + ps / 2 - 1.5);
      ctx.stroke();
    }
    if (isHovered || isTransfer) {
      ctx.fillStyle = isTransfer ? "#991b1b" : "#0f172a";
      ctx.font = "700 8px ui-monospace, monospace";
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillText(p.id, px + ps / 2 + 2, py - ps / 2 + 2);
    }
  }

  // Origin marker (0, 0)
  ctx.fillStyle = "#dc2626";
  ctx.beginPath(); ctx.arc(sx(0), sy(0), 4.5, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = "#b91c1c"; ctx.font = "700 9.5px Inter, sans-serif"; ctx.textAlign = "right"; ctx.textBaseline = "top";
  ctx.fillText("(0,0)", sx(0) - 9, sy(0) + 12);

  // Axis titles
  ctx.fillStyle = "#0f172a"; ctx.font = "700 11.5px Inter, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  ctx.fillText(`X Coordinate (${u}) — East →`, padLeft + drawW / 2, padTop + drawH + 49);
  ctx.save();
  ctx.translate(18, padTop + drawH / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.fillText(`Y Coordinate (${u}) — North →`, 0, 0);
  ctx.restore();

  // Scale bar
  const sbM = maxDim <= 20 ? 2 : maxDim <= 50 ? 5 : 10;
  const sbPx = sbM * scale;
  const sbY = padTop + drawH + 68;
  ctx.strokeStyle = "#0f172a"; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(padLeft, sbY); ctx.lineTo(padLeft + sbPx, sbY); ctx.stroke();
  ctx.lineWidth = 1.8;
  ctx.beginPath(); ctx.moveTo(padLeft, sbY - 5); ctx.lineTo(padLeft, sbY + 5); ctx.moveTo(padLeft + sbPx, sbY - 5); ctx.lineTo(padLeft + sbPx, sbY + 5); ctx.stroke();
  ctx.fillStyle = "#0f172a"; ctx.font = "600 10.5px Inter, sans-serif"; ctx.textAlign = "left";
  ctx.fillText(`${sbM} ${u}`, padLeft + sbPx + 8, sbY);

  // North arrow
  const nx = cssW - 28, ny = 36;
  ctx.fillStyle = "#f1f5f9"; ctx.strokeStyle = "#334155"; ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.arc(nx, ny, 19, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.fillStyle = "#0f172a";
  ctx.beginPath(); ctx.moveTo(nx, ny - 13); ctx.lineTo(nx - 5, ny + 5); ctx.lineTo(nx, ny + 1); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#94a3b8";
  ctx.beginPath(); ctx.moveTo(nx, ny - 13); ctx.lineTo(nx + 5, ny + 5); ctx.lineTo(nx, ny + 1); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#0f172a"; ctx.font = "800 9px Inter, sans-serif"; ctx.textAlign = "center"; ctx.fillText("N", nx, ny - 23);

  lastRender = { cssW, cssH, padLeft, padTop, scale, pw, pl, floorRooms, floorPillars };
}

function updateSchedule() {
  const rooms = currentModel.rooms.filter((r) => r.floor === currentFloor);
  el("scheduleBody").innerHTML = rooms
    .map(
      (r) => `<tr>
        <td><strong>${esc(r.label)}</strong><div class="mono" style="color:#64748b;font-size:0.7rem">${esc(r.id)}</div></td>
        <td class="mono">(${fmtM(r.x)}, ${fmtM(r.y)})</td>
        <td class="mono">${fmtM(r.width)}×${fmtM(r.height)}</td>
        <td class="mono">${fmtM(r.area, 1)}</td>
      </tr>`
    )
    .join("");
}

function loadModel(data, label) {
  currentModel = normalizeToMeters(data);
  if (!currentModel.floors.includes(currentFloor)) currentFloor = currentModel.floors[0];
  el("floorSelect").innerHTML = currentModel.floors
    .map((f) => `<option value="${f}" ${f === currentFloor ? "selected" : ""}>Floor ${f}</option>`)
    .join("");
  const trCount = currentModel.pillars.filter((p) => p.kind === "transfer").length;
  const pInfo = currentModel.pillars.length ? ` · ${currentModel.pillars.length} pillar(s)${trCount ? ` (${trCount} transfer)` : ""}` : "";
  el("metaSummary").textContent = `Plot: ${fmtM(currentModel.pw)} × ${fmtM(currentModel.pl)} ${currentModel.sourceUnit} (${fmtM(currentModel.pw * currentModel.pl, 1)} ${currentModel.sourceUnit}²) · ${currentModel.rooms.length} room(s) · ${currentModel.floors.length} floor(s)${pInfo}`;
  document.querySelectorAll(".unit-label").forEach((span) => {
    span.textContent = currentModel.sourceUnit;
  });
  updateSchedule();
  drawPlan();
  setStatus(`Loaded ${label} (coordinates in ${currentModel.sourceUnit}).`, "ok");
}

const STORE = "pyxelplot:design";
if (new URLSearchParams(location.search).has("embed")) document.body.classList.add("embed");
window.addEventListener("storage", (e) => { if (e.key === STORE) fetchOutputJson(); });

async function fetchOutputJson() {
  try {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORE)); } catch {}
    if (saved) return loadModel(saved, "your latest design");
    const res = await fetch(`./output.json?t=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    loadModel(data, "the sample design");
  } catch (err) {
    setStatus(`Could not load ./output.json: ${err.message}`, "err");
  }
}

el("floorSelect").addEventListener("change", (e) => {
  currentFloor = Number(e.target.value);
  hoveredRoomId = null;
  hoveredPillarId = null;
  updateSchedule();
  drawPlan();
});

el("reloadBtn").addEventListener("click", fetchOutputJson);

el("jsonUpload").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    loadModel(parsed, file.name);
  } catch (err) {
    setStatus(`Invalid JSON: ${err.message}`, "err");
  } finally {
    e.target.value = "";
  }
});

el("downloadPngBtn").addEventListener("click", () => {
  if (!currentModel) return;
  el("planCanvas").toBlob((blob) => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `pyxelplot_floor_${currentFloor}_2d.png`;
    a.click();
    URL.revokeObjectURL(url);
    setStatus(`Downloaded pyxelplot_floor_${currentFloor}_2d.png`, "ok");
  }, "image/png");
});

el("planCanvas").addEventListener("mousemove", (e) => {
  if (!lastRender) return;
  const rect = e.target.getBoundingClientRect();
  const cx = (e.clientX - rect.left) * (lastRender.cssW / rect.width);
  const cy = (e.clientY - rect.top) * (lastRender.cssH / rect.height);
  const xM = (cx - lastRender.padLeft) / lastRender.scale;
  const yM = lastRender.pl - (cy - lastRender.padTop) / lastRender.scale;

  if (xM < 0 || xM > lastRender.pw || yM < 0 || yM > lastRender.pl) {
    el("cursorCoords").textContent = "Cursor: outside plot";
    if (hoveredRoomId !== null || hoveredPillarId !== null) {
      hoveredRoomId = null;
      hoveredPillarId = null;
      drawPlan();
    }
    return;
  }

  el("cursorCoords").textContent = `Cursor: (${xM.toFixed(2)}, ${yM.toFixed(2)}) ${currentModel.sourceUnit}`;
  const pHit = (lastRender.floorPillars || []).find((p) => {
    const tol = Math.max(p.size * 0.9, 10 / lastRender.scale);
    return Math.hypot(xM - p.x, yM - p.y) <= tol;
  });
  const hit = pHit ? null : lastRender.floorRooms.find(
    (r) => xM >= r.x && xM <= r.x + r.width && yM >= r.y && yM <= r.y + r.height
  );
  const newPId = pHit ? pHit.id : null;
  const newRId = hit ? hit.id : null;
  if (newPId !== hoveredPillarId || newRId !== hoveredRoomId) {
    hoveredPillarId = newPId;
    hoveredRoomId = newRId;
    drawPlan();
    if (pHit) {
      const span = pHit.floors.length > 1 ? `Floor 1 → ${Math.max(...pHit.floors)}` : `Floor ${pHit.floors[0]}`;
      const gndNote = pHit.inside_ground_room ? `<br>Ground floor room: <span class="mono">${esc(pHit.inside_ground_room)}</span>` : "";
      el("inspectorBox").innerHTML =
        `<strong>Pillar ${esc(pHit.id)}</strong> (<span class="mono">${esc(pHit.kind)}</span>)<br>` +
        `Position: <span class="mono">(${fmtM(pHit.x)}, ${fmtM(pHit.y)}) ${currentModel.sourceUnit}</span><br>` +
        `Size: <span class="mono">${fmtM(pHit.size)} × ${fmtM(pHit.size)} ${currentModel.sourceUnit}</span> · ${span} (grounded)${gndNote}<br>` +
        `Role: ${esc(pHit.reason)}`;
    } else if (hit) {
      el("inspectorBox").innerHTML =
        `<strong>${esc(hit.label)}</strong> (<span class="mono">${esc(hit.id)}</span>)<br>` +
        `Type: <span class="mono">${esc(hit.type)}</span> · Floor ${hit.floor}<br>` +
        `Origin (SW): <span class="mono">(${fmtM(hit.x)}, ${fmtM(hit.y)}) ${currentModel.sourceUnit}</span><br>` +
        `NE Corner: <span class="mono">(${fmtM(hit.x + hit.width)}, ${fmtM(hit.y + hit.height)}) ${currentModel.sourceUnit}</span><br>` +
        `Size: <span class="mono">${fmtM(hit.width)} × ${fmtM(hit.height)} ${currentModel.sourceUnit}</span> (${fmtM(hit.area, 2)} ${currentModel.sourceUnit}²)<br>` +
        `Doors: ${hit.doors.length} · Windows: ${hit.windows.length}`;
    } else {
      el("inspectorBox").textContent = "Setback / open plot margin. Hover over any room or pillar to inspect details.";
    }
  }
});

el("planCanvas").addEventListener("mouseleave", () => {
  el("cursorCoords").textContent = "Cursor: (—, —)";
  if (hoveredRoomId !== null || hoveredPillarId !== null) {
    hoveredRoomId = null;
    hoveredPillarId = null;
    drawPlan();
  }
});

fetchOutputJson();
