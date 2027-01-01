(function () {
  "use strict";

  const POLL_MS = 5000;
  const FETCH_TIMEOUT_MS = 12000;

  let currentEtag = null;
  let pollTimer = null;
  let serverOffsetMs = 0;
  let cameraStream = null;
  let scanInterval = null;
  let lastState = null;
  let pendingDeepLinkScan = false;

  const $ = (id) => document.getElementById(id);
  const STATION_CODES = new Set(["STN-01", "STN-02", "STN-03", "STN-04"]);

  function extractStationCode(value) {
    const candidate = (value || "").trim();
    if (STATION_CODES.has(candidate.toUpperCase())) return candidate.toUpperCase();
    try {
      const url = new URL(candidate);
      if (
        !["http:", "https:"].includes(url.protocol) ||
        !url.hostname ||
        url.username ||
        url.password ||
        url.pathname !== "/" ||
        url.hash ||
        url.searchParams.getAll("station").length !== 1 ||
        [...url.searchParams.keys()].some((key) => key !== "station")
      ) return null;
      const code = url.searchParams.get("station").toUpperCase();
      return STATION_CODES.has(code) ? code : null;
    } catch (_) {
      return null;
    }
  }

  function getCookie(name) {
    const parts = document.cookie.split(";");
    for (const part of parts) {
      const [k, ...v] = part.trim().split("=");
      if (k === name) return decodeURIComponent(v.join("="));
    }
    return "";
  }

  function uuid() {
    if (crypto && crypto.randomUUID) return crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0;
      const v = c === "x" ? r : (r & 0x3) | 0x8;
      return v.toString(16);
    });
  }

  async function apiFetch(url, opts = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET") {
      headers["X-CSRF-Token"] = getCookie("qrheist_csrf");
    }
    try {
      const res = await fetch(url, Object.assign({}, opts, { headers, signal: controller.signal, credentials: "same-origin" }));
      $("reconnect-banner").classList.add("hidden");
      $("conn-badge").textContent = "Online";
      $("conn-badge").className = "badge ok";
      return res;
    } catch (err) {
      $("reconnect-banner").classList.remove("hidden");
      $("conn-badge").textContent = "Reconnecting";
      $("conn-badge").className = "badge warn";
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  async function ensureCsrf() {
    if (!getCookie("qrheist_csrf")) {
      await apiFetch("/api/v1/auth/csrf");
    }
  }

  function showBanner(el, text, kind) {
    el.textContent = text;
    el.className = "banner " + (kind || "");
    el.classList.remove("hidden");
  }

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function makeEl(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined && text !== null) el.textContent = String(text);
    if (className) el.className = className;
    return el;
  }

  function switchTab(tab) {
    if (tab !== "scan") stopCamera();
    ["mission", "scan", "board"].forEach((t) => {
      $("tab-" + t).classList.toggle("hidden", t !== tab);
    });
    document.querySelectorAll("#bottom-nav button").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    if (tab === "board") loadScoreboard();
  }

  function renderState(state) {
    lastState = state;
    if (state.server_time) {
      serverOffsetMs = Date.parse(state.server_time) - Date.now();
    }
    $("join-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    $("bottom-nav").classList.remove("hidden");
    if (pendingDeepLinkScan) {
      pendingDeepLinkScan = false;
      switchTab("scan");
      $("scan-submit-btn").classList.add("scan-confirm-highlight");
      $("scan-submit-btn").focus({ preventScroll: true });
    }

    $("team-alias").textContent = state.team.alias;
    $("participant-name").textContent = state.participant.display_name || "";
    $("stat-points").textContent = String(state.team.live_points);
    $("stat-rank").textContent = state.team.rank ? "#" + state.team.rank : "—";
    const unlockedCount = (state.stations || []).filter((s) => s.gate_status === "UNLOCKED").length;
    $("stat-unlocked").textContent = unlockedCount + "/4";

    const bStatus = (state.event && state.event.board_status) || "PROVISIONAL";
    $("board-status-badge").textContent = bStatus;
    $("board-status-badge").className = "badge " + (bStatus === "FINAL" ? "ok" : "warn");

    renderWave(state.active_wave);
    renderStations(state.stations || []);
  }

  function renderWave(wave) {
    const card = $("wave-card");
    if (!wave) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    $("wave-status").textContent = wave.role || wave.status || "OPEN";
    $("wave-prompt").textContent = wave.prompt || "Waiting for teammate to answer…";
    $("wave-timer").textContent = wave.closes_at ? "Closes: " + wave.closes_at : "";

    const optsWrap = $("wave-options");
    clearEl(optsWrap);

    if (wave.explanation) {
      optsWrap.appendChild(makeEl("p", "Answer: " + (wave.correct_answer || "") + " — " + wave.explanation, "muted"));
    }

    const canAnswer = wave.can_submit && wave.options && typeof wave.options === "object";
    if (canAnswer) {
      ["A", "B", "C", "D"].forEach((key) => {
        if (!wave.options[key]) return;
        const btn = document.createElement("button");
        btn.className = "mcq-option";
        btn.appendChild(makeEl("span", key, "mcq-key"));
        btn.appendChild(makeEl("span", wave.options[key]));
        btn.addEventListener("click", () => submitWave(wave.wave_id, key, optsWrap));
        optsWrap.appendChild(btn);
      });
    }
  }

  async function submitWave(waveId, answer, optsWrap) {
    optsWrap.querySelectorAll("button").forEach((b) => (b.disabled = true));
    try {
      const res = await apiFetch("/api/v1/waves/" + encodeURIComponent(waveId) + "/submit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answer, idempotency_key: uuid() }),
      });
      const data = await res.json();
      if (!res.ok) {
        showBanner($("wave-feedback"), (data.error && data.error.message) || "Submission failed.", "err");
      } else {
        showBanner($("wave-feedback"), data.is_correct ? "Correct! Points recorded." : "Recorded.", data.is_correct ? "ok" : "warn");
      }
      currentEtag = null;
      await pollState();
    } finally {
      optsWrap.querySelectorAll("button").forEach((b) => (b.disabled = false));
    }
  }

  function renderStations(stations) {
    const list = $("stations-mission-list");
    const boardList = $("board-stations");
    clearEl(list);
    clearEl(boardList);

    stations.forEach((stn) => {
      const row = makeEl("div", "", "card");
      const header = document.createElement("div");
      header.style.cssText = "display:flex;justify-content:space-between;align-items:center;";
      header.appendChild(makeEl("strong", stn.label || stn.station_code));
      const badgeClass = stn.gate_status === "UNLOCKED" ? "ok" : stn.gate_status === "COOLDOWN" ? "warn" : "";
      header.appendChild(makeEl("span", stn.gate_status, "badge " + badgeClass));
      row.appendChild(header);

      const boardRow = document.createElement("div");
      boardRow.style.cssText = "display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #333;";
      boardRow.appendChild(makeEl("span", stn.station_code + " (" + stn.category + ")"));
      boardRow.appendChild(makeEl("span", stn.gate_status, "badge " + badgeClass));
      boardList.appendChild(boardRow);

      if (stn.gate_status === "UNLOCKED" && stn.unlocked_brief_url) {
        const briefBtn = makeEl("button", "Load " + stn.category.toUpperCase() + " Brief");
        const briefOut = makeEl("div", "", "muted small");
        briefBtn.addEventListener("click", async () => {
          briefBtn.disabled = true;
          try {
            const res = await apiFetch(stn.unlocked_brief_url);
            const data = await res.json();
            clearEl(briefOut);
            if (!res.ok) {
              briefOut.textContent = (data.error && data.error.message) || "Unable to load brief.";
              return;
            }
            const pre = makeEl("pre", data.brief_markdown, "mono small");
            pre.style.cssText = "white-space:pre-wrap;background:#000;padding:10px;border-radius:8px;border:1px solid #333;";
            briefOut.appendChild(pre);
            (data.files || []).forEach((fname) => {
              const link = makeEl("a", "Download: " + fname, "btn");
              link.href = "/api/v1/ctf/" + encodeURIComponent(stn.category) + "/files/" + encodeURIComponent(fname);
              briefOut.appendChild(link);
            });
          } finally {
            briefBtn.disabled = false;
          }
        });
        row.appendChild(briefBtn);
        row.appendChild(briefOut);

        const flagInput = document.createElement("input");
        flagInput.placeholder = "Flag or solve note for " + stn.category;
        flagInput.style.marginTop = "10px";
        const flagBtn = makeEl("button", "Submit " + stn.category.toUpperCase() + " Flag / Note", "primary");
        const flagStatus = makeEl("div", "", "banner hidden");
        flagBtn.addEventListener("click", async () => {
          const val = flagInput.value.trim();
          if (!val) return;
          flagBtn.disabled = true;
          try {
            const res = await apiFetch("/api/v1/ctf/" + encodeURIComponent(stn.category) + "/submit", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ flag_or_note: val, idempotency_key: uuid() }),
            });
            const data = await res.json();
            if (!res.ok) {
              showBanner(flagStatus, (data.error && data.error.message) || "Submit failed.", "err");
            } else {
              showBanner(flagStatus, "Status: " + data.status, "ok");
              flagInput.value = "";
            }
          } finally {
            flagBtn.disabled = false;
          }
        });
        row.appendChild(flagInput);
        row.appendChild(flagBtn);
        row.appendChild(flagStatus);
      }

      list.appendChild(row);
    });
  }

  async function pollState() {
    if (document.hidden) return;
    try {
      const headers = currentEtag ? { "If-None-Match": currentEtag } : {};
      const res = await apiFetch("/api/v1/me/state", { headers });
      if (res.status === 304) return;
      if (res.status === 401) {
        $("join-view").classList.remove("hidden");
        $("app-view").classList.add("hidden");
        $("bottom-nav").classList.add("hidden");
        return;
      }
      if (!res.ok) return;
      currentEtag = res.headers.get("ETag") || currentEtag;
      const state = await res.json();
      renderState(state);
    } catch (_) {
      // reconnect banner handled in apiFetch
    }
  }

  async function loadScoreboard() {
    try {
      const res = await apiFetch("/api/v1/scoreboard");
      if (!res.ok) return;
      const data = await res.json();
      $("board-tab-status").textContent = data.board_status;
      $("board-tab-status").className = "badge " + (data.board_status === "FINAL" ? "ok" : "warn");
      const tbody = $("board-rows");
      clearEl(tbody);
      (data.standings || []).forEach((s) => {
        const tr = document.createElement("tr");
        tr.appendChild(makeEl("td", s.rank));
        tr.appendChild(makeEl("td", s.team_alias));
        tr.appendChild(makeEl("td", s.live_points));
        tr.appendChild(makeEl("td", data.board_status === "FINAL" ? s.ctf_marks : "—"));
        tr.appendChild(makeEl("td", s.total_points));
        tbody.appendChild(tr);
      });
    } catch (_) {}
  }

  async function submitScan(code) {
    const clean = extractStationCode(code);
    if (!clean) {
      showBanner($("scan-result"), "Enter a station code such as STN-01 or scan its station QR.", "err");
      return;
    }
    $("station-code-input").value = clean;
    const btn = $("scan-submit-btn");
    btn.disabled = true;
    try {
      const deviceRegId = (lastState && lastState.participant && lastState.participant.device_reg_id) || "";
      const res = await apiFetch("/api/v1/qr/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ station_code: clean, device_reg_id: deviceRegId }),
      });
      const data = await res.json();
      const verdict = data.verdict || (data.error && data.error.code) || "ERROR";
      if (verdict === "UNLOCKED" || verdict === "ALREADY_UNLOCKED") {
        showBanner($("scan-result"), verdict + " — " + clean, "ok");
        currentEtag = null;
        await pollState();
      } else if (verdict === "COOLDOWN") {
        showBanner($("scan-result"), "COOLDOWN active. Wait before scanning again.", "warn");
        if (data.cooldown_until) {
          $("scan-cooldown").textContent = "Cooldown until: " + data.cooldown_until;
          $("scan-cooldown").classList.remove("hidden");
        }
      } else {
        showBanner($("scan-result"), (data.error && data.error.message) || verdict, "err");
      }
    } finally {
      btn.disabled = false;
    }
  }

  function stopCamera() {
    if (scanInterval) {
      clearInterval(scanInterval);
      scanInterval = null;
    }
    if (cameraStream) {
      cameraStream.getTracks().forEach((t) => t.stop());
      cameraStream = null;
    }
    $("qr-video").classList.add("hidden");
    $("camera-toggle-btn").textContent = "Open Camera";
  }

  async function toggleCamera() {
    if (cameraStream) {
      stopCamera();
      return;
    }
    if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      $("camera-note").textContent = "Camera QR detection unavailable in this browser. Use manual station code below.";
      $("camera-note").classList.remove("hidden");
      return;
    }
    try {
      cameraStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      const video = $("qr-video");
      video.srcObject = cameraStream;
      await video.play();
      video.classList.remove("hidden");
      $("camera-toggle-btn").textContent = "Close Camera";
      const detector = new BarcodeDetector({ formats: ["qr_code"] });
      scanInterval = setInterval(async () => {
        if (!cameraStream) return;
        try {
          const codes = await detector.detect(video);
          if (codes.length > 0 && codes[0].rawValue) {
            stopCamera();
            const stationCode = extractStationCode(codes[0].rawValue);
            if (stationCode) {
              $("station-code-input").value = stationCode;
              await submitScan(stationCode);
            } else {
              showBanner($("scan-result"), "This QR does not contain a valid station code.", "err");
            }
          }
        } catch (_) {}
      }, 450);
    } catch (_) {
      $("camera-note").textContent = "Camera permission denied. Use manual station code below.";
      $("camera-note").classList.remove("hidden");
    }
  }

  $("join-btn").addEventListener("click", async () => {
    const btn = $("join-btn");
    btn.disabled = true;
    try {
      await ensureCsrf();
      const res = await apiFetch("/api/v1/auth/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          join_code: $("join-code").value.trim().toUpperCase(),
          display_name: $("display-name").value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        showBanner($("global-banner"), (data.error && data.error.message) || "Check-in failed.", "err");
        return;
      }
      $("global-banner").classList.add("hidden");
      currentEtag = null;
      await pollState();
    } finally {
      btn.disabled = false;
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/v1/auth/logout", { method: "POST" });
    } catch (_) {}
    currentEtag = null;
    $("join-view").classList.remove("hidden");
    $("app-view").classList.add("hidden");
    $("bottom-nav").classList.add("hidden");
  });

  $("camera-toggle-btn").addEventListener("click", toggleCamera);
  $("scan-submit-btn").addEventListener("click", () => submitScan($("station-code-input").value));
  $("station-code-input").addEventListener("input", () => {
    $("scan-submit-btn").classList.remove("scan-confirm-highlight");
  });

  document.querySelectorAll("#bottom-nav button").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && lastState) pollState();
  });

  const initialUrl = new URL(window.location.href);
  const deepLinkValues = initialUrl.searchParams.getAll("station");
  if (initialUrl.searchParams.has("station")) {
    if (deepLinkValues.length === 1) {
      const stationCode = extractStationCode(deepLinkValues[0]);
      if (stationCode) {
        $("station-code-input").value = stationCode;
        pendingDeepLinkScan = true;
      }
    }
    window.history.replaceState({}, "", initialUrl.pathname + initialUrl.hash);
  }
  if (!("BarcodeDetector" in window) || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    $("scan-helper").textContent =
      "On iPhone, scan the station QR with your regular Camera app or type the code below.";
  }

  pollState();
  pollTimer = setInterval(pollState, POLL_MS);
})();
