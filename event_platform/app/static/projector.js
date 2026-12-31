(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function makeCell(text, cls) {
    const td = document.createElement("td");
    td.textContent = String(text);
    if (cls) td.className = cls;
    return td;
  }

  async function refresh() {
    try {
      const res = await fetch("/api/v1/scoreboard", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();

      const statusEl = $("proj-status");
      if (data.board_status === "FINAL") {
        statusEl.textContent = "FINAL STANDINGS";
        statusEl.className = "badge ok proj-status";
      } else {
        statusEl.textContent = "PROVISIONAL — CTF PENDING JUDGING";
        statusEl.className = "badge warn proj-status";
      }

      const wave = data.active_wave_summary;
      $("proj-wave").textContent = wave
        ? "Active Wave: " + wave.wave_id + " (" + wave.status + (wave.topic ? " · " + wave.topic : "") + ")"
        : "No active wave";

      const tbody = $("proj-rows");
      while (tbody.firstChild) tbody.removeChild(tbody.firstChild);

      (data.standings || []).forEach((s) => {
        const tr = document.createElement("tr");
        tr.appendChild(makeCell("#" + s.rank, "rank-cell"));
        tr.appendChild(makeCell(s.team_alias));
        tr.appendChild(makeCell(s.stations_unlocked + "/4"));
        tr.appendChild(makeCell(s.first_blood_count > 0 ? "★ " + s.first_blood_count : "—"));
        tr.appendChild(makeCell(s.live_points));
        tr.appendChild(makeCell(data.board_status === "FINAL" ? s.ctf_marks : "PENDING"));
        tr.appendChild(makeCell(s.total_points));
        tbody.appendChild(tr);
      });
    } catch (_) {}
  }

  refresh();
  setInterval(refresh, 5000);
})();
