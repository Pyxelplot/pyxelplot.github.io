const FT_TO_M = 0.3048;

const ROOM_COLORS = {
  living_room: "#ffffff", master_bedroom: "#ffffff", bedroom: "#ffffff", bathroom: "#eef5f8",
  kitchen: "#ffffff", dining: "#ffffff", garage: "#ececea", balcony: "#eef6ee",
  garden: "#e4f1dc", study: "#ffffff", staircase: "#f4f4f2", corridor: "#fafaf9",
  dressing: "#f7f7f5", store: "#f3f3f0",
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
      // inside-the-walls size; rooms without walls keep their outline size
      clearWidth: m(r.clear_width, width),
      clearHeight: m(r.clear_height, height),
      clearArea: m(r.clear_area, Number.isFinite(Number(r.area)) ? Number(r.area) : width * height),
      rects: Array.isArray(r.rects) ? r.rects.map((sr) => ({
        x: m(sr.x), y: m(sr.y), width: m(sr.width), height: m(sr.height),
      })) : null,
      polygon: Array.isArray(r.polygon) ? r.polygon.map(([px, py]) => [m(px), m(py)]) : null,
      label_point: Array.isArray(r.label_point) ? [m(r.label_point[0]), m(r.label_point[1])] : null,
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
    walls: (data.walls || []).map((w) => ({ floor: w.floor, x1: m(w.x1), y1: m(w.y1), x2: m(w.x2), y2: m(w.y2), t: m(w.thickness) })),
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
  const padLeft = 54;
  const padRight = 36;
  const padTop = 76;
  const padBottom = 68;
  const cssW = Math.max(330, Math.ceil(padLeft + drawW + padRight));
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

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, cssW, cssH);

  // Title strip inside exported image
  const facing = String(model.facing);
  ctx.fillStyle = "#18181b";
  ctx.font = "700 15px Instrument Sans, system-ui, sans-serif";
  ctx.textAlign = "left";
  ctx.fillText(`${currentFloor === 1 ? "Ground floor" : `Floor ${currentFloor}`}, plot ${fmtM(pw)} × ${fmtM(pl)} ${u}`, padLeft, 30, cssW - padLeft - 58);
  ctx.fillStyle = "#666670";
  ctx.font = "500 11px Instrument Sans, system-ui, sans-serif";
  ctx.fillText(`Faces ${facing}. Concept plan only.`, padLeft, 48, cssW - padLeft - 58);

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
      ctx.fillStyle = "#334155"; ctx.font = "600 10.5px Instrument Sans, sans-serif"; ctx.textAlign = "center";
      ctx.fillText(`${fmtM(x, 1)}${u}`, xx, padTop + drawH + 16);
      ctx.strokeStyle = "#475569"; ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(xx, padTop + drawH); ctx.lineTo(xx, padTop + drawH + 5); ctx.stroke();
    }
  }
  if (Math.abs(pw / majorStep - Math.round(pw / majorStep)) >= 1e-4) {
    ctx.fillStyle = "#0f172a"; ctx.font = "700 9.5px Instrument Sans, sans-serif"; ctx.textAlign = "center";
    ctx.fillText(`${fmtM(pw)}${u}`, sx(pw), padTop + drawH + 30);
  }

  for (let y = 0; y <= pl + eps; y += minorStep) {
    const yy = sy(Math.min(y, pl));
    const isMajor = Math.abs(y / majorStep - Math.round(y / majorStep)) < 1e-4;
    ctx.strokeStyle = isMajor ? "#cbd5e1" : "#e2e8f0";
    ctx.lineWidth = isMajor ? 1.0 : 0.5;
    ctx.beginPath(); ctx.moveTo(padLeft, yy); ctx.lineTo(padLeft + drawW, yy); ctx.stroke();
    if (isMajor) {
      ctx.fillStyle = "#334155"; ctx.font = "600 10.5px Instrument Sans, sans-serif"; ctx.textAlign = "right";
      ctx.fillText(`${fmtM(y, 1)}${u}`, padLeft - 9, yy);
      ctx.strokeStyle = "#475569"; ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(padLeft - 5, yy); ctx.lineTo(padLeft, yy); ctx.stroke();
    }
  }
  if (Math.abs(pl / majorStep - Math.round(pl / majorStep)) >= 1e-4) {
    ctx.fillStyle = "#0f172a"; ctx.font = "700 9.5px Instrument Sans, sans-serif"; ctx.textAlign = "right";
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
    const baseFill = ROOM_COLORS[r.type] || "#ffffff";
    const fill = isExtStair ? EXTERIOR_STAIR_COLORS.fill : baseFill;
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

  }

  // Keep junctions between connected corridors open (no solid partition line across intersections)
  const floorCorrs = floorRooms.filter((r) => r.type === "corridor");
  for (let i = 0; i < floorCorrs.length; i++) {
    for (let j = i + 1; j < floorCorrs.length; j++) {
      const a = floorCorrs[i], b = floorCorrs[j];
      const ox0 = Math.max(a.x, b.x), ox1 = Math.min(a.x + a.width, b.x + b.width);
      const oy0 = Math.max(a.y, b.y), oy1 = Math.min(a.y + a.height, b.y + b.height);
      ctx.save();
      ctx.strokeStyle = ROOM_COLORS.corridor;
      ctx.lineWidth = 4;
      ctx.lineCap = "butt";
      if (Math.abs(ox0 - ox1) < 0.03 && oy1 - oy0 > 0.25) {
        ctx.beginPath();
        ctx.moveTo(sx(ox0), sy(oy0 + 0.04));
        ctx.lineTo(sx(ox0), sy(oy1 - 0.04));
        ctx.stroke();
      } else if (Math.abs(oy0 - oy1) < 0.03 && ox1 - ox0 > 0.25) {
        ctx.beginPath();
        ctx.moveTo(sx(ox0 + 0.04), sy(oy0));
        ctx.lineTo(sx(ox1 - 0.04), sy(oy0));
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  // Walls go under the doors, windows and labels so they never hide them
  ctx.save();
  ctx.strokeStyle = "#27272a";
  ctx.lineCap = "square";
  model.walls.filter((w) => w.floor === currentFloor).forEach((w) => {
    ctx.lineWidth = w.t * scale;
    ctx.beginPath();
    ctx.moveTo(sx(w.x1), sy(w.y1));
    ctx.lineTo(sx(w.x2), sy(w.y2));
    ctx.stroke();
  });
  ctx.restore();

  const gap = Math.max(4.4, ...model.walls.filter((w) => w.floor === currentFloor).map((w) => w.t * scale + 1));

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
      ctx.strokeStyle = "#ffffff"; ctx.lineWidth = gap; ctx.lineCap = "butt";
      ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(ex, ey); ctx.stroke();
      if (d.width > (model.sourceUnit === "ft" ? 4.9 : 1.5)) {
        ctx.save(); ctx.setLineDash([6, 4]); ctx.strokeStyle = "#52525b"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(ex, ey); ctx.stroke();
        ctx.restore();
        continue;
      }
      ctx.strokeStyle = "#52525b"; ctx.lineWidth = 1.9;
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
      ctx.fillStyle = "#dbeafe"; ctx.strokeStyle = "#2563eb"; ctx.lineWidth = 1;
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
    const stroke = "#52525b";
    const bigR = (Array.isArray(r.rects) && r.rects.length)
      ? r.rects.reduce((a, b) => (b.width * b.height > a.width * a.height ? b : a), r.rects[0])
      : r;
    const rx = sx(bigR.x);
    const ry = sy(bigR.y + bigR.height);
    const rw = bigR.width * scale;
    const rh = bigR.height * scale;
    const cx = r.label_point ? sx(r.label_point[0]) : (rx + rw / 2);
    const cy = r.label_point ? sy(r.label_point[1]) : (ry + rh / 2);

    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const shortShape = r.stair_shape ? (STAIR_SHAPE_SHORT[r.stair_shape] || r.stair_shape) : "";

    if (rw >= 62 && rh >= 58) {
      if (isStair || r.type === "corridor") { // keeps the text readable where a wall crosses it
        drawLabelPill(ctx, cx, cy, Math.min(rw - 8, Math.max(70, rw * 0.82)), 44);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = `700 ${Math.max(9, Math.min(12, rw / 10))}px Instrument Sans, sans-serif`;
      ctx.fillText(r.label, cx, cy - 11);
      ctx.fillStyle = stroke; ctx.font = "600 9.5px Instrument Sans, sans-serif";
      const midText = isStair && shortShape
        ? `${shortShape}${r.risers != null ? ` · ${r.risers}R` : ""}`
        : `${fmtM(r.clearWidth)}×${fmtM(r.clearHeight)} ${u}`;
      ctx.fillText(midText, cx, cy + 3);
      ctx.fillStyle = "#334155"; ctx.font = "500 9px Instrument Sans, sans-serif";
      ctx.fillText(isStair ? `${fmtM(r.clearWidth)}×${fmtM(r.clearHeight)} ${u}` : `${fmtM(r.clearArea, 1)} ${u}²`, cx, cy + 16);
    } else if (isStair && rw >= 34 && rh >= 85) {
      // Narrow tall exterior/interior staircase flight (e.g., ~4 ft wide straight run)
      drawLabelPill(ctx, cx, cy, Math.min(rw - 4, 48), 52);
      ctx.fillStyle = "#0f172a"; ctx.font = "700 8.5px Instrument Sans, sans-serif";
      ctx.fillText("Stairs", cx, cy - 17);
      ctx.fillStyle = stroke; ctx.font = "700 8px Instrument Sans, sans-serif";
      ctx.fillText(r.is_exterior ? "Out" : "In", cx, cy - 6);
      if (shortShape) {
        ctx.fillStyle = "#334155"; ctx.font = "600 7.5px Instrument Sans, sans-serif";
        ctx.fillText(shortShape, cx, cy + 5);
      }
      if (r.risers != null) {
        ctx.fillStyle = "#334155"; ctx.font = "600 7.5px Instrument Sans, sans-serif";
        ctx.fillText(`${r.risers}R`, cx, cy + 16);
      }
    } else if (rw >= 40 && rh >= 32) {
      if (isStair) {
        drawLabelPill(ctx, cx, cy, Math.min(rw - 4, 48), 26);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = "700 8.5px Instrument Sans, sans-serif";
      ctx.fillText(isStair ? "Stairs" : r.label, cx, cy - 4, rw - 6);
      ctx.fillStyle = stroke; ctx.font = "600 8px Instrument Sans, sans-serif";
      ctx.fillText(`${fmtM(r.clearWidth)}×${fmtM(r.clearHeight)}${u}`, cx, cy + 7);
    } else {
      if (isStair) {
        drawLabelPill(ctx, cx, cy, Math.min(rw - 2, 26), 13);
      }
      ctx.fillStyle = "#0f172a"; ctx.font = "700 7.5px Instrument Sans, sans-serif";
      ctx.fillText(isStair ? "Stairs" : r.label, cx, cy, Math.max(rw - 4, 20));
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

  // Scale bar
  const sbM = maxDim <= 20 ? 2 : maxDim <= 50 ? 5 : 10;
  const sbPx = sbM * scale;
  const sbY = padTop + drawH + 48;
  ctx.strokeStyle = "#0f172a"; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(padLeft, sbY); ctx.lineTo(padLeft + sbPx, sbY); ctx.stroke();
  ctx.lineWidth = 1.8;
  ctx.beginPath(); ctx.moveTo(padLeft, sbY - 5); ctx.lineTo(padLeft, sbY + 5); ctx.moveTo(padLeft + sbPx, sbY - 5); ctx.lineTo(padLeft + sbPx, sbY + 5); ctx.stroke();
  ctx.fillStyle = "#0f172a"; ctx.font = "600 10.5px Instrument Sans, sans-serif"; ctx.textAlign = "left";
  ctx.fillText(`${sbM} ${u}`, padLeft + sbPx + 8, sbY);

  // North arrow
  const nx = cssW - 28, ny = 36;
  ctx.fillStyle = "#f1f5f9"; ctx.strokeStyle = "#334155"; ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.arc(nx, ny, 19, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.fillStyle = "#0f172a";
  ctx.beginPath(); ctx.moveTo(nx, ny - 13); ctx.lineTo(nx - 5, ny + 5); ctx.lineTo(nx, ny + 1); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#94a3b8";
  ctx.beginPath(); ctx.moveTo(nx, ny - 13); ctx.lineTo(nx + 5, ny + 5); ctx.lineTo(nx, ny + 1); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#0f172a"; ctx.font = "800 9px Instrument Sans, sans-serif"; ctx.textAlign = "center"; ctx.fillText("N", nx, ny - 23);

  lastRender = { cssW, cssH, padLeft, padTop, scale, pw, pl, floorRooms, floorPillars };
  applyZoom();
}

let zoom = 0; // 0 means "fit the window"
let shownZoom = 1;

function applyZoom() {
  if (!lastRender) return;
  const stage = el("canvasStage");
  const fit = Math.min((stage.clientWidth - 32) / lastRender.cssW, (stage.clientHeight - 32) / lastRender.cssH, 1.5);
  shownZoom = zoom || Math.max(fit, 0.3);
  const canvas = el("planCanvas");
  canvas.style.width = `${lastRender.cssW * shownZoom}px`;
  canvas.style.height = `${lastRender.cssH * shownZoom}px`;
}

function renderFloorPills() {
  el("floorPills").innerHTML = currentModel.floors
    .map((f) => `<button type="button" role="tab" data-floor="${Number(f)}" aria-selected="${f === currentFloor}" class="${f === currentFloor ? "active" : ""}">${f === 1 ? "Ground" : `Floor ${Number(f)}`}</button>`)
    .join("");
}

const HINT = "Point at or tap a room to see its size.";

function loadModel(data) {
  currentModel = normalizeToMeters(data);
  hoveredRoomId = null;
  hoveredPillarId = null;
  if (!currentModel.floors.includes(currentFloor)) currentFloor = currentModel.floors[0];
  el("metaSummary").textContent = `Plot ${fmtM(currentModel.pw)} × ${fmtM(currentModel.pl)} ${currentModel.sourceUnit}`;
  renderFloorPills();
  drawPlan();
  setStatus(HINT);
}

const STORE = "pyxelplot:design:v6";
const THEME_KEY = "pyxelplot:theme";
if (new URLSearchParams(location.search).has("embed")) document.body.classList.add("embed");

function applyTheme(theme) {
  const mode = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = mode;
  el("themeToggleBtn").textContent = mode === "dark" ? "Light mode" : "Dark mode";
}
window.applyTheme = applyTheme;
applyTheme(document.documentElement.dataset.theme);
el("themeToggleBtn").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  try { localStorage.setItem(THEME_KEY, document.documentElement.dataset.theme); } catch {}
});

window.addEventListener("storage", (e) => {
  if (e.key === STORE) fetchOutputJson();
  if (e.key === THEME_KEY && e.newValue) applyTheme(e.newValue);
});

async function fetchOutputJson() {
  try {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORE)); } catch {}
    if (saved) return loadModel(saved);
    const res = await fetch(`./output.json?t=${Date.now()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    loadModel(await res.json());
  } catch (err) {
    setStatus(`Could not load the plan. Reload the page to try again. (${err.message})`, "err");
  }
}

el("floorPills").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (!button) return;
  currentFloor = Number(button.dataset.floor);
  hoveredRoomId = null;
  hoveredPillarId = null;
  renderFloorPills();
  drawPlan();
  setStatus(HINT);
});

el("zoomInBtn").addEventListener("click", () => { zoom = Math.min(3, shownZoom * 1.25); applyZoom(); });
el("zoomOutBtn").addEventListener("click", () => { zoom = Math.max(0.3, shownZoom / 1.25); applyZoom(); });
el("zoomFitBtn").addEventListener("click", () => { zoom = 0; applyZoom(); });
new ResizeObserver(applyZoom).observe(el("canvasStage"));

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
    setStatus(`Downloaded pyxelplot_floor_${currentFloor}_2d.png`);
  }, "image/png");
});

function inspect(e) {
  if (!lastRender) return;
  const rect = e.target.getBoundingClientRect();
  const cx = (e.clientX - rect.left) * (lastRender.cssW / rect.width);
  const cy = (e.clientY - rect.top) * (lastRender.cssH / rect.height);
  const xM = (cx - lastRender.padLeft) / lastRender.scale;
  const yM = lastRender.pl - (cy - lastRender.padTop) / lastRender.scale;
  const u = currentModel.sourceUnit;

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
  if (newPId === hoveredPillarId && newRId === hoveredRoomId) return;
  hoveredPillarId = newPId;
  hoveredRoomId = newRId;
  drawPlan();
  if (pHit) setStatus(`Pillar ${pHit.id}: ${fmtM(pHit.width || pHit.size)} × ${fmtM(pHit.height || pHit.size)} ${u}. ${pHit.reason}`);
  else if (hit) setStatus(`${hit.label}: ${fmtM(hit.clearWidth)} × ${fmtM(hit.clearHeight)} ${u} inside the walls, ${fmtM(hit.clearArea, 1)} ${u}². Doors: ${hit.doors.length}, windows: ${hit.windows.length}.`);
  else setStatus(HINT);
}

el("planCanvas").addEventListener("mousemove", inspect);
el("planCanvas").addEventListener("click", inspect);

el("planCanvas").addEventListener("mouseleave", () => {
  if (hoveredRoomId === null && hoveredPillarId === null) return;
  hoveredRoomId = null;
  hoveredPillarId = null;
  drawPlan();
  setStatus(HINT);
});

fetchOutputJson();

// Follow the planner when its light or dark button is pressed.
addEventListener("storage", (e) => { if (e.key === THEME_KEY && e.newValue) applyTheme(e.newValue); });
