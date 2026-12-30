// A pencil draws each new design, then the finished plan fades in.
// It works on a layer above the plan canvas, so downloads are always the complete plan.
(() => {
  const DRAW_MS = 3200, FADE_MS = 500, SEEN = "pyxelplot:sketched";
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const plan = document.getElementById("planCanvas"), stage = document.getElementById("canvasStage");
  let job = null;

  const signature = () => {
    const s = JSON.stringify([currentModel.walls, currentModel.rooms.map((r) => [r.floor, r.label, r.x, r.y, r.width, r.height])]);
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return String(h);
  };
  const seen = () => { try { return JSON.parse(sessionStorage.getItem(SEEN)) || []; } catch { return []; } };
  const remember = (sig) => { try { sessionStorage.setItem(SEEN, JSON.stringify([...seen(), sig].slice(-30))); } catch {} };

  // Pencil strokes in drawing order: plot, outer walls, inner walls, stairs, doors, windows, pillars, names.
  function strokes() {
    const { padLeft, padTop, scale, pw, pl, floorRooms, floorPillars } = lastRender;
    const sx = (x) => padLeft + x * scale, sy = (y) => padTop + (pl - y) * scale;
    const box = (x, y, w, h) => [[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]];
    const list = [{ pts: box(padLeft, padTop, pw * scale, pl * scale), w: 1.2, dash: [7, 5] }];

    currentModel.walls.filter((w) => w.floor === currentFloor).sort((a, b) => b.t - a.t)
      .forEach((w) => list.push({ pts: [[sx(w.x1), sy(w.y1)], [sx(w.x2), sy(w.y2)]], w: Math.max(1.6, w.t * scale * 0.8) }));

    floorRooms.filter((r) => r.type === "staircase").forEach((r) => {
      for (let i = 1; i < 8; i++) {
        const y = sy(r.y + (r.height * i) / 8);
        list.push({ pts: [[sx(r.x), y], [sx(r.x + r.width), y]], w: 0.9 });
      }
    });

    floorRooms.forEach((r) => r.doors.forEach((d) => {
      if (d.x1 == null) return;
      const hx = sx(d.x1), hy = sy(d.y1), rad = Math.min(d.width * scale, r.width * scale * 0.72, r.height * scale * 0.72);
      const ox = hx + (d.nx ?? 0) * rad, oy = hy - (d.ny ?? 1) * rad;
      const from = Math.atan2(sy(d.y2) - hy, sx(d.x2) - hx);
      let turn = Math.atan2(oy - hy, ox - hx) - from;
      turn = Math.atan2(Math.sin(turn), Math.cos(turn));
      const arc = Array.from({ length: 13 }, (_, i) => [hx + rad * Math.cos(from + (turn * i) / 12), hy + rad * Math.sin(from + (turn * i) / 12)]);
      list.push({ pts: [[hx, hy], [ox, oy]], w: 1.4 }, { pts: arc.reverse(), w: 0.9 });
    }));

    floorRooms.forEach((r) => r.windows.forEach((w) => {
      if (w.x1 != null) list.push({ pts: [[sx(w.x1), sy(w.y1)], [sx(w.x2), sy(w.y2)]], w: 5, color: "#2563eb" });
    }));

    floorPillars.forEach((p) => {
      const w = Math.max(6, (p.width || p.size) * scale), h = Math.max(6, (p.height || p.size) * scale);
      list.push({ pts: box(sx(p.x) - w / 2, sy(p.y) - h / 2, w, h), w: 1.6 });
    });

    floorRooms.forEach((r) => {
      const big = r.rects?.length ? r.rects.reduce((a, b) => (b.width * b.height > a.width * a.height ? b : a)) : r;
      const x = r.label_point ? sx(r.label_point[0]) : sx(big.x + big.width / 2);
      const y = r.label_point ? sy(r.label_point[1]) : sy(big.y + big.height / 2);
      const half = Math.min(big.width * scale - 8, r.label.length * 5.5) / 2;
      list.push({ pts: [[x - half, y], [x + half, y]], text: r.label, at: [x, y] });
    });

    list.forEach((s) => {
      s.len = s.pts.slice(1).reduce((sum, p, i) => sum + Math.hypot(p[0] - s.pts[i][0], p[1] - s.pts[i][1]), 0);
      s.cost = s.len + 25; // short strokes still take a moment
    });
    return list;
  }

  // Draws the first `share` (0 to 1) of a stroke and returns where the pencil tip is.
  function ink(ctx, s, share) {
    let left = s.len * share, tip = s.pts[0];
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(...tip);
    for (let i = 1; i < s.pts.length && left > 0; i++) {
      const a = s.pts[i - 1], b = s.pts[i], d = Math.hypot(b[0] - a[0], b[1] - a[1]), k = d ? Math.min(1, left / d) : 1;
      tip = [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
      ctx.lineTo(...tip);
      left -= d;
    }
    if (s.text) {
      ctx.beginPath();
      ctx.rect(s.pts[0][0] - 20, s.at[1] - 12, tip[0] - s.pts[0][0] + 20, 24);
      ctx.clip();
      ctx.fillStyle = "#3f3f46";
      ctx.font = "600 10px Instrument Sans, sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(s.text, ...s.at);
    } else {
      ctx.strokeStyle = s.color || "#3f3f46";
      ctx.lineWidth = s.w;
      ctx.lineCap = "round";
      ctx.setLineDash(s.dash || []);
      ctx.stroke();
    }
    ctx.restore();
    return tip;
  }

  function pencil(ctx, [x, y], size) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(-Math.PI / 4);
    ctx.scale(size, size);
    ctx.shadowColor = "#0005"; ctx.shadowBlur = 8; ctx.shadowOffsetY = 6;
    const part = (color, points) => {
      ctx.fillStyle = color;
      ctx.beginPath();
      points.forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p)));
      ctx.fill();
    };
    part("#e8c39e", [[0, 0], [16, -7], [16, 7]]);
    part("#27272a", [[0, 0], [6, -2.6], [6, 2.6]]);
    part("#f5b301", [[16, -7], [66, -7], [66, 7], [16, 7]]);
    part("#a1a1aa", [[66, -7], [73, -7], [73, 7], [66, 7]]);
    part("#f07c8c", [[73, -7], [83, -7], [83, 7], [73, 7]]);
    ctx.restore();
  }

  function stop() {
    if (!job) return;
    cancelAnimationFrame(job.raf);
    job.watch.disconnect();
    job.layer.remove();
    job = null;
  }

  function start() {
    if (!currentModel || !lastRender || calm.matches) return;
    const sig = signature();
    if (job?.sig === sig) return; // the same design was loaded twice
    stop();
    if (seen().includes(sig)) return;
    remember(sig);

    const layer = document.createElement("canvas"), paper = document.createElement("canvas");
    layer.width = paper.width = plan.width;
    layer.height = paper.height = plan.height;
    layer.title = "Tap to skip";
    layer.setAttribute("aria-hidden", "true");
    layer.style.cssText = `position:absolute;margin:0;cursor:pointer;transition:opacity ${FADE_MS}ms`;
    stage.style.position = "relative";
    stage.append(layer);
    layer.onclick = stop;

    const ctx = layer.getContext("2d"), pen = paper.getContext("2d"), dpr = plan.width / lastRender.cssW;
    pen.fillStyle = "#fff";
    pen.fillRect(0, 0, paper.width, paper.height);
    pen.setTransform(dpr, 0, 0, dpr, 0, 0);
    const list = strokes(), total = list.reduce((sum, s) => sum + s.cost, 0), floor = currentFloor;
    let done = 0, spent = 0, began = null, visible = false;

    const place = () => Object.assign(layer.style, {
      left: `${plan.offsetLeft}px`, top: `${plan.offsetTop}px`, width: plan.style.width, height: plan.style.height,
    });
    const frame = (now) => {
      if (currentFloor !== floor) return stop();
      place();
      // The clock starts only once the plan is on screen.
      if (visible) began ??= now;
      const goal = began === null ? 0 : Math.min(1, (now - began) / DRAW_MS) * total;
      while (done < list.length && spent + list[done].cost <= goal) { ink(pen, list[done], 1); spent += list[done].cost; done++; }
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.drawImage(paper, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (done < list.length) {
        const tip = ink(ctx, list[done], Math.min(1, (goal - spent) / list[done].len || 0));
        pencil(ctx, tip, 1);
        job.raf = requestAnimationFrame(frame);
      } else {
        layer.style.opacity = "0";
        layer.style.pointerEvents = "none";
        const finished = job;
        setTimeout(() => job === finished && stop(), FADE_MS);
      }
    };
    const watch = new IntersectionObserver(([e]) => (visible = e.isIntersecting));
    watch.observe(plan);
    job = { sig, layer, watch, raf: 0 };
    place();
    ctx.drawImage(paper, 0, 0);
    job.raf = requestAnimationFrame(frame);
  }

  const load = loadModel;
  loadModel = (data) => { load(data); start(); };
  start();
})();
