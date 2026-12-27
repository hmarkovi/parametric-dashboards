(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var state = { page: 1, pageSize: 50, total: 0 };

  function csrf() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  function get(url) {
    return fetch(url, { credentials: "same-origin" }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; });
    });
  }
  function send(method, url, body) {
    return fetch(url, {
      method: method, credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || r.status); return j; });
    });
  }
  function q(params) {
    return Object.keys(params).filter(function (k) { return params[k] !== "" && params[k] != null; })
      .map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); }).join("&");
  }
  function status(msg) { $("status").textContent = msg || ""; }
  function fmt(v) { return typeof v === "number" ? (Math.abs(v) >= 1000 ? v.toFixed(0) : v.toPrecision(5)) : v; }

  function fillSelect(sel, items) {
    sel.textContent = "";
    items.forEach(function (it) { var o = document.createElement("option"); o.value = o.textContent = it; sel.appendChild(o); });
  }
  function cell(tag, text) { var c = document.createElement(tag); c.textContent = text == null ? "" : text; return c; }

  function drawHist(h) {
    var cv = $("hist"), ctx = cv.getContext("2d"); ctx.clearRect(0, 0, cv.width, cv.height);
    if (!h) return;
    var max = Math.max.apply(null, h.counts), w = cv.width / h.counts.length;
    ctx.fillStyle = "#4a7fd4";
    h.counts.forEach(function (c, i) { var bh = max ? (c / max) * (cv.height - 20) : 0; ctx.fillRect(i * w + 1, cv.height - 15 - bh, w - 2, bh); });
    ctx.fillStyle = "#555"; ctx.font = "11px sans-serif";
    ctx.fillText(fmt(h.edges[0]), 2, cv.height - 3);
    ctx.fillText(fmt(h.edges[h.edges.length - 1]), cv.width - 60, cv.height - 3);
  }

  function loadSummary() {
    var p = { tp: $("tp").value, metric: $("metric").value, lot: $("lot").value.trim() };
    status("loading...");
    return get("/api/summary/?" + q(p)).then(function (s) {
      var box = $("summary"); box.textContent = "";
      if (!s.count) { status("no numeric data"); drawHist(null); return; }
      var t = document.createElement("table"), hr = document.createElement("tr"), dr = document.createElement("tr");
      ["count", "mean", "median", "std", "min", "p05", "p95", "max", "lots"].forEach(function (k) {
        hr.appendChild(cell("th", k)); dr.appendChild(cell("td", k === "lots" ? s.lot_count : fmt(s[k])));
      });
      t.appendChild(hr); t.appendChild(dr); box.appendChild(t); drawHist(s.hist); status("");
    }).catch(function (e) { status("error: " + e.message); });
  }

  function loadUnits() {
    var p = { tp: $("tp").value, lot: $("lot").value.trim(), columns: $("metric").value, page: state.page, page_size: state.pageSize };
    return get("/api/units/?" + q(p)).then(function (u) {
      state.total = u.total;
      var t = $("units"); t.textContent = "";
      var hr = document.createElement("tr"); u.columns.forEach(function (c) { hr.appendChild(cell("th", c)); }); t.appendChild(hr);
      u.rows.forEach(function (r) {
        var tr = document.createElement("tr"); u.columns.forEach(function (c) { tr.appendChild(cell("td", r[c])); }); t.appendChild(tr);
      });
      var pages = Math.max(1, Math.ceil(u.total / u.page_size));
      $("pageinfo").textContent = " page " + u.page + " / " + pages + " (" + u.total + " units) ";
    }).catch(function (e) { status("error: " + e.message); });
  }

  function loadComments() {
    return get("/api/comments/?" + q({ tp: $("tp").value, metric: $("metric").value })).then(function (r) {
      var box = $("comments"); box.textContent = "";
      if (!r.comments.length) { box.appendChild(cell("div", "No comments.")).className = "muted"; return; }
      r.comments.forEach(function (c) {
        var d = document.createElement("div");
        d.appendChild(cell("b", c.author + " " + c.created.slice(0, 16).replace("T", " ") + (c.lot ? " [" + c.lot + "]" : "") + ": "));
        d.appendChild(document.createTextNode(c.text));
        if (document.body.dataset.role === "owner") {
          var b = cell("button", "x"); b.onclick = function () { send("DELETE", "/api/comments/" + c.id + "/").then(loadComments); }; d.appendChild(b);
        }
        box.appendChild(d);
      });
    });
  }

  function loadAll() { state.page = 1; loadSummary(); loadUnits(); loadComments(); }

  function loadColumns() {
    return get("/api/columns/?" + q({ tp: $("tp").value })).then(function (r) {
      var skip = { VISUAL_ID: 1, LOTFROMFS: 1 };
      fillSelect($("metric"), r.columns.filter(function (c) { return !skip[c]; }));
    });
  }

  $("go").onclick = loadAll;
  $("tp").onchange = function () { loadColumns().then(loadAll); };
  $("prev").onclick = function () { if (state.page > 1) { state.page--; loadUnits(); } };
  $("next").onclick = function () { if (state.page * state.pageSize < state.total) { state.page++; loadUnits(); } };
  if ($("cadd")) $("cadd").onclick = function () {
    var text = $("ctext").value.trim(); if (!text) return;
    send("POST", "/api/comments/", { tp: $("tp").value, metric: $("metric").value, lot: $("lot").value.trim(), text: text })
      .then(function () { $("ctext").value = ""; loadComments(); }).catch(function (e) { status("error: " + e.message); });
  };

  // Explore data is loaded the first time its tab is opened, so the home page stays instant.
  var exploreLoaded = false;
  function initExplore() {
    if (exploreLoaded) return;
    exploreLoaded = true;
    get("/api/tps/").then(function (r) {
      if (!r.tps.length) { status("No Parquet partitions found at the configured PARQUET_ROOT."); return; }
      fillSelect($("tp"), r.tps.map(function (t) { return t.tp; }));
      return loadColumns().then(loadAll);
    }).catch(function (e) { exploreLoaded = false; status("error: " + e.message); });
  }

  function showTab(name) {
    if (name !== "home" && name !== "explore") name = "home";
    ["home", "explore"].forEach(function (t) {
      var on = t === name;
      $(t).classList.toggle("on", on);
      $("tab-" + t).setAttribute("aria-selected", on ? "true" : "false");
    });
    if (name === "explore") initExplore();
    if (history.replaceState) history.replaceState(null, "", name === "home" ? location.pathname : "#" + name);
    window.scrollTo(0, 0);
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-tab]"), function (b) {
    b.addEventListener("click", function () { showTab(b.getAttribute("data-tab")); });
  });
  showTab(location.hash.slice(1));

  var lb = $("lightbox");
  Array.prototype.forEach.call(document.querySelectorAll(".step img"), function (img) {
    img.addEventListener("click", function () {
      lb.querySelector("img").src = img.src; lb.classList.add("on"); lb.setAttribute("aria-hidden", "false");
    });
  });
  function closeLb() { lb.classList.remove("on"); lb.setAttribute("aria-hidden", "true"); }
  lb.addEventListener("click", closeLb);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeLb(); });
})();
