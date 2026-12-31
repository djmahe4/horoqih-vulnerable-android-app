(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function getCookie(name) {
    for (const part of document.cookie.split(";")) {
      const [k, ...v] = part.trim().split("=");
      if (k === name) return decodeURIComponent(v.join("="));
    }
    return "";
  }

  function showBanner(msg, kind) {
    const el = $("admin-banner");
    el.textContent = msg;
    el.className = "banner " + (kind || "");
    el.classList.remove("hidden");
  }

  async function ensureCsrf() {
    if (!getCookie("qrheist_csrf")) {
      await fetch("/api/v1/auth/csrf", { credentials: "same-origin" });
    }
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET") {
      headers["X-CSRF-Token"] = getCookie("qrheist_csrf");
    }
    const res = await fetch(url, Object.assign({}, opts, { headers, credentials: "same-origin" }));
    let data = null;
    try { data = await res.json(); } catch (_) {}
    return { res, data };
  }

  function loadQrGrid() {
    const grid = $("qr-grid");
    while (grid.firstChild) grid.removeChild(grid.firstChild);
    ["STN-01", "STN-02", "STN-03", "STN-04"].forEach((code) => {
      const card = document.createElement("div");
      card.className = "qr-card";
      const img = document.createElement("img");
      img.src = "/api/v1/admin/stations/" + code + "/qr.png";
      img.alt = code;
      const lbl = document.createElement("div");
      lbl.textContent = code;
      lbl.style.fontWeight = "700";
      card.appendChild(img);
      card.appendChild(lbl);
      grid.appendChild(card);
    });
  }

  function showAdminPanel() {
    $("admin-auth").classList.add("hidden");
    $("admin-panel").classList.remove("hidden");
    $("admin-status-badge").textContent = "Signed in";
    $("admin-status-badge").className = "badge ok";
    loadQrGrid();
  }

  async function auth(endpoint) {
    await ensureCsrf();
    const { res, data } = await api(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("adm-user").value.trim(), password: $("adm-pass").value }),
    });
    if (!res.ok) {
      showBanner((data && data.error && data.error.message) || "Auth failed.", "err");
      return;
    }
    showBanner("Authenticated as " + data.admin.username, "ok");
    showAdminPanel();
  }

  $("adm-login-btn").addEventListener("click", () => auth("/api/v1/admin/login"));
  $("adm-setup-btn").addEventListener("click", () => auth("/api/v1/admin/setup"));
  $("adm-logout-btn").addEventListener("click", async () => {
    await api("/api/v1/admin/logout", { method: "POST" });
    $("admin-auth").classList.remove("hidden");
    $("admin-panel").classList.add("hidden");
    $("admin-status-badge").textContent = "Signed out";
    $("admin-status-badge").className = "badge";
  });

  $("event-state-btn").addEventListener("click", async () => {
    const { res, data } = await api("/api/v1/admin/event/state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ state: $("event-state-select").value, reason: $("event-state-reason").value || "Organiser update" }),
    });
    showBanner(res.ok ? "Event state updated." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("create-team-btn").addEventListener("click", async () => {
    const { res, data } = await api("/api/v1/admin/teams", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ alias: $("new-team-alias").value.trim() }),
    });
    if (!res.ok) {
      showBanner((data && data.error && data.error.message) || "Create team failed.", "err");
      return;
    }
    const out = $("join-codes-out");
    while (out.firstChild) out.removeChild(out.firstChild);
    const title = document.createElement("div");
    title.textContent = "Team " + data.team.alias + " (" + data.team.id + ") join codes:";
    out.appendChild(title);
    (data.join_codes || []).forEach((jc) => {
      const line = document.createElement("div");
      line.textContent = jc.participant_id + " -> " + jc.join_code;
      out.appendChild(line);
    });
    showBanner("Created team " + data.team.alias, "ok");
  });

  $("avail-btn").addEventListener("click", async () => {
    const pid = $("avail-pid").value.trim();
    const { res, data } = await api("/api/v1/admin/participants/" + encodeURIComponent(pid) + "/availability", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        available: $("avail-state").value === "true",
        reset_session: $("avail-reset").value === "true",
        reason: $("avail-reason").value || "Organiser update",
      }),
    });
    $("avail-out").textContent = res.ok && data.join_code ? "New join code: " + data.join_code : "";
    showBanner(res.ok ? "Participant updated." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("wave-create-btn").addEventListener("click", async () => {
    const { res, data } = await api("/api/v1/admin/waves", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question_id: $("wave-qid").value.trim(),
        audience: $("wave-aud").value,
        window_seconds: Number($("wave-win").value) || 30,
      }),
    });
    if (res.ok && data.wave_id) $("wave-id-input").value = data.wave_id;
    showBanner(res.ok ? "Wave created: " + (data.wave_id || "") : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  ["open", "close", "reveal"].forEach((action) => {
    $("wave-" + action + "-btn").addEventListener("click", async () => {
      const wid = $("wave-id-input").value.trim();
      const { res, data } = await api("/api/v1/admin/waves/" + encodeURIComponent(wid) + "/" + action, { method: "POST" });
      showBanner(res.ok ? "Wave " + action + " OK." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
    });
  });

  $("wave-redraw-btn").addEventListener("click", async () => {
    const wid = $("wave-id-input").value.trim();
    const { res, data } = await api("/api/v1/admin/waves/" + encodeURIComponent(wid) + "/redraw", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ team_id: $("wave-redraw-team").value.trim(), reason: $("wave-redraw-reason").value || "Absent player" }),
    });
    showBanner(res.ok ? "Redraw complete." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("jm-save-btn").addEventListener("click", async () => {
    const { res, data } = await api("/api/v1/admin/ctf/judge-marks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        team_slug: $("jm-slug").value.trim(),
        category: $("jm-cat").value,
        marks: Number($("jm-marks").value),
        max_marks: Number($("jm-max").value),
        judge_notes: $("jm-notes").value.trim(),
      }),
    });
    showBanner(res.ok ? "Judge mark saved." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("jm-csv-btn").addEventListener("click", async () => {
    const f = $("jm-csv-file").files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    const { res, data } = await api("/api/v1/admin/ctf/judge-marks/import", { method: "POST", body: fd });
    showBanner(res.ok ? "Imported " + data.imported_count + " judge mark rows." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("adj-btn").addEventListener("click", async () => {
    const { res, data } = await api("/api/v1/admin/scores/adjust", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        team_id: $("adj-team").value.trim(),
        delta: Number($("adj-delta").value),
        reason: $("adj-reason").value || "Manual adjustment",
      }),
    });
    showBanner(res.ok ? "Score adjusted." : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });

  $("finalise-btn").addEventListener("click", async () => {
    if (!window.confirm("Finalise results and lock the scoreboard?")) return;
    const { res, data } = await api("/api/v1/admin/event/finalise", { method: "POST" });
    showBanner(res.ok ? "Board status: " + data.board_status : ((data && data.error && data.error.message) || "Failed."), res.ok ? "ok" : "err");
  });
})();
