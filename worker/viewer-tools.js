async function startSceneViewer(
  createViewer,
  settings,
  options,
  cameras,
  sceneKey,
  assetName,
) {
  try {
    const viewer = await createViewer({
      ...options,
      container: document.body,
      settings: { ...settings, cameras },
      noanim: true,
    });
    const requested = new URLSearchParams(location.search).get("quality");
    if (["high", "performance"].includes(requested)) {
      viewer.state.quality = requested;
    }
    await attachSceneTools(viewer, sceneKey, assetName);
  } catch {
    window.SceneReady?.postMessage("failed");
    const error = document.createElement("p");
    error.setAttribute("role", "alert");
    error.style.cssText =
      "position:fixed;inset:auto 16px 50%;margin:0;padding:20px;border-radius:20px;background:#1d2420;color:#e1e3df;font:16px/1.5 system-ui,sans-serif;text-align:center;z-index:100";
    error.textContent =
      "场景无法渲染。请用支持 WebGL 2 的浏览器打开，或更新系统 WebView。";
    document.body.append(error);
  }
}

// Embedded into the version-locked SuperSplat standalone viewer by pipeline.py.
//
// Spatial tools: measure a path across the surface, pin notes, box a region for
// export and take a snapshot with the overlay burned in. Taps pick the splat
// surface without moving the camera. Inside the app the native chrome drives
// `window.mgs` and listens on the ToolEvent channel; standalone pages get a
// compact glass toolbar instead.
async function attachSceneTools(viewer, sceneKey, assetName) {
  // The app lifts its loading cover once the scene has actually drawn.
  const ready = () => window.SceneReady?.postMessage("ready");
  let firstFrameMs = viewer.state.loaded ? performance.now() : null;
  if (firstFrameMs) ready();
  viewer.events.once("firstFrame", () => {
    firstFrameMs = performance.now();
    ready();
  });
  const host = window.ToolEvent;
  const emit = (message) => host?.postMessage(JSON.stringify(message));

  // Set by the standalone toolbar; the app renders state from ToolEvent.
  let renderBar = null;
  let setStatus = null;
  let picker = null;
  viewer.events.on("picker:ready", (p) => (picker = p));
  let mode = "view";
  // In a tool mode a tap places a point instead of refocusing the camera.
  const fire = viewer.events.fire.bind(viewer.events);
  viewer.events.fire = (name, ...args) => {
    const tap = name === "mobileTap" || name === "pick" ||
      name === "orbitTarget:set" ||
      (name === "inputEvent" && args[0] === "dblclick");
    return mode !== "view" && tap ? undefined : fire(name, ...args);
  };

  const style = document.createElement("style");
  style.textContent = `
    .mgs-overlay{position:fixed;inset:0;width:100%;height:100%;z-index:5;pointer-events:none;overflow:visible;font:600 13px system-ui,sans-serif}
    .mgs-overlay .pill{fill:rgb(20 26 23/.74);stroke:rgb(255 255 255/.16)}
    .mgs-overlay text{fill:#eef7f1;font-variant-numeric:tabular-nums}
    .mgs-pulse{animation:mgs-pulse 1.6s cubic-bezier(.2,0,0,1) infinite;transform-box:fill-box;transform-origin:center}
    @keyframes mgs-pulse{0%{opacity:.7;transform:scale(1)}100%{opacity:0;transform:scale(2.6)}}
    .mgs-ripple{animation:mgs-ripple .55s cubic-bezier(.05,.7,.1,1) forwards;transform-box:fill-box;transform-origin:center}
    @keyframes mgs-ripple{0%{opacity:.9;transform:scale(.3)}100%{opacity:0;transform:scale(1.8)}}
    .mgs-bar{position:fixed;inset-inline-start:max(12px,env(safe-area-inset-left));top:max(12px,env(safe-area-inset-top));z-index:10;display:grid;gap:10px;width:min(400px,calc(100vw - 24px));padding:10px;box-sizing:border-box;border-radius:28px;background:linear-gradient(135deg,rgb(40 48 44/.66),rgb(24 29 27/.56));backdrop-filter:blur(24px) saturate(1.6);-webkit-backdrop-filter:blur(24px) saturate(1.6);color:#e1e3df;font:14px/1.45 system-ui,sans-serif;-webkit-font-smoothing:antialiased;box-shadow:inset 0 1px 0 rgb(255 255 255/.2),inset 0 0 0 1px rgb(255 255 255/.08),0 12px 32px -8px rgb(0 0 0/.45)}
    .mgs-modes{display:grid;grid-auto-flow:column;grid-auto-columns:1fr;gap:4px;padding:4px;border-radius:999px;background:rgb(0 0 0/.24)}
    .mgs-bar button{min-height:40px;padding:0 14px;border:0;border-radius:999px;background:rgb(255 255 255/.1);color:inherit;font:500 14px system-ui,sans-serif;cursor:pointer;transition:background-color .15s,color .15s,transform .1s}
    .mgs-modes button{background:transparent}
    .mgs-bar button:hover{background:rgb(255 255 255/.16)}
    .mgs-bar button:active{transform:scale(.96)}
    .mgs-bar button[aria-pressed=true],.mgs-bar button.mgs-primary{background:#9bd4b3;color:#00382a}
    .mgs-bar button:disabled{opacity:.38;cursor:default;transform:none}
    .mgs-bar button:focus-visible,.mgs-bar input:focus-visible{outline:2px solid #9bd4b3;outline-offset:2px}
    .mgs-status{margin:0 8px;color:#cfd8d2;font-variant-numeric:tabular-nums;text-wrap:pretty}
    .mgs-actions{display:flex;flex-wrap:wrap;gap:8px}
    .mgs-actions input{flex:1;min-width:120px;min-height:40px;padding:0 14px;border:1px solid rgb(255 255 255/.24);border-radius:999px;background:rgb(255 255 255/.06);color:inherit;font:16px system-ui,sans-serif}
    @media (prefers-reduced-motion:reduce){.mgs-pulse,.mgs-ripple{animation:none}.mgs-bar *{transition:none!important}}
  `;
  document.head.append(style);
  const svgNs = "http://www.w3.org/2000/svg";
  const overlay = document.createElementNS(svgNs, "svg");
  overlay.setAttribute("class", "mgs-overlay");
  overlay.setAttribute("aria-hidden", "true");
  const layer = document.createElementNS(svgNs, "g");
  const ripples = document.createElementNS(svgNs, "g");
  overlay.append(layer, ripples);
  document.body.append(overlay);

  const splat = () => viewer.app.root.findComponent("gsplat");
  const camera = () => viewer.app.root.findComponent("camera");
  const toLocal = (p) =>
    splat().entity.getWorldTransform().clone().invert().transformPoint(p);
  const toWorld = (p) => splat().entity.getWorldTransform().transformPoint(p);

  // Measurement path, pinned notes, crop corners; all in world space.
  let path = [];
  let notes = [];
  let pending = null;
  let corners = [];
  const scaleKey = `mobilegs-scale-${sceneKey}`;
  const notesKey = `mobilegs-marks-${sceneKey}`;
  let scale = null;
  try {
    scale = Number(localStorage.getItem(scaleKey)) || null;
  } catch { /* Some offline viewers disable browser storage. */ }
  try {
    const data = window.Annotations
      ? await (await fetch("/notes.json")).json()
      : JSON.parse(localStorage.getItem(notesKey) || "[]");
    if (Array.isArray(data)) notes = data.slice(0, 100);
  } catch { /* Missing notes start an empty list. */ }

  const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  const segments = () => path.slice(1).map((p, i) => distance(path[i], p));
  // Real units once calibrated; otherwise the reconstruction's arbitrary scale.
  function length(units) {
    if (!scale) return `${units.toFixed(units < 1 ? 3 : 2)} 单位`;
    const m = units * scale;
    if (m < 0.01) return `${(m * 1000).toFixed(1)} mm`;
    if (m < 1) return `${(m * 100).toFixed(1)} cm`;
    return `${m.toFixed(2)} m`;
  }
  function box() {
    if (corners.length !== 2) return null;
    const [a, b] = corners.map((c) => toLocal(c.position));
    const min = [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.min(a.z, b.z)];
    const max = [Math.max(a.x, b.x), Math.max(a.y, b.y), Math.max(a.z, b.z)];
    // Two surface taps make a flat box; give it depth from its longest side.
    const span = Math.max(...max.map((v, i) => v - min[i]));
    for (let i = 0; i < 3; i++) {
      const grow = Math.max(0, span / 2 - (max[i] - min[i])) / 2;
      min[i] -= grow;
      max[i] += grow;
    }
    return { min, max };
  }

  function state() {
    const parts = segments();
    const total = parts.reduce((a, b) => a + b, 0);
    return {
      type: "state",
      mode,
      points: path.length,
      segments: parts.length,
      total: path.length > 1 ? length(total) : null,
      last: parts.length ? length(parts[parts.length - 1]) : null,
      calibrated: !!scale,
      notes: notes.length,
      pending: !!pending,
      corners: corners.length,
    };
  }
  function changed() {
    const s = state();
    emit(s);
    renderBar?.(s);
  }
  function persistNotes() {
    const text = JSON.stringify(notes);
    if (window.Annotations) window.Annotations.postMessage(text);
    else {
      try {
        localStorage.setItem(notesKey, text);
      } catch { /* Storage may be unavailable for file:// viewers. */ }
    }
  }

  function ripple(x, y, hit) {
    const ring = document.createElementNS(svgNs, "circle");
    ring.setAttribute("cx", x);
    ring.setAttribute("cy", y);
    ring.setAttribute("r", 22);
    ring.setAttribute("fill", "none");
    ring.setAttribute("stroke", hit ? "#9bd4b3" : "#ffb4ab");
    ring.setAttribute("stroke-width", 3);
    ring.setAttribute("class", "mgs-ripple");
    ripples.append(ring);
    setTimeout(() => ring.remove(), 600);
  }

  async function place(x, y) {
    const canvas = viewer.app.graphicsDevice.canvas;
    const rect = canvas.getBoundingClientRect();
    const hit = picker && splat()
      ? await picker.pickSurface(
        (x - rect.left) / rect.width,
        (y - rect.top) / rect.height,
      )
      : null;
    ripple(x, y, !!hit);
    if (!hit) {
      emit({ type: "miss" });
      setStatus?.("没有点到模型表面，换个位置再试。");
      return;
    }
    const p = hit.position;
    const world = [p.x, p.y, p.z];
    if (mode === "measure") path.push(world);
    if (mode === "note") pending = world;
    if (mode === "crop") {
      corners = [...corners.slice(corners.length === 2 ? 2 : 0), {
        position: p.clone(),
      }];
    }
    emit({ type: "placed", mode });
    changed();
  }

  // A tap is one finger, barely moving, released quickly.
  const touches = new Map();
  let multi = false;
  document.addEventListener("pointerdown", (e) => {
    if (e.target !== viewer.app.graphicsDevice.canvas) return;
    touches.set(e.pointerId, { x: e.clientX, y: e.clientY, t: e.timeStamp });
    multi = touches.size > 1 || (multi && touches.size > 0);
  }, true);
  document.addEventListener("pointerup", (e) => {
    const start = touches.get(e.pointerId);
    touches.delete(e.pointerId);
    if (!start || mode === "view") return;
    const still = Math.hypot(e.clientX - start.x, e.clientY - start.y) < 10;
    if (!multi && still && e.timeStamp - start.t < 400) {
      place(e.clientX, e.clientY);
    }
    if (touches.size === 0) multi = false;
  }, true);
  document.addEventListener("pointercancel", (e) => {
    touches.delete(e.pointerId);
    if (touches.size === 0) multi = false;
  }, true);

  const escape = (t) =>
    String(t).replace(/[&<>"]/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]
    );
  function label(x, y, text, accent = false) {
    const width = [...text].reduce(
      (w, ch) => w + (ch.charCodeAt(0) > 255 ? 13 : 7.4),
      20,
    );
    return `<g transform="translate(${x},${y})"><rect class="pill" x="${
      -width / 2
    }" y="-13" width="${width}" height="26" rx="13"${
      accent ? ' style="fill:#9bd4b3;stroke:none"' : ""
    }/><text text-anchor="middle" dy="4.5"${
      accent ? ' style="fill:#00382a"' : ""
    }>${escape(text)}</text></g>`;
  }
  // Projects a world point; null when behind the camera.
  function project(cam, world) {
    const v = cam.entity.getPosition().clone().set(...world);
    const p = cam.worldToScreen(v);
    return p.z > 0 ? [p.x, p.y] : null;
  }
  function draw() {
    const cam = camera();
    if (!cam || !splat()) return;
    let out = "";
    const dots = path.map((w) => project(cam, w));
    for (let i = 1; i < dots.length; i++) {
      const [a, b] = [dots[i - 1], dots[i]];
      if (!a || !b) continue;
      out +=
        `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="rgb(0 0 0/.35)" stroke-width="6" stroke-linecap="round"/>` +
        `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="#9bd4b3" stroke-width="3" stroke-linecap="round"/>`;
    }
    dots.forEach((d, i) => {
      if (!d) return;
      const last = i === dots.length - 1;
      if (last && mode === "measure") {
        out +=
          `<circle class="mgs-pulse" cx="${d[0]}" cy="${d[1]}" r="9" fill="#9bd4b3"/>`;
      }
      out +=
        `<circle cx="${d[0]}" cy="${d[1]}" r="6" fill="#00382a" stroke="#eef7f1" stroke-width="2.5"/>`;
    });
    const parts = segments();
    for (let i = 1; i < dots.length; i++) {
      const [a, b] = [dots[i - 1], dots[i]];
      if (a && b) {
        out += label((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 20, length(parts[i - 1]));
      }
    }
    const region = box();
    if (region) {
      const { min, max } = region;
      const vertex = (i) => {
        const v = cam.entity.getPosition().clone().set(
          i & 1 ? max[0] : min[0],
          i & 2 ? max[1] : min[1],
          i & 4 ? max[2] : min[2],
        );
        const w = toWorld(v);
        return project(cam, [w.x, w.y, w.z]);
      };
      const v = [...Array(8).keys()].map(vertex);
      const edges = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
      for (const [i, j] of edges) {
        if (!v[i] || !v[j]) continue;
        out +=
          `<line x1="${v[i][0]}" y1="${v[i][1]}" x2="${v[j][0]}" y2="${v[j][1]}" stroke="#ffdcbe" stroke-width="2" stroke-dasharray="6 5" stroke-linecap="round"/>`;
      }
    }
    for (const c of corners) {
      const d = project(cam, [c.position.x, c.position.y, c.position.z]);
      if (d) {
        out +=
          `<rect x="${d[0] - 6}" y="${d[1] - 6}" width="12" height="12" rx="3" fill="#ffdcbe" stroke="#2c1600" stroke-width="2"/>`;
      }
    }
    for (const note of [...notes, ...(pending ? [{ world: pending, label: "新标注" }] : [])]) {
      const d = project(cam, note.world);
      if (!d) continue;
      const fresh = note.world === pending;
      out +=
        `<line x1="${d[0]}" y1="${d[1]}" x2="${d[0]}" y2="${d[1] - 26}" stroke="#eef7f1" stroke-width="2"/>` +
        `<circle cx="${d[0]}" cy="${d[1]}" r="5" fill="${fresh ? "#9bd4b3" : "#eef7f1"}" stroke="rgb(0 0 0/.4)" stroke-width="1.5"/>` +
        label(d[0], d[1] - 40, note.label, fresh);
    }
    layer.innerHTML = out;
  }
  viewer.app.on("frameend", draw);

  async function snapshot() {
    const canvas = viewer.app.graphicsDevice.canvas;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    const width = Math.round(canvas.clientWidth * ratio);
    const height = Math.round(canvas.clientHeight * ratio);
    draw();
    const frame = await viewer.captureFrame({ width, height });
    const bytes = Uint8ClampedArray.from(atob(frame.data), (c) => c.charCodeAt(0));
    const out = document.createElement("canvas");
    out.width = frame.width;
    out.height = frame.height;
    const g = out.getContext("2d");
    g.putImageData(new ImageData(bytes, frame.width, frame.height), 0, 0);
    const svg = overlay.cloneNode(true);
    svg.querySelector("g:last-child")?.remove();
    svg.setAttribute("xmlns", svgNs);
    svg.setAttribute("width", canvas.clientWidth);
    svg.setAttribute("height", canvas.clientHeight);
    svg.setAttribute("style", "font:600 13px system-ui,sans-serif");
    svg.insertAdjacentHTML(
      "afterbegin",
      `<style>.pill{fill:rgb(20 26 23/.74);stroke:rgb(255 255 255/.16)}text{fill:#eef7f1}.mgs-pulse{display:none}</style>`,
    );
    const url = URL.createObjectURL(
      new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml" }),
    );
    try {
      const image = new Image();
      image.src = url;
      await image.decode();
      g.drawImage(image, 0, 0, out.width, out.height);
    } finally {
      URL.revokeObjectURL(url);
    }
    return out.toDataURL("image/jpeg", 0.92);
  }

  async function benchmark() {
    if (!viewer.state.loaded) throw new Error("loading");
    const frames = [];
    try {
      for (let i = 0; i <= 120; i++) {
        await viewer.seek(viewer.state.animationDuration * i / 120);
        await new Promise((resolve) => viewer.app.once("frameend", resolve));
        frames.push(performance.now());
      }
    } finally {
      viewer.resetCamera();
    }
    const durations = frames.slice(1).map((t, i) => t - frames[i])
      .sort((a, b) => a - b);
    const canvas = viewer.app.graphicsDevice.canvas;
    return {
      scene: sceneKey,
      frames: 120,
      first_viewer_frame_ms: firstFrameMs,
      avg_fps: 120000 / (frames[120] - frames[0]),
      p95_frame_ms: durations[113],
      width: canvas.width,
      height: canvas.height,
      quality: viewer.state.quality,
      asset: assetName,
    };
  }

  window.mgs = {
    setMode(next) {
      mode = ["view", "measure", "note", "crop"].includes(next) ? next : "view";
      pending = null;
      changed();
    },
    undo() {
      if (mode === "measure") path.pop();
      if (mode === "note") {
        if (pending) pending = null;
        else {
          notes.pop();
          persistNotes();
        }
      }
      if (mode === "crop") corners.pop();
      changed();
    },
    clear() {
      if (mode === "measure") path = [];
      if (mode === "crop") corners = [];
      if (mode === "note") pending = null;
      changed();
    },
    addNote(text) {
      const name = String(text).trim().slice(0, 60);
      if (!pending || !name || notes.length >= 100) return false;
      notes.push({ world: pending, label: name });
      pending = null;
      persistNotes();
      changed();
      return true;
    },
    setScale(value) {
      scale = value > 0 && Number.isFinite(value) ? value : null;
      changed();
    },
    // Tells the page the last segment's real length; returns metres per unit.
    calibrate(meters) {
      const parts = segments();
      if (!parts.length || !(meters > 0)) return null;
      scale = meters / parts[parts.length - 1];
      try {
        localStorage.setItem(scaleKey, String(scale));
      } catch { /* The host app keeps its own copy. */ }
      changed();
      return scale;
    },
    crop(invert) {
      const region = box();
      if (!region || !window.CropExport) return false;
      window.CropExport.postMessage(
        JSON.stringify({ first: region.min, second: region.max, invert }),
      );
      return true;
    },
    snapshot,
    benchmark,
    reset: () => viewer.resetCamera(),
    state,
  };
  window.mgsResetView = window.mgs.reset;
  changed();

  // Standalone pages carry their own toolbar; the app draws native chrome.
  if (host) return;
  const bar = document.createElement("div");
  bar.className = "mgs-bar";
  bar.setAttribute("role", "toolbar");
  bar.setAttribute("aria-label", "空间工具");
  const modes = document.createElement("div");
  modes.className = "mgs-modes";
  const status = document.createElement("output");
  status.className = "mgs-status";
  status.setAttribute("aria-live", "polite");
  const actions = document.createElement("div");
  actions.className = "mgs-actions";
  bar.append(modes, status, actions);
  document.body.append(bar);
  const modeButtons = [["view", "查看"], ["measure", "测量"], ["note", "标注"]].map(
    ([key, title]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = title;
      b.onclick = () => window.mgs.setMode(key);
      modes.append(b);
      return [key, b];
    },
  );
  function button(title, fn, primary = false) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = title;
    if (primary) b.className = "mgs-primary";
    b.onclick = fn;
    actions.append(b);
    return b;
  }
  setStatus = (text) => (status.textContent = text);
  let report = null;
  renderBar = (s) => {
    for (const [key, b] of modeButtons) b.setAttribute("aria-pressed", key === s.mode);
    actions.replaceChildren();
    if (s.mode === "view") {
      setStatus(report
        ? `${report.avg_fps.toFixed(1)} FPS · p95 ${report.p95_frame_ms.toFixed(1)} ms`
        : "拖动旋转，双指缩放，双击对焦。");
      button("回到初始视角", () => viewer.resetCamera());
      button("截图", async () => {
        const link = document.createElement("a");
        link.href = await snapshot();
        link.download = `${sceneKey}.jpg`;
        link.click();
      });
      const run = button("测评 120 帧", async () => {
        run.disabled = true;
        setStatus("正在沿固定路径采样 120 帧…");
        try {
          report = await benchmark();
          const link = document.createElement("a");
          link.href = URL.createObjectURL(
            new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
          );
          link.download = "viewer-metrics.json";
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        } catch {
          setStatus("采样没有完成，请等场景加载完再试。");
          return;
        } finally {
          run.disabled = false;
        }
        renderBar(state());
      });
    } else if (s.mode === "measure") {
      setStatus(s.points === 0
        ? "轻点模型表面放下第一个点。"
        : s.points === 1
        ? "再点一处，测量两点距离。"
        : `${s.segments} 段，共 ${s.total}${s.calibrated ? "" : "（校准后显示真实尺寸）"}`);
      button("撤销", () => window.mgs.undo()).disabled = !s.points;
      button("清除", () => window.mgs.clear()).disabled = !s.points;
      button("校准最后一段", () => {
        const cm = Number(prompt("最后一段的实际长度（厘米）"));
        if (cm > 0) window.mgs.calibrate(cm / 100);
      }).disabled = !s.segments;
    } else if (s.mode === "note") {
      setStatus(s.pending ? "给这个位置起个名字。" : `轻点模型表面放置标注 · 已有 ${s.notes} 条`);
      if (s.pending) {
        const field = document.createElement("input");
        field.maxLength = 60;
        field.placeholder = "例如：把手";
        field.setAttribute("aria-label", "标注名称");
        actions.append(field);
        const add = () => window.mgs.addNote(field.value);
        field.onkeydown = (e) => e.key === "Enter" && add();
        button("添加", add, true);
        field.focus();
      }
      button("撤销", () => window.mgs.undo()).disabled = !s.pending && !s.notes;
    }
  };
  const gl = viewer.app.graphicsDevice.gl;
  const debug = gl?.getExtension("WEBGL_debug_renderer_info");
  renderBar(state());
  if (
    debug &&
    /Android Emulator.*SwiftShader/i.test(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL))
  ) {
    setStatus("这个模拟器使用软件渲染，可能只显示黑屏。请在模拟器设置里改用宿主机 GPU。");
  }
}
