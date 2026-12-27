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
  garden: ["#d9f99d", "#4d7c0f"],
  study: ["#fae8ff", "#a21caf"],
  staircase: ["#f1f5f9", "#475569"],
  corridor: ["#f8fafc", "#64748b"],
  dressing: ["#f3e8d8", "#92400e"],
  store: ["#eee7dc", "#78716c"],
};

const EXTERIOR_STAIR_COLORS = {
  fill: "#e0f2fe",
  landing: "#bae6fd",
  accent: "#0284c7",
  border: "#334155",
};

const STAIR_SHAPE_SHORT = {
  straight: "Straight",
  u_shape: "U-180°",
  l_shape: "L-90°",
};

const STAIR_SHAPE_LONG = {
  straight: "Straight (0 bends)",
  u_shape: "U-shaped / Dog-legged (180° bend)",
  l_shape: "L-shaped (90° bend)",
};

const STAIR_ROLE_LABEL = {
  main: "Floor-to-floor",
  main_arrival: "Floor-to-floor arrival",
  terrace: "Top floor to terrace",
  main_and_terrace: "Floor-to-floor & terrace",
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

  const rawRooms = data.rooms;
  let pw = m(sum.plot_width ?? inp.plot_width, 12);
  let pl = m(sum.plot_length ?? inp.plot_length, 15);
  if (pw <= 0) pw = Math.max(12, ...rawRooms.map((r) => m(r.x) + m(r.width))) + 1;
  if (pl <= 0) pl = Math.max(15, ...rawRooms.map((r) => m(r.y) + m(r.height))) + 1;

  // Compute buildable footprint strictly from indoor rooms so exterior setback stairs
  // appear visually on top of the hatched setback margin rather than expanding the slab.
  const indoorRaw = rawRooms.filter((r) => !r.is_exterior);
  const footRooms = indoorRaw.length > 0 ? indoorRaw : rawRooms;
  let bx, by, bw, bh;
  if (footRooms.length > 0) {
    const minX = Math.min(...footRooms.map((r) => m(r.x)));
    const minY = Math.min(...footRooms.map((r) => m(r.y)));
    const maxX = Math.max(...footRooms.map((r) => m(r.x) + m(r.width)));
    const maxY = Math.max(...footRooms.map((r) => m(r.y) + m(r.height)));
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
      area: Number.isFinite(Number(r.area)) ? Number(r.area) : width * height,
      rects: Array.isArray(r.rects) ? r.rects.map((sr) => ({
        x: m(sr.x), y: m(sr.y), width: m(sr.width), height: m(sr.height),
      })) : null,
      polygon: Array.isArray(r.polygon) ? r.polygon.map(([px, py]) => [m(px), m(py)]) : null,
      label_point: Array.isArray(r.label_point) ? [m(r.label_point[0]), m(r.label_point[1])] : null,
      walls: r.walls || null,
      doors: (r.doors || []).map((d) => ({
        wall: d.wall || "south",
        offset: m(d.offset),
        width: m(d.width, 0.9),
        height: m(d.height, 2.1),
        connects_to: d.connects_to || "",
        x1: d.x1 != null ? m(d.x1) : null,
        y1: d.y1 != null ? m(d.y1) : null,
        x2: d.x2 != null ? m(d.x2) : null,
        y2: d.y2 != null ? m(d.y2) : null,
        nx: d.nx ?? null,
        ny: d.ny ?? null,
      })),
      windows: (r.windows || []).map((w) => ({
        wall: w.wall || "north",
        offset: m(w.offset),
        width: m(w.width, 1.2),
        height: m(w.height, 1.2),
        sill_height: m(w.sill_height, 0.9),
        x1: w.x1 != null ? m(w.x1) : null,
        y1: w.y1 != null ? m(w.y1) : null,
        x2: w.x2 != null ? m(w.x2) : null,
        y2: w.y2 != null ? m(w.y2) : null,
      })),
      // Staircase metadata (preserved when present)
      is_exterior: Boolean(r.is_exterior),
      stair_location: r.stair_location || null,
      stair_role: r.stair_role || null,
      stair_shape: r.stair_shape || null,
      stair_bends: r.stair_bends ?? null,
      bend_angle_deg: r.bend_angle_deg ?? null,
      stair_width: r.stair_width ?? null,
      risers: r.risers ?? null,
      riser_m: r.riser_m ?? null,
      tread_m: r.tread_m ?? null,
      flights: Array.isArray(r.flights) ? r.flights : [],
      landings: Array.isArray(r.landings) ? r.landings : [],
      in_setback: Boolean(r.in_setback),
      exterior_side: r.exterior_side || null,
      stair_leg: r.stair_leg ?? null,
      stair_fits: r.stair_fits ?? true,
      stair_draw: r.stair_draw || null,
    };
  });

  const pillars = (Array.isArray(data.pillars) ? data.pillars : []).map((p, i) => {
    const fb = unit === "ft" ? 0.3 / FT_TO_M : 0.3;
    const sz = m(p.size, fb);
    return {
      id: String(p.id || `P${String(i + 1).padStart(2, "0")}`),
      x: m(p.x),
      y: m(p.y),
      size: sz,
      width: m(p.width, sz),
      height: m(p.height, sz),
      kind: String(p.kind || "grid"),
      floors: Array.isArray(p.floors) ? p.floors.map(Number) : [1],
      top_floor: Number(p.top_floor || (Array.isArray(p.floors) && p.floors.length ? Math.max(...p.floors) : 1)),
      grounded: p.grounded !== false,
      inside_ground_room: p.inside_ground_room || null,
      reason: String(p.reason || "Structural column"),
    };
  });

  const floors = [...new Set(rooms.map((r) => r.floor))].sort((a, b) => a - b);
  return {
    sourceUnit: unit,
    terrain: sum.terrain || inp.terrain || "flat",
    slope: sum.slope_angle_deg ?? inp.slope_angle_deg ?? 0,
    weather: sum.weather || inp.weather || "hot",
    facing: sum.facing || inp.facing || "north",
    totalFloors: Number(sum.floors ?? inp.floors ?? (floors.length || 1)),
    stairMainLoc: sum.stair_main_location ?? inp.stair_main_location ?? null,
    stairTerraceLoc: sum.stair_terrace_location ?? inp.stair_terrace_location ?? null,
    stairWidth: sum.stair_width ?? inp.stair_width ?? null,
    stairShape: sum.stair_shape ?? inp.stair_shape ?? null,
    exteriorStairArea: Number(sum.exterior_stair_area ?? 0),
    pw, pl, bx, by, bw, bh,
    rooms,
    pillars,
    floors: floors.length ? floors : [1],
  };
}

function drawStairOverlay(ctx, r, sx, sy, scale) {
  if (r.type !== "staircase" || !r.stair_draw) return;
  const draw = r.stair_draw;
  ctx.save();

  // Landings
  ctx.fillStyle = r.is_exterior ? EXTERIOR_STAIR_COLORS.landing : "#cbd5e1";
  ctx.strokeStyle = "#475569";
  ctx.lineWidth = 1;
  (draw.landings || []).forEach((poly) => {
    if (!Array.isArray(poly) || poly.length < 3) return;
    ctx.beginPath();
    poly.forEach(([x, y], i) => {
      const px = sx(x);
      const py = sy(y);
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  });

  // Step / tread lines
  ctx.strokeStyle = "#64748b";
  ctx.lineWidth = 0.9;
  (draw.treads || []).forEach(([a, b]) => {
    ctx.beginPath();
    ctx.moveTo(sx(a[0]), sy(a[1]));
    ctx.lineTo(sx(b[0]), sy(b[1]));
    ctx.stroke();
  });

  // Central divider for U-shaped / dog-legged stairs
  if (Array.isArray(draw.divider) && draw.divider.length === 2) {
    const [a, b] = draw.divider;
    ctx.strokeStyle = "#334155";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(sx(a[0]), sy(a[1]));
    ctx.lineTo(sx(b[0]), sy(b[1]));
    ctx.stroke();
  }

  // Climb direction arrow (straight, L-bend, or U-turn)
  const arrow = draw.arrow || [];
  if (arrow.length >= 2) {
    const pts = arrow.map(([x, y]) => [sx(x), sy(y)]);
    ctx.strokeStyle = "#0f172a";
    ctx.fillStyle = "#0f172a";
    ctx.lineWidth = 1.5;
    ctx.lineJoin = "round";
    ctx.beginPath();
    pts.forEach(([px, py], i) => (i === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py)));
    ctx.stroke();

    const [x1, y1] = pts[pts.length - 2];
    const [x2, y2] = pts[pts.length - 1];
    if (Math.hypot(x2 - x1, y2 - y1) > 1e-3) {
      const ang = Math.atan2(y2 - y1, x2 - x1);
      const len = Math.max(5.5, Math.min(9, 0.22 * scale));
      ctx.beginPath();
      ctx.moveTo(x2, y2);
      ctx.lineTo(x2 - len * Math.cos(ang - 0.5), y2 - len * Math.sin(ang - 0.5));
      ctx.lineTo(x2 - len * Math.cos(ang + 0.5), y2 - len * Math.sin(ang + 0.5));
      ctx.closePath();
      ctx.fill();
    }
  }

  ctx.restore();
}

function drawLabelPill(ctx, cx, cy, width, height) {
  const x = cx - width / 2;
  const y = cy - height / 2;
  const r = Math.min(4, width / 2, height / 2);
  ctx.save();
  ctx.fillStyle = "rgba(255, 255, 255, 0.86)";
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
}

function formatStairHeader(model) {
  const hasStairData =
    model.stairTerraceLoc !== null ||
    model.rooms.some((r) => r.type === "staircase");
  if (!hasStairData) return "";
  const u = model.sourceUnit;
  const mainTxt = model.totalFloors > 1 ? (model.stairMainLoc || "inside") : "n/a";
  const parts = [`main=${mainTxt}`];
  if (model.stairTerraceLoc) parts.push(`terrace=${model.stairTerraceLoc}`);
  if (model.stairWidth != null) parts.push(`width=${fmtM(model.stairWidth)}${u}`);
  if (model.stairShape) parts.push(`shape=${model.stairShape}`);
  return `Stairs: ${parts.join(", ")}`;
}

function formatStairStepSpec(r, unit) {
  if (r.risers == null || r.riser_m == null || r.tread_m == null) return "";
  if (unit === "ft") {
    const rIn = (Number(r.riser_m) / FT_TO_M) * 12;
    const tIn = (Number(r.tread_m) / FT_TO_M) * 12;
    return `${r.risers} risers (${rIn.toFixed(1)} in) · tread ${tIn.toFixed(1)} in`;
  }
  const rMm = Math.round(Number(r.riser_m) * 1000);
  const tMm = Math.round(Number(r.tread_m) * 1000);
  return `${r.risers} risers (${rMm} mm) · tread ${tMm} mm`;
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
  const stairHeader = formatStairHeader(model);

  const scale = Math.max(4, Math.min(64, Math.min(680 / pw, 620 / pl)));
  const drawW = pw * scale;
  const drawH = pl * scale;
  const padLeft = 74;
  const padRight = 56;
  const padTop = stairHeader ? 90 : 76;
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
    26
  );
  ctx.fillStyle = "#475569";
  ctx.font = "500 11px Inter, system-ui, sans-serif";
  ctx.fillText(
    `Facing: ${model.facing} | Terrain: ${model.terrain}${model.terrain === "sloped" ? ` (${fmtM(model.slope, 1)}°)` : ""} | Climate: ${model.weather}`,
    padLeft,
    43
  );
  if (stairHeader) {
    ctx.fillStyle = "#334155";
    ctx.font = "500 10.5px Inter, system-ui, sans-serif";
    ctx.fillText(stairHeader, padLeft, 58);
  }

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

  // Minor & major grid lines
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

  // Rooms (fill -> stair geometry overlay -> border; supports rectangular and L-shaped polygon rooms)
  for (const r of floorRooms) {
    const isStair = r.type === "staircase";
    const isExtStair = isStair && r.is_exterior;
    const [baseFill, baseStroke] = ROOM_COLORS[r.type] || ["#f1f5f9", "#334155"];
    const fill = isExtStair ? EXTERIOR_STAIR_COLORS.fill : baseFill;
    const stroke = isExtStair ? EXTERIOR_STAIR_COLORS.accent : baseStroke;
    const rx = sx(r.x);
    const ry = sy(r.y + r.height);
    const rw = r.width * scale;
    const rh = r.height * scale;
    const isHovered = r.id === hoveredRoomId;
    const hasPoly = Array.isArray(r.polygon) && r.polygon.length >= 3;

    const tracePoly = () => {
      ctx.beginPath();
      r.polygon.forEach(([px, py], i) => {
        if (i === 0) ctx.moveTo(sx(px), sy(py));
        else ctx.lineTo(sx(px), sy(py));
      });
      ctx.closePath();
    };

    ctx.fillStyle = fill;
    if (hasPoly) {
      tracePoly();
      ctx.fill();
    } else {
      ctx.fillRect(rx, ry, rw, rh);
    }

    if (isStair) {
      drawStairOverlay(ctx, r, sx, sy, scale);
    }

    if (isHovered) {
      ctx.fillStyle = "rgba(14, 165, 233, 0.18)";
      if (hasPoly) {
        tracePoly();
        ctx.fill();
      } else {
        ctx.fillRect(rx, ry, rw, rh);
      }
    }

    ctx.save();
    if ((isExtStair || r.type === "garden") && !isHovered) {
      ctx.setLineDash([6, 3]);
    }
    ctx.strokeStyle = isHovered ? "#0284c7" : (isExtStair ? EXTERIOR_STAIR_COLORS.border : (r.type === "garden" ? "#4d7c0f" : "#1e293b"));
    ctx.lineWidth = isHovered ? 3 : (isExtStair || r.type === "garden" ? 1.9 : 2.1);
    if (hasPoly) {
      tracePoly();
      ctx.stroke();
    } else {
      ctx.strokeRect(rx, ry, rw, rh);
    }
    ctx.restore();

    if (!isStair && !hasPoly && rw > 10 && rh > 10) {
      ctx.strokeStyle = stroke;
      ctx.globalAlpha = 0.5;
      ctx.lineWidth = 0.9;
      ctx.strokeRect(rx + 2, ry + 2, rw - 4, rh - 4);
      ctx.globalAlpha = 1;
    }
  }

  // Wall thickness: thick outer walls, thin inner walls
  for (const r of floorRooms) {
    if (!r.walls) continue;
    const [x, y, w, h] = [sx(r.x), sy(r.y + r.height), r.width * scale, r.height * scale];
    const thin = Math.min(...Object.values(r.walls));
    for (const [side, t] of Object.entries(r.walls)) {
      const outer = t > thin + 0.001 || t > (model.sourceUnit === "ft" ? 0.5 : 0.15);
      const p = Math.max(1.5, (outer ? t : t / 2) * scale);
      ctx.fillStyle = outer ? "#334155" : "#94a3b8";
      if (side === "north") ctx.fillRect(x, y, w, p);
      if (side === "south") ctx.fillRect(x, y + h - p, w, p);
      if (side === "west") ctx.fillRect(x, y, p, h);
      if (side === "east") ctx.fillRect(x + w - p, y, p, h);
    }
  }

  // Doors & swing arcs
  for (const r of floorRooms) {
    for (const d of r.doors) {
      const off = Math.max(0, d.offset);
      const dw = Math.max(0.2, d.width);
      const rad = Math.min(dw * scale, r.width * scale * 0.72, r.height * scale * 0.72);
      let hx, hy, ex, ey, ox, oy, aStart, aEnd, ccw;
      if (d.x1 != null && d.y1 != null && d.x2 != null && d.y2 != null) {
        hx = sx(d.x1); hy = sy(d.y1); ex = sx(d.x2); ey = sy(d.y2);
        const nx = d.nx ?? 0, ny = d.ny ?? 1;
        ox = hx + nx * rad; oy = hy - ny * rad;
        aStart = Math.atan2(ey - hy, ex - hx);
        aEnd = Math.atan2(oy - hy, ox - hx);
        const cross = (ex - hx) * (oy - hy) - (ey - hy) * (ox - hx);
        ccw = cross < 0;
      } else if (d.wall === "south") {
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
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = Math.max(4.4, scale * (model.sourceUnit === "ft" ? 1.0 : 0.3));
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
      if (w.x1 != null && w.y1 != null && w.x2 != null && w.y2 != null) {
        if (Math.abs(w.y1 - w.y2) < 1e-4) {
          const wy = sy(w.y1);
          const xMin = sx(Math.min(w.x1, w.x2));
          const seg = Math.max(2, Math.abs(w.x2 - w.x1) * scale);
          ctx.fillRect(xMin, wy - 3, seg, 6);
          ctx.strokeRect(xMin, wy - 3, seg, 6);
        } else {
          const wx = sx(w.x1);
          const yTop = sy(Math.max(w.y1, w.y2));
          const seg = Math.max(2, Math.abs(w.y2 - w.y1) * scale);
          ctx.fillRect(wx - 3, yTop, 6, seg);
          ctx.strokeRect(wx - 3, yTop, 6, seg);
        }
      } else if (w.wall === "south" || w.wall === "north") {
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
    const isStair = r.type === "staircase";
    const isExtStair = isStair && r.is_exterior;
    const [, baseStroke] = ROOM_COLORS[r.type] || ["#f1f5f9", "#334155"];
    const stroke = isExtStair ? EXTERIOR_STAIR_COLORS.accent : baseStroke;
    const bigR = (Array.isArray(r.rects) && r.rects.length)
      ? r.rects.reduce((a, b) => (b.width * b.height > a.width * a.height ? b : a), r.rects[0])
      : r;
    const rx = sx(bigR.x);
    const ry = sy(bigR.y + bigR.height);
    const rw = bigR.width * scale;
    const rh = bigR.height * scale;
    const cx = r.label_point ? sx(r.label_point[0]) : (rx + rw / 2);
    const cy = r.label_point ? sy(r.label_point[1]) : (ry + rh / 2);

    const pinX = sx(bigR.x), pinY = sy(bigR.y);
    ctx.fillStyle = "#0f172a";
    ctx.beginPath(); ctx.arc(pinX, pinY, 2.7, 0, Math.PI * 2); ctx.fill();
    if (rw >= 72 && rh >= 42) {
      ctx.fillStyle = "#334155"; ctx.font = "500 8.5px ui-monospace, monospace";
      ctx.textAlign = "left"; ctx.textBaseline = "bottom";
      ctx.fillText(`(${fmtM(r.x)},${fmtM(r.y)})`, pinX + 4, pinY - 3);
    }

    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const shortShape = r.stair_shape ? (STAIR_SHAPE_SHORT[r.stair_shape] || r.stair_shape) : "";

    if (rw >= 62 && rh >= 58) {
      if (isStair) {
        drawLabelPill(ctx, cx, cy, Math.min(rw - 8, Math.max(70, rw * 0.82)), 44);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = `700 ${Math.max(9, Math.min(12, rw / 10))}px Inter, sans-serif`;
      ctx.fillText(r.label, cx, cy - 11);
      ctx.fillStyle = stroke; ctx.font = "600 9.5px Inter, sans-serif";
      const midText = isStair && shortShape
        ? `${shortShape}${r.risers != null ? ` · ${r.risers}R` : ""}`
        : `${fmtM(r.width)}×${fmtM(r.height)} ${u}`;
      ctx.fillText(midText, cx, cy + 3);
      ctx.fillStyle = "#334155"; ctx.font = "500 9px Inter, sans-serif";
      ctx.fillText(isStair ? `${fmtM(r.width)}×${fmtM(r.height)} ${u}` : `${fmtM(r.area, 1)} ${u}²`, cx, cy + 16);
    } else if (isStair && rw >= 34 && rh >= 85) {
      // Narrow tall exterior/interior staircase flight (e.g., ~4 ft wide straight run)
      drawLabelPill(ctx, cx, cy, Math.min(rw - 4, 48), 52);
      ctx.fillStyle = "#0f172a"; ctx.font = "700 8.5px Inter, sans-serif";
      ctx.fillText(r.id, cx, cy - 17);
      ctx.fillStyle = stroke; ctx.font = "700 8px Inter, sans-serif";
      ctx.fillText(r.is_exterior ? "Out" : "In", cx, cy - 6);
      if (shortShape) {
        ctx.fillStyle = "#334155"; ctx.font = "600 7.5px Inter, sans-serif";
        ctx.fillText(shortShape, cx, cy + 5);
      }
      if (r.risers != null) {
        ctx.fillStyle = "#334155"; ctx.font = "600 7.5px Inter, sans-serif";
        ctx.fillText(`${r.risers}R`, cx, cy + 16);
      }
    } else if (rw >= 40 && rh >= 32) {
      if (isStair) {
        drawLabelPill(ctx, cx, cy, Math.min(rw - 4, 48), 26);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = "700 8.5px Inter, sans-serif";
      ctx.fillText(isStair || r.type === "corridor" ? r.id : r.label, cx, cy - 4, rw - 6);
      ctx.fillStyle = stroke; ctx.font = "600 8px Inter, sans-serif";
      ctx.fillText(`${fmtM(r.width)}×${fmtM(r.height)}${u}`, cx, cy + 7);
    } else {
      if (isStair) {
        drawLabelPill(ctx, cx, cy, Math.min(rw - 2, 26), 13);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = "700 7.5px Inter, sans-serif";
      ctx.fillText(isStair || r.type === "corridor" ? r.id : r.label, cx, cy, Math.max(rw - 4, 20));
    }
  }

  // Structural pillars (grounded from Floor 1)
  const floorPillars = model.pillars.filter((p) => p.floors.includes(currentFloor));
  for (const p of floorPillars) {
    const px = sx(p.x), py = sy(p.y);
    const pwPx = Math.max(6, (p.width || p.size) * scale);
    const phPx = Math.max(6, (p.height || p.size) * scale);
    const isHovered = p.id === hoveredPillarId;
    const isTransfer = p.kind === "transfer";
    ctx.fillStyle = isTransfer ? "#dc2626" : "#0f172a";
    ctx.strokeStyle = isHovered ? "#0284c7" : "#ffffff";
    ctx.lineWidth = isHovered ? 2.5 : 1.2;
    ctx.fillRect(px - pwPx / 2, py - phPx / 2, pwPx, phPx);
    ctx.strokeRect(px - pwPx / 2, py - phPx / 2, pwPx, phPx);
    if (isTransfer) {
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(px - pwPx / 2 + 1.5, py - phPx / 2 + 1.5);
      ctx.lineTo(px + pwPx / 2 - 1.5, py + phPx / 2 - 1.5);
      ctx.moveTo(px + pwPx / 2 - 1.5, py - phPx / 2 + 1.5);
      ctx.lineTo(px - pwPx / 2 + 1.5, py + phPx / 2 - 1.5);
      ctx.stroke();
    }
    if (isHovered || isTransfer) {
      ctx.fillStyle = isTransfer ? "#991b1b" : "#0f172a";
      ctx.font = "700 8px ui-monospace, monospace";
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillText(p.id, px + pwPx / 2 + 2, py - phPx / 2 + 2);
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
    .map((r) => {
      let extra = esc(r.id);
      if (r.type === "staircase" && r.stair_shape) {
        const parts = [r.id, r.is_exterior ? "Out" : "In", STAIR_SHAPE_SHORT[r.stair_shape] || r.stair_shape];
        if (r.risers != null) parts.push(`${r.risers}R`);
        extra = esc(parts.join(" · "));
      }
      return `<tr>
        <td><strong>${esc(r.label)}</strong><div class="mono" style="color:#64748b;font-size:0.7rem">${extra}</div></td>
        <td class="mono">(${fmtM(r.x)}, ${fmtM(r.y)})</td>
        <td class="mono">${fmtM(r.width)}×${fmtM(r.height)}</td>
        <td class="mono">${fmtM(r.area, 1)}</td>
      </tr>`;
    })
    .join("");
}

function renderInspector(hit, pHit = null) {
  const u = currentModel.sourceUnit;
  if (pHit) {
    const span = pHit.floors.length > 1 ? `Floor 1 → ${Math.max(...pHit.floors)}` : `Floor ${pHit.floors[0]}`;
    const gndNote = pHit.inside_ground_room ? `<br>Ground floor room: <span class="mono">${esc(pHit.inside_ground_room)}</span>` : "";
    el("inspectorBox").innerHTML =
      `<strong>Pillar ${esc(pHit.id)}</strong> (<span class="mono">${esc(pHit.kind)}</span>)<br>` +
      `Position: <span class="mono">(${fmtM(pHit.x)}, ${fmtM(pHit.y)}) ${u}</span><br>` +
      `Size: <span class="mono">${fmtM(pHit.width || pHit.size)} × ${fmtM(pHit.height || pHit.size)} ${u}</span> · ${span} (grounded)${gndNote}<br>` +
      `Role: ${esc(pHit.reason)}`;
    return;
  }
  if (!hit) {
    el("inspectorBox").textContent = "Setback / open plot margin. Hover over any room or pillar to inspect details.";
    return;
  }
  let html =
    `<strong>${esc(hit.label)}</strong> (<span class="mono">${esc(hit.id)}</span>)<br>` +
    `Type: <span class="mono">${esc(hit.type)}</span> · Floor ${hit.floor}<br>` +
    `Origin (SW): <span class="mono">(${fmtM(hit.x)}, ${fmtM(hit.y)}) ${u}</span><br>` +
    `NE Corner: <span class="mono">(${fmtM(hit.x + hit.width)}, ${fmtM(hit.y + hit.height)}) ${u}</span><br>` +
    `Size: <span class="mono">${fmtM(hit.width)} × ${fmtM(hit.height)} ${u}</span> (${fmtM(hit.area, 2)} ${u}²)<br>` +
    `Doors: ${hit.doors.length} · Windows: ${hit.windows.length}`;

  if (hit.type === "staircase" && hit.stair_shape) {
    const locTxt = hit.is_exterior
      ? (hit.in_setback ? "Outside (in setback)" : "Outside (attached bay)")
      : "Inside";
    const roleTxt = STAIR_ROLE_LABEL[hit.stair_role] || hit.stair_role || "—";
    const shapeTxt = STAIR_SHAPE_LONG[hit.stair_shape] || hit.stair_shape;
    const stepSpec = formatStairStepSpec(hit, u);

    html += `<br><hr style="border:none;border-top:1px solid #e2e8f0;margin:6px 0;">`;
    html += `Placement: <strong>${esc(locTxt)}</strong><br>`;
    html += `Role: ${esc(roleTxt)}${hit.stair_leg != null ? ` (Leg ${esc(hit.stair_leg)})` : ""}<br>`;
    html += `Shape: ${esc(shapeTxt)}<br>`;
    if (hit.stair_width != null) {
      html += `Flight width: <span class="mono">${fmtM(hit.stair_width)} ${u}</span><br>`;
    }
    if (stepSpec) {
      html += `Steps: <span class="mono">${esc(stepSpec)}</span>`;
    }
    if (hit.stair_fits === false) {
      html += `<br><span style="color:#b91c1c;font-weight:600;">Exceeds available stair bay dimensions</span>`;
    }
  }
  el("inspectorBox").innerHTML = html;
}

function loadModel(data, label) {
  currentModel = normalizeToMeters(data);
  hoveredRoomId = null;
  hoveredPillarId = null;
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
  el("inspectorBox").textContent = "Move cursor over any room or pillar on the grid to inspect coordinates, dimensions, doors, windows, staircase bends, and columns.";
  updateSchedule();
  drawPlan();
  setStatus(`Loaded ${label} (coordinates in ${currentModel.sourceUnit}).`, "ok");
}

const STORE = "pyxelplot:design:v5";
const THEME_KEY = "pyxelplot:theme";
if (new URLSearchParams(location.search).has("embed")) document.body.classList.add("embed");

function applyTheme(theme) {
  const mode = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = mode;
  const btn = el("themeToggleBtn");
  if (btn) btn.textContent = mode === "dark" ? "Light mode" : "Dark mode";
  try { localStorage.setItem(THEME_KEY, mode); } catch {}
}
window.applyTheme = applyTheme;
try { applyTheme(localStorage.getItem(THEME_KEY) || "light"); } catch {}
el("themeToggleBtn")?.addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

window.addEventListener("storage", (e) => {
  if (e.key === STORE) fetchOutputJson();
  if (e.key === THEME_KEY) applyTheme(e.newValue || "light");
});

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
    const tolX = Math.max((p.width || p.size) * 0.75, 10 / lastRender.scale);
    const tolY = Math.max((p.height || p.size) * 0.75, 10 / lastRender.scale);
    return Math.abs(xM - p.x) <= tolX && Math.abs(yM - p.y) <= tolY;
  });
  const hit = pHit ? null : lastRender.floorRooms.find((r) => {
    const boxes = Array.isArray(r.rects) && r.rects.length ? r.rects : [r];
    return boxes.some((b) => xM >= b.x && xM <= b.x + b.width && yM >= b.y && yM <= b.y + b.height);
  });
  const newPId = pHit ? pHit.id : null;
  const newRId = hit ? hit.id : null;
  if (newPId !== hoveredPillarId || newRId !== hoveredRoomId) {
    hoveredPillarId = newPId;
    hoveredRoomId = newRId;
    drawPlan();
    renderInspector(hit, pHit);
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
