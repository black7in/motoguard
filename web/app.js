// MotoGuard AI - panel web
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const api = async (url, opt = {}) => {
  const r = await fetch(url, opt);
  if (r.status === 401 && url !== "/api/login") { setSession({ user: null }); openLogin(); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const jpost = (url, body, method = "POST") => api(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const LIGHT = { red: ["ROJO", "#ef4444"], yellow: ["AMARILLO", "#f59e0b"], green: ["VERDE", "#2fbf71"], unknown: ["—", "#94a3b8"] };
const CLS = { person: "peatón", car: "auto", motorcycle: "moto", bus: "bus", truck: "camión", bicycle: "bici" };
let STATUS = { vlm: false };
let VIDEOS = [];
let ME = { user: null };   // sin sesión = visitante (solo consulta)

// --------------------------------------------------------------- sesión
function setSession(me) {
  ME = me || { user: null };
  document.body.classList.toggle("admin", !!ME.user);
  $("#session").innerHTML = ME.user
    ? `<span>Operador: <b>${esc(ME.user)}</b></span><button id="logoutBtn" class="ghost">Cerrar sesión</button>`
    : `<span>Visitante</span><button id="loginBtn" class="ghost">Iniciar sesión</button>`;
  if ($("#loginBtn")) $("#loginBtn").onclick = openLogin;
  if ($("#logoutBtn")) $("#logoutBtn").onclick = async () => { await jpost("/api/logout", {}); setSession({ user: null }); reloadTab(); };
}
function openLogin() {
  if ($("#loginDlg").open) return;
  $("#loginErr").textContent = "";
  $("#loginForm").reset();
  $("#loginDlg").showModal();
}
$("#loginGo").onclick = async e => {
  e.preventDefault();
  const fd = new FormData($("#loginForm"));
  try {
    const me = await jpost("/api/login", { username: fd.get("username"), password: fd.get("password") });
    $("#loginDlg").close();
    setSession(me);
    if (me.default_password) alert("Está usando la contraseña por defecto. Cámbiela con:\n.venv\\Scripts\\python -m motoguard.cli user " + me.user);
    reloadTab();
  } catch (err) { $("#loginErr").textContent = err.message; }
};
const reloadTab = () => showTab(($("#tabs button.on") || {}).dataset?.tab || "mapa");

// ------------------------------------------------------------------ tabs
$$("#tabs button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  $$("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  $$(".tab").forEach(s => s.classList.toggle("on", s.id === "tab-" + t));
  ({ mapa: loadMap, video: loadVideoTab, casos: loadCases, escena: loadScene, reglas: loadRules, informe: loadReport }[t])();
}

async function refreshBadge() {
  const s = await api("/api/stats");
  $("#pendBadge").textContent = s.by_status.pendiente || "";
  return s;
}

// ------------------------------------------------------------------ mapa
let map, heat, markers = [];
// leaflet.heat falla si redibuja con el mapa oculto (pestaña inactiva): se omite ese redibujado
if (window.L && L.HeatLayer) {
  const _redraw = L.HeatLayer.prototype._redraw;
  L.HeatLayer.prototype._redraw = function () {
    if (!this._map || !this._canvas || !this._canvas.width || !this._map.getSize().x) { this._frame = null; return; }
    return _redraw.call(this);
  };
}
async function loadMap() {
  const [s, ints] = await Promise.all([refreshBadge(), api("/api/intersections")]);
  const inf = s.by_rule.filter(r => r.kind === "infraccion").reduce((a, r) => a + r.n, 0);
  const con = s.by_rule.filter(r => r.kind === "conducta").reduce((a, r) => a + r.n, 0);
  $("#kpis").innerHTML = [
    ["Motocicletas analizadas", s.motos_analizadas],
    ["Infracciones detectadas", inf],
    ["Conductas peligrosas", con],
    ["Confirmadas por agente", s.by_status.confirmado || 0],
    ["Pendientes de validar", s.by_status.pendiente || 0],
  ].map(([l, v]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("");
  const max = Math.max(1, ...s.by_rule.map(r => r.n));
  $("#byRule").innerHTML = s.by_rule.map(r => `<div class="bar"><span class="lbl">${esc(r.rule_name)}</span>
    <span class="trk"><span class="fil ${r.kind}" style="width:${100 * r.n / max}%;display:block"></span></span><span class="n">${r.n}</span></div>`).join("")
    || `<p class="muted">Aún no hay hallazgos. Procese un video.</p>`;
  $("#intList").innerHTML = s.by_intersection.map(i => `<div class="item" data-lat="${i.lat}" data-lon="${i.lon}">
    <div class="t">${esc(i.name)}</div><span class="tag infraccion">${i.infracciones || 0} infracciones</span>
    <span class="tag conducta">${i.conductas || 0} conductas</span><span class="tag confirmado">${i.confirmadas || 0} confirmadas</span></div>`).join("");
  $$("#intList .item").forEach(el => el.onclick = () => map.setView([+el.dataset.lat, +el.dataset.lon], 18));

  if (!map) {
    map = L.map("map").setView([-17.7845, -63.1825], 16);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap", maxZoom: 19, className: "dark-tiles" }).addTo(map);
  }
  map.invalidateSize();
  markers.forEach(m => m.remove());
  if (heat) heat.remove();
  const pts = [];
  s.by_intersection.forEach(i => {
    const n = (i.infracciones || 0) + (i.conductas || 0);
    if (n) pts.push([i.lat, i.lon, n]);
    const it = ints.find(x => x.id === i.id) || {};
    const m = L.circleMarker([i.lat, i.lon], { radius: 9 + Math.min(18, n), color: n ? "#ef4444" : "#2fbf71", weight: 2, fillOpacity: .35 })
      .addTo(map).bindPopup(`<b>${esc(i.name)}</b><br>${i.infracciones || 0} infracciones · ${i.conductas || 0} conductas peligrosas<br>
        ${(it.by_rule || []).map(r => `${esc(r.rule_name)}: ${r.n}`).join("<br>")}
        <br><small>${(it.videos || []).length} video(s)</small>`);
    markers.push(m);
  });
  if (pts.length && L.heatLayer) {
    const mx = Math.max(...pts.map(p => p[2]));
    setTimeout(() => {   // el mapa de calor necesita que el contenedor ya tenga tamaño
      map.invalidateSize();
      if (map.getSize().x > 0) heat = L.heatLayer(pts.map(p => [p[0], p[1], p[2] / mx]), { radius: 45, blur: 30, maxZoom: 17 }).addTo(map);
    }, 80);
  }
}

// ------------------------------------------------------------- video tab
let OV = null, SCENE = null;
const vid = $("#vid"), ov = $("#ov"), octx = ov.getContext("2d");

async function loadVideos() {
  VIDEOS = (await api("/api/videos")).sort((a, b) => (b.n_motos || 0) - (a.n_motos || 0));
  const opts = VIDEOS.map(v => `<option value="${v.id}">${esc(v.name || v.id)} — ${esc(v.intersection_name || "")}</option>`).join("");
  for (const sel of [$("#videoSel"), $("#sceneVideo")]) {
    const cur = sel.value;
    sel.innerHTML = opts;
    if (cur && VIDEOS.some(v => v.id === cur)) sel.value = cur;
  }
}

async function loadVideoTab() {
  await loadVideos();
  if ($("#videoSel").value) openVideo($("#videoSel").value);
}
$("#videoSel").onchange = e => openVideo(e.target.value);

async function openVideo(id, seek) {
  try {
    [OV, SCENE] = await Promise.all([api(`/api/videos/${id}/overlay`), api(`/api/scene/${id}`)]);
  } catch (e) { OV = null; $("#vidFindings").innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  const src = `/data/videos/web/${id}.mp4`;
  if (!vid.src.endsWith(src)) vid.src = src;
  if (seek != null) vid.addEventListener("loadedmetadata", () => vid.currentTime = seek, { once: true });
  const motos = Object.values(OV.tracks).filter(t => t.cls === "motorcycle");
  const fs = [];
  Object.entries(OV.tracks).forEach(([tid, t]) => t.findings.forEach(f => fs.push({ ...f, tid })));
  fs.sort((a, b) => a.t - b.t);
  $("#vidStats").textContent = `${motos.length} motocicletas seguidas · ${Object.keys(OV.tracks).length} usuarios de la vía · ${fs.length} hallazgos`;
  $("#vidFindings").innerHTML = fs.map(f => `<div class="item" data-t="${f.t}">
      <span class="tag ${f.kind}">${f.kind === "infraccion" ? "Infracción" : "Conducta"}</span>
      <span class="t">${esc(f.name)}</span><div class="muted small">Moto #${f.tid} · t = ${f.t.toFixed(1)} s</div></div>`).join("")
    || `<p class="muted">Sin hallazgos con la escena y reglas actuales.</p>`;
  $$("#vidFindings .item").forEach(el => el.onclick = () => { vid.currentTime = Math.max(0, +el.dataset.t - 1.5); vid.play(); });
}

function trackIndexAt(t, f) {
  const fr = t.f;
  if (f < fr[0] || f > fr[fr.length - 1] + OV.step) return -1;
  let lo = 0, hi = fr.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (fr[m] <= f) lo = m; else hi = m - 1; }
  return f - fr[lo] <= OV.step * 3 ? lo : -1;
}

function drawScene(ctx, W, H, scene, alpha = 1) {
  if (!scene) return;
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.lineWidth = 3;
  const poly = (p, stroke, fill) => {
    ctx.beginPath(); p.forEach(([x, y], i) => i ? ctx.lineTo(x * W, y * H) : ctx.moveTo(x * W, y * H)); ctx.closePath();
    ctx.fillStyle = fill; ctx.fill(); ctx.strokeStyle = stroke; ctx.stroke();
  };
  (scene.crosswalks || []).forEach(z => poly(z.poly || z, "#e5e7eb", "rgba(229,231,235,.18)"));
  (scene.sidewalks || []).forEach(z => poly(z.poly || z, "#a78bfa", "rgba(167,139,250,.18)"));
  (scene.stop_lines || []).forEach(l => {
    ctx.strokeStyle = "#f5b301"; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.moveTo(l.p1[0] * W, l.p1[1] * H); ctx.lineTo(l.p2[0] * W, l.p2[1] * H); ctx.stroke();
    if (l.dir) {
      const mx = (l.p1[0] + l.p2[0]) / 2 * W, my = (l.p1[1] + l.p2[1]) / 2 * H;
      const n = Math.hypot(l.dir[0] * W, l.dir[1] * H) || 1, dx = l.dir[0] * W / n * 30, dy = l.dir[1] * H / n * 30;
      ctx.beginPath(); ctx.moveTo(mx, my); ctx.lineTo(mx + dx, my + dy); ctx.stroke();
      ctx.beginPath(); ctx.arc(mx + dx, my + dy, 5, 0, 7); ctx.fillStyle = "#f5b301"; ctx.fill();
    }
  });
  const roi = scene.light && scene.light.roi;
  if (roi && scene.light.mode === "roi") { ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 2; ctx.strokeRect(roi[0] * W, roi[1] * H, (roi[2] - roi[0]) * W, (roi[3] - roi[1]) * H); }
  ctx.restore();
}

function render() {
  requestAnimationFrame(render);
  if (!OV || !$("#tab-video").classList.contains("on")) return;
  const r = vid.getBoundingClientRect();
  const ch = r.height - 0;
  if (ov.width !== Math.round(r.width) || ov.height !== Math.round(ch)) { ov.width = Math.round(r.width); ov.height = Math.round(ch); }
  // el área de imagen del video (sin la barra de controles cuando se superpone)
  const W = ov.width, H = W * OV.height / OV.width;
  const sx = W / OV.width, sy = H / OV.height;
  octx.clearRect(0, 0, ov.width, ov.height);
  const t = vid.currentTime, f = Math.round(t * OV.fps);
  if ($("#showScene").checked) drawScene(octx, W, H, SCENE, .8);
  const lf = Math.round(f / OV.step) * OV.step;
  const ls = OV.lights[String(lf)];
  const lb = $("#lightBadge");
  if (ls && ls !== "unknown") { lb.textContent = "Semáforo: " + LIGHT[ls][0]; lb.style.color = LIGHT[ls][1]; } else lb.textContent = "";
  for (const [tid, tr] of Object.entries(OV.tracks)) {
    const i = trackIndexAt(tr, f);
    if (i < 0) continue;
    const isMoto = tr.cls === "motorcycle";
    if (!isMoto && !$("#showAll").checked) continue;
    const [x1, y1, x2, y2] = tr.b[i];
    let color = "#94a3b8", label = "";
    if (isMoto) {
      const past = tr.findings.filter(fd => fd.t <= t + 0.05);
      const inf = past.find(fd => fd.kind === "infraccion");
      color = inf ? "#ef4444" : past.length ? "#f59e0b" : "#2fbf71";
      label = `#${tid}` + (past.length ? " " + past.map(p => p.name).join(" · ") : "");
      if ($("#showTrails").checked) {
        octx.beginPath();
        tr.p.slice(0, i + 1).forEach(([x, y], k) => k ? octx.lineTo(x * W, y * H) : octx.moveTo(x * W, y * H));
        octx.strokeStyle = color; octx.globalAlpha = .55; octx.lineWidth = 2; octx.stroke(); octx.globalAlpha = 1;
      }
    }
    octx.strokeStyle = color; octx.lineWidth = isMoto ? 2.5 : 1; octx.globalAlpha = isMoto ? 1 : .6;
    octx.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy);
    octx.globalAlpha = 1;
    if (label) {
      octx.font = "600 12px system-ui"; const w = octx.measureText(label).width + 8;
      octx.fillStyle = color; octx.fillRect(x1 * sx, y1 * sy - 17, w, 17);
      octx.fillStyle = "#fff"; octx.fillText(label, x1 * sx + 4, y1 * sy - 4);
    }
  }
}
requestAnimationFrame(render);

$("#btnReanalyze").onclick = () => runJob($("#videoSel").value, `/api/videos/${$("#videoSel").value}/reanalyze`);
async function runJob(key, url, body) {
  if (url) await api(url, body ? { method: "POST", body } : { method: "POST" });
  const info = $("#jobInfo");
  const poll = async () => {
    const j = await api(`/api/jobs/${key}`);
    info.textContent = j.state === "running" ? "Procesando… " + (j.log.at(-1) || "") : j.state === "error" ? (j.log.at(-1) || "Error") : "";
    if (j.state === "running") return setTimeout(poll, 1000);
    if (j.state === "done") { await loadVideos(); $("#videoSel").value = key; openVideo(key); refreshBadge(); }
  };
  poll();
}

$("#btnUpload").onclick = async () => {
  const ints = await api("/api/intersections");
  $("#upInt").innerHTML = ints.map(i => `<option value="${i.id}">${esc(i.name)}</option>`).join("");
  $("#upDlg").showModal();
};
$("#upGo").onclick = async e => {
  e.preventDefault();
  const fd = new FormData($("#upForm"));
  if (!fd.get("file") || !fd.get("file").size) return;
  $("#upDlg").close();
  $("#jobInfo").textContent = "Subiendo…";
  const r = await api("/api/videos/upload", { method: "POST", body: fd });
  runJob(r.video_id);
};

// --------------------------------------------------------------- casos
let CUR_CASE = null;
$("#caseStatus").onchange = loadCases;
$("#caseKind").onchange = loadCases;
async function loadCases() {
  refreshBadge();
  const q = new URLSearchParams();
  if ($("#caseStatus").value) q.set("status", $("#caseStatus").value);
  if ($("#caseKind").value) q.set("kind", $("#caseKind").value);
  const cs = await api("/api/cases?" + q);
  $("#caseList").innerHTML = cs.map(c => `<div class="item ${c.id === CUR_CASE ? "sel" : ""}" data-id="${c.id}">
      <div><span class="tag ${c.kind}">${c.kind === "infraccion" ? "Infracción" : "Conducta"}</span><span class="tag ${c.status}">${c.status}</span></div>
      <div class="t">#${c.id} ${esc(c.rule_name)}</div>
      <div class="muted small">${esc(c.intersection_name || "")} · moto #${c.track_id} · ${c.occurred_at ? c.occurred_at.replace("T", " ") : "t=" + c.t + "s"}</div></div>`).join("")
    || `<p class="muted">No hay expedientes en esta vista.</p>`;
  $$("#caseList .item").forEach(el => el.onclick = () => showCase(+el.dataset.id));
  if (cs.length && !cs.some(c => c.id === CUR_CASE)) showCase(cs[0].id);
}

let ANON = false;
async function showCase(id) {
  CUR_CASE = id;
  $$("#caseList .item").forEach(el => el.classList.toggle("sel", +el.dataset.id === id));
  const c = await api(`/api/cases/${id}`);
  const op = !!ME.user;                 // el visitante solo ve imágenes con rostros difuminados
  const anon = ANON || !op;
  const ev = c.evidence || {};
  const img = k => ev[anon ? k + "_anonimo" : k] ? `/data/${ev[anon ? k + "_anonimo" : k]}` : "";
  const v = c.vlm_verdict ? JSON.parse(c.vlm_verdict) : null;
  $("#caseDetail").innerHTML = `
    <div class="case-head"><div><h3>Expediente #${c.id} — ${esc(c.rule_name)}</h3>
      <span class="tag ${c.kind}">${c.kind === "infraccion" ? "Infracción" : "Conducta peligrosa"}</span><span class="tag ${c.status}">${c.status}</span></div>
      ${op ? `<label class="chk"><input type="checkbox" id="anon" ${ANON ? "checked" : ""}> rostros difuminados</label>` : `<span class="muted small">Rostros difuminados</span>`}</div>
    <p class="explain ${c.kind}">${esc(c.explanation)}</p>
    <div class="evid">${["antes", "durante", "despues"].map(k => img(k) ? `<figure><img src="${img(k)}"><figcaption>${k === "despues" ? "después" : k}</figcaption></figure>` : "").join("")}</div>
    ${op ? `<div class="grid2" style="grid-template-columns:1.3fr 1fr">
      <div>${ev.clip ? `<video src="/data/${ev.clip}" controls muted loop style="width:100%;border-radius:6px"></video>` : ""}</div>
      <div>${ev.recorte ? `<img src="/data/${ev.recorte}" style="max-width:100%;border-radius:6px">` : ""}</div>
    </div>` : `<p class="visitor-note">El fragmento de video y el recorte sin difuminar solo están disponibles para el operador.</p>`}
    <div class="kv">
      <div>Norma</div><div>${esc(c.article)}</div>
      <div>Intersección</div><div>${esc(c.intersection_name || "")}</div>
      <div>Momento</div><div>${c.occurred_at ? c.occurred_at.replace("T", " ") : ""} (t = ${c.t} s del video ${esc(c.video_id)})</div>
      <div>Placa</div><div>${c.plate ? `<b>${esc(c.plate)}</b> (confianza ${c.plate_conf})` : "<span class='muted'>no legible → se usa descripción visual</span>"}</div>
      <div>Descripción</div><div>${esc(c.description || "")}</div>
      <div>Confianza detección</div><div>${c.confidence}</div>
      ${v ? `<div>Verificación IA</div><div><b>${esc(v.verdict)}</b> — ${esc(v.reason)}</div>` : ""}
      <div>Integridad (SHA-256)</div><div>${Object.entries(c.hashes || {}).filter(([k]) => !k.includes("anonimo")).map(([k, h]) => `<div class="hash">${k}: ${h}</div>`).join("")}
        <button id="verifyBtn" class="ghost" style="margin-top:4px">Verificar integridad</button> <span id="verifyOut"></span></div>
    </div>
    ${op ? `<textarea id="note" rows="2" placeholder="Observación del agente (opcional)">${esc(c.reviewer_note || "")}</textarea>`
         : (c.reviewer_note ? `<p class="muted">Observación del agente: ${esc(c.reviewer_note)}</p>` : "")}
    <div class="actions">
      ${op ? `<button class="ok" data-st="confirmado">Confirmar infracción</button>
      <button class="bad" data-st="descartado">Descartar</button>
      ${c.status !== "pendiente" ? `<button class="ghost" data-st="pendiente">Volver a pendiente</button>` : ""}
      ${STATUS.vlm ? `<button id="vlmBtn" class="ghost">Verificar con IA (visión-lenguaje)</button>` : ""}`
         : `<button class="primary" id="loginToReview">Iniciar sesión para validar</button>`}
      <button class="ghost" id="goVideo">Ver en el video</button>
    </div>`;
  if ($("#anon")) $("#anon").onchange = e => { ANON = e.target.checked; showCase(id); };
  if ($("#loginToReview")) $("#loginToReview").onclick = openLogin;
  $$("[data-st]", $("#caseDetail")).forEach(b => b.onclick = async () => {
    await jpost(`/api/cases/${id}/review`, { status: b.dataset.st, note: $("#note").value });
    loadCases(); showCase(id);
  });
  $("#verifyBtn").onclick = async () => {
    const r = await api(`/api/cases/${id}/verify`);
    $("#verifyOut").innerHTML = r.ok ? "<b style='color:var(--ok)'>✔ evidencia íntegra</b>" : "<b style='color:var(--bad)'>✖ evidencia alterada</b>";
  };
  if ($("#vlmBtn")) $("#vlmBtn").onclick = async e => {
    e.target.textContent = "Consultando…"; e.target.disabled = true;
    try { await api(`/api/cases/${id}/vlm`, { method: "POST" }); } catch (err) { alert(err.message); }
    showCase(id);
  };
  $("#goVideo").onclick = async () => { showTab("video"); await loadVideos(); $("#videoSel").value = c.video_id; openVideo(c.video_id, Math.max(0, c.t - 1.5)); };
}

// --------------------------------------------------------------- escena
let SC = null, SOV = null, TOOL = null, DRAFT = [];
const scv = $("#sceneCv"), sctx = scv.getContext("2d");
$("#sceneVideo").onchange = e => openScene(e.target.value);
async function loadScene() { await loadVideos(); if ($("#sceneVideo").value) openScene($("#sceneVideo").value); }
async function openScene(id) {
  [SC, SOV] = await Promise.all([api(`/api/scene/${id}`), api(`/api/videos/${id}/overlay`).catch(() => null)]);
  $("#sceneImg").src = `/data/tracks/${id}.jpg`;
  $("#sceneImg").onload = drawSceneEditor;
  SC.light = SC.light || { mode: "none", schedule: { green: 20, yellow: 3, red: 20, offset: 0 } };
  const sc = SC.light.schedule || (SC.light.schedule = { green: 20, yellow: 3, red: 20, offset: 0 });
  $("#lightMode").value = SC.light.mode; $("#sG").value = sc.green; $("#sY").value = sc.yellow; $("#sR").value = sc.red; $("#sO").value = sc.offset;
  $("#schedBox").style.display = SC.light.mode === "schedule" ? "" : "none";
  $("#uturn").checked = SC.uturn_prohibited !== false;
  const sug = (SOV && SOV.detected_lights) || [];
  $("#lightSuggest").innerHTML = sug.length ? `YOLO detectó ${sug.length} semáforo(s). <button id="useSug" class="ghost">Usar el primero</button>` : "";
  if ($("#useSug")) $("#useSug").onclick = () => { SC.light.roi = sug[0]; SC.light.mode = "roi"; $("#lightMode").value = "roi"; drawSceneEditor(); };
  renderMovs(); renderItems();
}
$("#lightMode").onchange = e => { SC.light.mode = e.target.value; $("#schedBox").style.display = e.target.value === "schedule" ? "" : "none"; drawSceneEditor(); };
["sG", "sY", "sR", "sO"].forEach(k => $("#" + k).oninput = () => {
  const s = SC.light.schedule; s.green = +$("#sG").value; s.yellow = +$("#sY").value; s.red = +$("#sR").value; s.offset = +$("#sO").value;
});
$("#uturn").onchange = e => SC.uturn_prohibited = e.target.checked;

function renderMovs() {
  const movs = (SOV && SOV.learned.movements) || [];
  const pro = new Set(SC.prohibited_movements || []);
  $("#movList").innerHTML = movs.map((m, i) => `<label class="item chk" data-m="${m.movement}"><input type="checkbox" ${pro.has(m.movement) ? "checked" : ""}>
     <span style="color:${movColor(i)}">■</span> ${esc(m.label)} <span class="muted">(${m.count} trayectorias)</span></label>`).join("")
    || `<p class="muted">Procese un video para aprender los movimientos.</p>`;
  $$("#movList input").forEach(cb => cb.onchange = () => {
    const m = cb.closest("[data-m]").dataset.m;
    const s = new Set(SC.prohibited_movements || []);
    cb.checked ? s.add(m) : s.delete(m);
    SC.prohibited_movements = [...s];
  });
  $$("#movList [data-m]").forEach(el => { el.onmouseenter = () => drawSceneEditor(el.dataset.m); el.onmouseleave = () => drawSceneEditor(); });
}
const movColor = i => `hsl(${(i * 67) % 360} 80% 60%)`;

function renderItems() {
  const items = [];
  (SC.stop_lines || []).forEach((l, i) => items.push(["stop_lines", i, l.name || `Línea ${i + 1}`]));
  (SC.crosswalks || []).forEach((z, i) => items.push(["crosswalks", i, z.name || `Paso peatonal ${i + 1}`]));
  (SC.sidewalks || []).forEach((z, i) => items.push(["sidewalks", i, z.name || `Acera ${i + 1}`]));
  $("#sceneItems").innerHTML = items.map(([k, i, n]) => `<div class="item" data-k="${k}" data-i="${i}">${esc(n)}
     ${k === "stop_lines" ? `<button class="ghost flip">invertir sentido</button>` : ""}<button class="ghost del">✕</button></div>`).join("") || `<p class="muted">Sin elementos dibujados.</p>`;
  $$("#sceneItems .item").forEach(el => {
    const k = el.dataset.k, i = +el.dataset.i;
    el.querySelector(".del").onclick = () => { SC[k].splice(i, 1); renderItems(); drawSceneEditor(); };
    const fl = el.querySelector(".flip");
    if (fl) fl.onclick = () => { const d = SC[k][i].dir; SC[k][i].dir = [-d[0], -d[1]]; drawSceneEditor(); };
  });
}

function drawSceneEditor(highlight) {
  const img = $("#sceneImg");
  scv.width = img.clientWidth; scv.height = img.clientHeight;
  const W = scv.width, H = scv.height;
  sctx.clearRect(0, 0, W, H);
  if (SOV) {
    const movs = SOV.learned.movements.map(m => m.movement);
    Object.values(SOV.tracks).forEach(t => {
      if (!["motorcycle", "car", "bus", "truck"].includes(t.cls) || t.p.length < 6) return;
      const mv = movOf(t.p);
      const idx = movs.indexOf(mv);
      if (highlight && mv !== highlight) return;
      sctx.beginPath(); t.p.forEach(([x, y], k) => k ? sctx.lineTo(x * W, y * H) : sctx.moveTo(x * W, y * H));
      sctx.strokeStyle = idx >= 0 ? movColor(idx) : "#64748b"; sctx.globalAlpha = highlight ? .9 : .35; sctx.lineWidth = highlight ? 2.5 : 1.5; sctx.stroke();
    });
    sctx.globalAlpha = 1;
  }
  drawScene(sctx, W, H, SC);
  if (DRAFT.length) {
    sctx.strokeStyle = "#f5b301"; sctx.lineWidth = 2; sctx.setLineDash([6, 4]);
    sctx.beginPath(); DRAFT.forEach(([x, y], k) => k ? sctx.lineTo(x * W, y * H) : sctx.moveTo(x * W, y * H)); sctx.stroke(); sctx.setLineDash([]);
    DRAFT.forEach(([x, y]) => { sctx.beginPath(); sctx.arc(x * W, y * H, 4, 0, 7); sctx.fillStyle = "#f5b301"; sctx.fill(); });
  }
}
function side(x, y, m = .18) { const d = { N: y, S: 1 - y, O: x, E: 1 - x }; const k = Object.keys(d).reduce((a, b) => d[a] < d[b] ? a : b); return d[k] <= m ? k : null; }
function movOf(p) { const a = side(...p[0]), b = side(...p[p.length - 1]); return a && b ? `${a}→${b}` : null; }

$$("#sceneTools button").forEach(b => b.onclick = () => {
  TOOL = TOOL === b.dataset.tool ? null : b.dataset.tool; DRAFT = [];
  $$("#sceneTools button").forEach(x => x.classList.toggle("sel", x.dataset.tool === TOOL));
  drawSceneEditor();
});
const norm = e => { const r = scv.getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map(v => Math.round(v * 1e4) / 1e4); };
let dragStart = null;
scv.onmousedown = e => { if (TOOL === "light") dragStart = norm(e); };
scv.onmousemove = e => {
  if (TOOL === "light" && dragStart) { const p = norm(e); SC.light.roi = [Math.min(dragStart[0], p[0]), Math.min(dragStart[1], p[1]), Math.max(dragStart[0], p[0]), Math.max(dragStart[1], p[1])]; SC.light.mode = "roi"; $("#lightMode").value = "roi"; drawSceneEditor(); }
};
scv.onmouseup = () => { dragStart = null; };
scv.onclick = e => {
  const p = norm(e);
  if (TOOL === "stop") {
    DRAFT.push(p);
    if (DRAFT.length === 2) {
      const [a, b] = DRAFT; const dir = [-(b[1] - a[1]), b[0] - a[0]];
      (SC.stop_lines ||= []).push({ name: `Línea de detención ${SC.stop_lines.length + 1}`, p1: a, p2: b, dir });
      DRAFT = []; renderItems();
    }
  } else if (TOOL === "crosswalk" || TOOL === "sidewalk") DRAFT.push(p);
  else if (TOOL === "erase") {
    for (const k of ["crosswalks", "sidewalks"]) (SC[k] || []).forEach((z, i) => { if (pip(p, z.poly || z)) SC[k].splice(i, 1); });
    renderItems();
  }
  drawSceneEditor();
};
scv.ondblclick = () => {
  if ((TOOL === "crosswalk" || TOOL === "sidewalk") && DRAFT.length >= 3) {
    const k = TOOL === "crosswalk" ? "crosswalks" : "sidewalks";
    const pts = DRAFT.slice(0, -1).length >= 3 ? DRAFT.slice(0, -1) : DRAFT; // el doble clic agrega un punto extra
    (SC[k] ||= []).push({ name: `${TOOL === "crosswalk" ? "Paso peatonal" : "Acera"} ${SC[k].length + 1}`, poly: pts });
    DRAFT = []; renderItems(); drawSceneEditor();
  }
};
function pip([x, y], poly) { let ins = false; for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) { const [xi, yi] = poly[i], [xj, yj] = poly[j]; if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) ins = !ins; } return ins; }
window.addEventListener("resize", () => { if ($("#tab-escena").classList.contains("on")) drawSceneEditor(); });

$("#sceneSave").onclick = async () => {
  const id = $("#sceneVideo").value;
  await jpost(`/api/scene/${id}`, SC, "PUT");
  showTab("video"); $("#videoSel").value = id;
  runJob(id, `/api/videos/${id}/reanalyze`);
};

// --------------------------------------------------------------- reglas
let RULES = [], NLRULE = null;
async function loadRules() {
  RULES = await api("/api/rules");
  $("#rulesTable").innerHTML = `<table class="rules"><tr><th></th><th>Regla</th><th>Evento y condiciones</th><th>Norma</th></tr>
   ${RULES.map((r, i) => `<tr><td><input type="checkbox" data-i="${i}" ${r.enabled !== false ? "checked" : ""} ${ME.user ? "" : "disabled"}></td>
     <td><b>${esc(r.id)}</b> ${esc(r.name)}<br><span class="tag ${r.kind}">${r.kind}</span></td>
     <td><code>${esc(r.event)}</code><br><code>${esc(JSON.stringify(r.conditions))}</code></td><td class="muted small">${esc(r.article)}</td></tr>`).join("")}</table>`;
  $$("#rulesTable input").forEach(cb => cb.onchange = () => RULES[+cb.dataset.i].enabled = cb.checked);
  $("#nlStatus").textContent = STATUS.vlm ? `Usa un modelo de lenguaje (${STATUS.model}). La regla propuesta se revisa antes de activarla.` :
    "IA en la nube no configurada: defina ANTHROPIC_API_KEY para habilitar esta función.";
  $("#nlBtn").disabled = !STATUS.vlm;
}
$("#rulesSave").onclick = async () => { await jpost("/api/rules", RULES, "PUT"); alert("Reglas guardadas. Use «Reanalizar» en cada video para aplicarlas."); };
$("#nlBtn").onclick = async () => {
  $("#nlOut").textContent = "Consultando…";
  try { NLRULE = await jpost("/api/rules/from_text", { text: $("#nlText").value }); $("#nlOut").textContent = JSON.stringify(NLRULE, null, 2); $("#nlAdd").hidden = false; }
  catch (e) { $("#nlOut").textContent = e.message; }
};
$("#nlAdd").onclick = () => {
  const { note, ...r } = NLRULE; r.enabled = false; RULES.push(r);
  jpost("/api/rules", RULES, "PUT").then(loadRules); $("#nlAdd").hidden = true;
};

// --------------------------------------------------------------- informe
$("#printBtn").onclick = () => window.print();
$("#repAll").onchange = loadReport;
async function loadReport() {
  const [s, cs] = await Promise.all([api("/api/stats"), api("/api/cases" + ($("#repAll").checked ? "" : "?status=confirmado"))]);
  const now = new Date().toLocaleString("es-BO");
  $("#report").innerHTML = `<h1>MotoGuard AI — Informe de infracciones</h1><p class="muted">Generado: ${now} · Rostros difuminados · Evidencia con huella SHA-256</p>
    <table><tr><th>Intersección</th><th>Infracciones</th><th>Conductas peligrosas</th><th>Confirmadas</th></tr>
    ${s.by_intersection.map(i => `<tr><td>${esc(i.name)}</td><td>${i.infracciones || 0}</td><td>${i.conductas || 0}</td><td>${i.confirmadas || 0}</td></tr>`).join("")}</table>
    <table><tr><th>Tipo</th><th>Casos</th></tr>${s.by_rule.map(r => `<tr><td>${esc(r.rule_name)}</td><td>${r.n}</td></tr>`).join("")}</table>
    <h3>Detalle de casos (${cs.length})</h3>
    ${cs.map(c => `<div class="rc"><b>#${c.id} ${esc(c.rule_name)}</b> — ${esc(c.intersection_name || "")} — ${c.occurred_at ? c.occurred_at.replace("T", " ") : "t=" + c.t + "s"} — <i>${c.status}</i><br>
      ${esc(c.explanation)}<br><span class="muted">${esc(c.article)} · Placa: ${esc(c.plate || "no legible")} · ${esc(c.description || "")}</span><br>
      ${["antes", "durante", "despues"].map(k => c.evidence && c.evidence[k + "_anonimo"] ? `<img src="/data/${c.evidence[k + "_anonimo"]}">` : "").join("")}
      <div class="muted" style="font-size:10px">SHA-256 (durante): ${c.hashes ? esc(c.hashes.durante) : ""}</div></div>`).join("") || "<p class='muted'>No hay casos confirmados. Marque «incluir pendientes» para una vista previa.</p>"}`;
}

// --------------------------------------------------------------- inicio
(async () => {
  const [st, me] = await Promise.all([api("/api/status").catch(() => ({ vlm: false })), api("/api/me").catch(() => ({ user: null }))]);
  STATUS = st;
  setSession(me);
  loadMap();
})();
