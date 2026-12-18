"use strict";
document.documentElement.classList.add("js");

const REDUCE = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const fmt = (n, d) => n.toLocaleString("vi-VN", { minimumFractionDigits: d, maximumFractionDigits: d });

/* Đầu trang: nền khi cuộn, menu điện thoại */
(function () {
  const nav = document.getElementById("siteNav");
  const btn = document.getElementById("menuBtn");
  const menu = document.getElementById("navMenu");
  if (!nav) return;
  const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 12);
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });
  function setOpen(open) {
    nav.classList.toggle("open", open);
    btn.setAttribute("aria-expanded", String(open));
    btn.querySelector(".sr").textContent = open ? "Đóng menu" : "Mở menu";
  }
  btn.addEventListener("click", () => setOpen(!nav.classList.contains("open")));
  menu.addEventListener("click", (e) => { if (e.target.closest("a")) setOpen(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && nav.classList.contains("open")) { setOpen(false); btn.focus(); }
  });
})();

/* Hiện dần khi cuộn tới */
(function () {
  const els = Array.from(document.querySelectorAll("[data-reveal]"));
  if (!("IntersectionObserver" in window)) { els.forEach((el) => el.classList.add("is-visible")); return; }
  els.forEach((el) => {
    const sibs = Array.from(el.parentElement.children).filter((c) => c.hasAttribute("data-reveal"));
    const i = sibs.indexOf(el);
    if (i > 0) el.style.transitionDelay = Math.min(i * 100, 400) + "ms";
  });
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) {
      if (en.isIntersecting) { en.target.classList.add("is-visible"); io.unobserve(en.target); }
    }
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.12 });
  els.forEach((el) => io.observe(el));
  // Phần nằm sẵn trong màn hình đầu tiên hiện ngay, không chờ observer (trang mở ở tab nền có thể trễ)
  requestAnimationFrame(() => {
    for (const el of els) {
      if (el.getBoundingClientRect().top < window.innerHeight) { el.classList.add("is-visible"); io.unobserve(el); }
    }
  });
})();

/* Thước dây: vạch cm, số mỗi 10 cm, trượt theo cuộn trang. 150 và 600 là khổ vải, tô đỏ. */
(function () {
  const track = document.getElementById("tapeTrack");
  if (!track) return;
  const PX_PER_CM = 8;
  for (let cm = 10; cm <= 650; cm += 10) {
    const s = document.createElement("span");
    s.textContent = String(cm);
    s.style.left = cm * PX_PER_CM + "px";
    if (cm === 150 || cm === 600) s.className = "red";
    track.appendChild(s);
  }
  if (REDUCE) return;
  let ticking = false;
  function update() {
    ticking = false;
    const max = Math.max(0, track.offsetWidth - window.innerWidth);
    const x = Math.min(max, window.scrollY * 0.55);
    track.style.transform = "translate3d(" + (-x).toFixed(1) + "px,0,0)";
  }
  window.addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(update); } }, { passive: true });
  update();
})();

/* Video trong khung: YouTube chế độ không cookie, lặp đoạn dây chuyền */
(function () {
  const host = document.getElementById("heroVideo");
  const toggle = document.getElementById("videoToggle");
  if (!host || REDUCE) return;
  const id = host.dataset.yt;
  const start = Number(host.dataset.start) || 0;
  const end = Number(host.dataset.end) || 0;
  const ORIGIN = "https://www.youtube-nocookie.com";
  const params = new URLSearchParams({
    autoplay: "1", mute: "1", controls: "0", playsinline: "1", rel: "0",
    modestbranding: "1", disablekb: "1", iv_load_policy: "3", fs: "0",
    start: String(start), end: String(end), enablejsapi: "1", origin: location.origin,
  });
  const frame = document.createElement("iframe");
  frame.src = ORIGIN + "/embed/" + encodeURIComponent(id) + "?" + params.toString();
  frame.title = "Video nền: dây chuyền dệt Phong Phú";
  frame.allow = "autoplay; encrypted-media";
  frame.referrerPolicy = "strict-origin-when-cross-origin";
  frame.tabIndex = -1;
  frame.setAttribute("aria-hidden", "true");
  host.appendChild(frame);

  let userPaused = false;
  let inView = true;
  const cmd = (func, args) => {
    if (!frame.contentWindow) return;
    frame.contentWindow.postMessage(JSON.stringify({ event: "command", func, args: args || [] }), ORIGIN);
  };
  frame.addEventListener("load", () => {
    frame.contentWindow.postMessage(JSON.stringify({ event: "listening", id: 1 }), ORIGIN);
    setTimeout(() => host.classList.add("ready"), 1200);
    toggle.hidden = false;
  });
  window.addEventListener("message", (e) => {
    if (e.origin !== ORIGIN || e.source !== frame.contentWindow) return;
    let d;
    try { d = typeof e.data === "string" ? JSON.parse(e.data) : e.data; } catch (_) { return; }
    if (!d) return;
    const ended = (d.event === "onStateChange" && d.info === 0) ||
      (d.event === "infoDelivery" && d.info && d.info.playerState === 0);
    const late = d.event === "infoDelivery" && d.info && typeof d.info.currentTime === "number" && end && d.info.currentTime >= end - 0.3;
    if (ended || late) { cmd("seekTo", [start, true]); if (!userPaused && inView) cmd("playVideo"); }
  });
  function sync() { if (userPaused || !inView) cmd("pauseVideo"); else cmd("playVideo"); }
  toggle.addEventListener("click", () => {
    userPaused = !userPaused;
    toggle.setAttribute("aria-pressed", String(userPaused));
    toggle.textContent = userPaused ? "Phát video" : "Tạm dừng video";
    sync();
  });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((en) => { inView = en[0].isIntersecting; sync(); }).observe(host);
  }
})();

/* Sơ đồ thật: trải mảnh từ trái sang phải, tô cả bộ khi rê chuột, đo và soi khe hẹp nhất */
(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const L = 6000, W = 1500;
  const svg = document.getElementById("markerSvg");
  const sheet = document.getElementById("sheet");
  const status = document.getElementById("sheetStatus");
  const ruler = document.getElementById("ruler");
  const readout = document.getElementById("readout");
  const replayBtn = document.getElementById("replayBtn");
  const gapBtn = document.getElementById("gapBtn");
  const cntSets = document.getElementById("cntSets");
  const cntUse = document.getElementById("cntUse");
  if (!svg) return;
  const narrow = window.matchMedia("(max-width: 640px)");
  const defaultHint = readout.textContent;

  let items = [];
  let setSize = new Map();
  let gap = null;
  let zoomed = false;
  let anim = 0;
  let zanim = 0;
  let overlay = null;

  function visibleLength() {
    if (!narrow.matches) return L;
    const r = sheet.getBoundingClientRect();
    return Math.min(L, (r.width / Math.max(r.height, 1)) * W);
  }
  function drawRuler() {
    while (ruler.firstChild) ruler.removeChild(ruler.firstChild);
    if (zoomed) return;
    const len = visibleLength();
    for (let mm = 0; mm <= len + 0.5; mm += 250) {
      const pct = (mm / len) * 100;
      const el = document.createElement(mm % 1000 === 0 ? "span" : "i");
      if (mm % 1000 === 0) el.textContent = mm === 0 ? "0" : (mm / 1000) + " m";
      el.style.left = pct + "%";
      ruler.appendChild(el);
    }
  }
  function fitMode() {
    if (!zoomed) svg.setAttribute("preserveAspectRatio", narrow.matches ? "xMinYMid slice" : "xMidYMid meet");
    drawRuler();
  }
  const isFin = (n) => typeof n === "number" && Number.isFinite(n);

  function area(xs, ys) {
    let a = 0;
    for (let i = 0, j = xs.length - 1; i < xs.length; j = i++) a += xs[j] * ys[i] - xs[i] * ys[j];
    return Math.abs(a) / 2;
  }

  function render(placements) {
    const g = document.createElementNS(SVG_NS, "g");
    g.setAttribute("transform", "translate(0," + W + ") scale(1,-1)");
    const typeIdx = new Map();
    for (const p of placements) {
      if (!p || !Array.isArray(p.vertices)) continue;
      const xs = [], ys = [], pts = [];
      for (const v of p.vertices) {
        if (Array.isArray(v) && isFin(v[0]) && isFin(v[1])) { xs.push(v[0]); ys.push(v[1]); pts.push(v[0].toFixed(2) + "," + v[1].toFixed(2)); }
      }
      if (xs.length < 3) continue;
      const pid = String(p.piece_id);
      const sid = Number(p.set_id);
      if (!typeIdx.has(pid)) typeIdx.set(pid, typeIdx.size);
      const poly = document.createElementNS(SVG_NS, "polygon");
      poly.setAttribute("points", pts.join(" "));
      poly.setAttribute("class", "piece t" + (typeIdx.get(pid) % 5));
      poly.dataset.i = String(items.length);
      g.appendChild(poly);
      setSize.set(sid, (setSize.get(sid) || 0) + 1);
      items.push({
        poly, xs, ys, sid, pid, a: area(xs, ys),
        x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys),
      });
    }
    svg.appendChild(g);
    status.hidden = true;
    bindHover();
    replayBtn.disabled = false;
    replayBtn.addEventListener("click", () => { if (zoomed) toggleZoom(); play(); });
    setTimeout(findGap, 60);

    if (!("IntersectionObserver" in window)) { play(); return; }
    const io = new IntersectionObserver((en) => {
      if (en[0].isIntersecting) { io.disconnect(); play(); }
    }, { threshold: 0.35 });
    io.observe(sheet);
  }

  /* Trải mảnh theo thứ tự từ trái sang, đếm bộ hoàn chỉnh và % vải dùng */
  function play() {
    const order = items.slice().sort((a, b) => a.x0 - b.x0);
    items.forEach((it) => it.poly.classList.remove("in"));
    const placedPerSet = new Map();
    let done = 0, used = 0, i = 0;
    const show = () => { cntSets.textContent = String(done); cntUse.textContent = fmt((used / (L * W)) * 100, 2) + "%"; };
    const put = (it) => {
      it.poly.classList.add("in");
      used += it.a;
      const c = (placedPerSet.get(it.sid) || 0) + 1;
      placedPerSet.set(it.sid, c);
      if (c === setSize.get(it.sid)) done++;
    };
    cancelAnimationFrame(anim);
    if (REDUCE) { order.forEach(put); show(); return; }
    const dur = 2200;
    const t0 = performance.now();
    function step(now) {
      const k = Math.min(1, (now - t0) / dur);
      const upto = k === 1 ? order.length : Math.floor(k * order.length);
      for (; i < upto; i++) put(order[i]);
      show();
      if (k < 1) anim = requestAnimationFrame(step);
    }
    anim = requestAnimationFrame(step);
  }

  /* Rê chuột hoặc chạm: tô vàng cả bộ chứa mảnh đó */
  function bindHover() {
    let cur = -1;
    function setOn(sid, it) {
      if (sid === cur) return;
      cur = sid;
      for (const x of items) x.poly.classList.toggle("set-on", x.sid === sid);
      if (sid < 0) { readout.textContent = zoomed ? gapText() : defaultHint; return; }
      readout.textContent = "";
      const b1 = document.createElement("b"); b1.textContent = "Bộ " + sid;
      const b2 = document.createElement("b"); b2.textContent = it.pid;
      readout.append(b1, ": " + setSize.get(sid) + " mảnh tô vàng, đang trỏ vào ", b2, ".");
    }
    svg.addEventListener("pointerover", (e) => {
      const t = e.target.closest && e.target.closest(".piece");
      if (t) { const it = items[Number(t.dataset.i)]; setOn(it.sid, it); }
    });
    svg.addEventListener("pointerleave", () => setOn(-1));
  }

  /* Khoảng cách nhỏ nhất giữa hai đa giác rời nhau đạt tại một đỉnh của mảnh này và một cạnh của mảnh kia */
  function segPoint(px, py, ax, ay, bx, by) {
    const dx = bx - ax, dy = by - ay;
    const L2 = dx * dx + dy * dy;
    let t = L2 > 0 ? ((px - ax) * dx + (py - ay) * dy) / L2 : 0;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    const qx = ax + t * dx, qy = ay + t * dy;
    return [Math.hypot(px - qx, py - qy), qx, qy];
  }
  function vertToPoly(A, B, R, best) {
    for (let i = 0; i < A.xs.length; i++) {
      const px = A.xs[i], py = A.ys[i];
      if (px < B.x0 - R || px > B.x1 + R || py < B.y0 - R || py > B.y1 + R) continue;
      for (let j = 0, k = B.xs.length - 1; j < B.xs.length; k = j++) {
        const r = segPoint(px, py, B.xs[k], B.ys[k], B.xs[j], B.ys[j]);
        if (r[0] < best.d) { best.d = r[0]; best.p = [px, py]; best.q = [r[1], r[2]]; best.a = A; best.b = B; }
      }
    }
  }
  function findGap() {
    const R = 4;
    const s = items.slice().sort((a, b) => a.x0 - b.x0);
    const best = { d: Infinity };
    for (let i = 0; i < s.length; i++) {
      const A = s[i];
      for (let j = i + 1; j < s.length && s[j].x0 <= A.x1 + R; j++) {
        const B = s[j];
        if (B.y0 > A.y1 + R || B.y1 < A.y0 - R) continue;
        vertToPoly(A, B, R, best);
        vertToPoly(B, A, R, best);
      }
    }
    if (!isFinite(best.d)) { gapBtn.textContent = "Không đo được khe"; return; }
    gap = best;
    gapBtn.textContent = "Soi khe hẹp nhất";
    gapBtn.disabled = false;
    gapBtn.addEventListener("click", toggleZoom);
  }
  function gapText() {
    return "Khe hẹp nhất " + fmt(gap.d, 6) + " mm, giữa bộ " + gap.a.sid + " (" + gap.a.pid + ") và bộ " +
      gap.b.sid + " (" + gap.b.pid + "). Đo lại ngay trong trình duyệt, ngưỡng của đề là 1 mm.";
  }

  /* Thu phóng bằng viewBox, nội suy theo thang log cho mượt */
  function animateView(from, to, ms, done) {
    if (REDUCE) { setView(to); done && done(); return; }
    const t0 = performance.now();
    cancelAnimationFrame(zanim);
    function step(now) {
      const k = Math.min(1, (now - t0) / ms);
      const e = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
      const w = Math.exp(Math.log(from.w) + (Math.log(to.w) - Math.log(from.w)) * e);
      const cx = from.cx + (to.cx - from.cx) * e;
      const cy = from.cy + (to.cy - from.cy) * e;
      setView({ cx, cy, w });
      if (k < 1) zanim = requestAnimationFrame(step); else if (done) done();
    }
    zanim = requestAnimationFrame(step);
  }
  function setView(v) {
    const h = v.w / 4;
    svg.setAttribute("viewBox", [v.cx - v.w / 2, v.cy - h / 2, v.w, h].map((n) => n.toFixed(4)).join(" "));
  }
  function toggleZoom() {
    if (!gap) return;
    const full = { cx: L / 2, cy: W / 2, w: L };
    // Toạ độ màn hình của SVG lật trục y: Y = W − y
    const mx = (gap.p[0] + gap.q[0]) / 2, my = W - (gap.p[1] + gap.q[1]) / 2;
    const near = { cx: mx, cy: my, w: 24 };
    if (!zoomed) {
      zoomed = true;
      cancelAnimationFrame(anim);
      items.forEach((it) => it.poly.classList.add("in"));
      drawRuler();
      sheet.classList.add("zoomed");
      svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
      gapBtn.setAttribute("aria-pressed", "true");
      gapBtn.textContent = "Thu về cả tấm";
      readout.textContent = gapText();
      animateView(full, near, 1800, drawGap);
    } else {
      zoomed = false;
      if (overlay) { overlay.remove(); overlay = null; }
      gapBtn.setAttribute("aria-pressed", "false");
      gapBtn.textContent = "Soi khe hẹp nhất";
      readout.textContent = defaultHint;
      animateView(near, full, 1200, () => { svg.setAttribute("viewBox", "0 0 6000 1500"); sheet.classList.remove("zoomed"); fitMode(); });
    }
  }
  function drawGap() {
    if (!zoomed) return;
    const px = gap.p[0], py = W - gap.p[1], qx = gap.q[0], qy = W - gap.q[1];
    overlay = document.createElementNS(SVG_NS, "g");
    const ring = document.createElementNS(SVG_NS, "circle");
    ring.setAttribute("cx", ((px + qx) / 2).toFixed(4));
    ring.setAttribute("cy", ((py + qy) / 2).toFixed(4));
    ring.setAttribute("r", "1.4");
    ring.setAttribute("class", "gap-ring");
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", px.toFixed(4)); line.setAttribute("y1", py.toFixed(4));
    line.setAttribute("x2", qx.toFixed(4)); line.setAttribute("y2", qy.toFixed(4));
    line.setAttribute("class", "gap-line");
    const txt = document.createElementNS(SVG_NS, "text");
    txt.setAttribute("x", ((px + qx) / 2).toFixed(4));
    txt.setAttribute("y", ((py + qy) / 2 - 1.9).toFixed(4));
    txt.setAttribute("text-anchor", "middle");
    // Cỡ chữ khoảng 16 px trên màn hình, đổi ra đơn vị mm của khung đang soi
    const pxPerMm = sheet.getBoundingClientRect().width / 24;
    const fs = 16 / Math.max(pxPerMm, 1);
    txt.setAttribute("font-size", fs.toFixed(4));
    txt.setAttribute("stroke-width", (fs * 0.28).toFixed(4));
    txt.setAttribute("class", "gap-text");
    txt.textContent = fmt(gap.d, 6) + " mm";
    overlay.append(ring, line, txt);
    svg.appendChild(overlay);
  }

  fitMode();
  narrow.addEventListener("change", fitMode);
  window.addEventListener("resize", drawRuler);

  fetch("/api/demo/slp_45_c31.json", { headers: { Accept: "application/json" } })
    .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then((d) => {
      if (!d || !Array.isArray(d.placements) || !d.placements.length) throw new Error("empty");
      render(d.placements);
    })
    .catch(() => {
      status.textContent = "Không tải được sơ đồ mẫu. Hãy mở trang qua python web/server.py.";
      gapBtn.textContent = "Chưa có sơ đồ";
    });
})();

/* Tab hồ sơ công cụ: phím mũi tên, Home, End */
(function () {
  const tabs = Array.from(document.querySelectorAll('.folder-tabs [role="tab"]'));
  if (!tabs.length) return;
  function select(t, focus) {
    for (const x of tabs) {
      const on = x === t;
      x.setAttribute("aria-selected", String(on));
      x.tabIndex = on ? 0 : -1;
      document.getElementById(x.getAttribute("aria-controls")).hidden = !on;
    }
    if (focus) t.focus();
  }
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(t, false));
    t.addEventListener("keydown", (e) => {
      let n = -1;
      if (e.key === "ArrowRight") n = (i + 1) % tabs.length;
      else if (e.key === "ArrowLeft") n = (i - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") n = 0;
      else if (e.key === "End") n = tabs.length - 1;
      if (n >= 0) { e.preventDefault(); select(tabs[n], true); }
    });
  });
})();

/* Chép lệnh trên phiếu */
(function () {
  const btn = document.getElementById("copyBtn");
  const pre = document.getElementById("runCmd");
  if (!btn || !pre) return;
  let timer = 0;
  function say(t) { btn.textContent = t; clearTimeout(timer); timer = setTimeout(() => { btn.textContent = "Chép lệnh"; }, 2200); }
  btn.addEventListener("click", () => {
    const text = pre.textContent;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(() => say("Đã chép"), () => fallback());
    } else fallback();
    function fallback() {
      const r = document.createRange(); r.selectNodeContents(pre);
      const s = window.getSelection(); s.removeAllRanges(); s.addRange(r);
      say("Đã bôi đen, nhấn Ctrl+C");
    }
  });
})();
