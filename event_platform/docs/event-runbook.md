# Event Runbook — QR Heist x Tech Rush

## 1. Pre-Event Server Setup (Organiser Windows Laptop)

```powershell
cd event_platform
# Generate a random 32+ byte SECRET_KEY (save it for the whole event)
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:COOKIE_SECURE = "false"
$env:PUBLIC_BASE_URL = "http://<LAN_IP>:8000"

# Find your LAN IPv4 address
ipconfig

# Open TCP port 8000 on local Private/Wi-Fi profile (run as Administrator)
netsh advfirewall firewall add rule name="QRHeist-8000" dir=in action=allow protocol=TCP localport=8000

# Start FastAPI (single worker recommended for SQLite WAL)
uv run --no-project --with fastapi --with pydantic --with httpx --with uvicorn --with qrcode --with pyyaml --with python-multipart python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open:
- Organiser Console: `http://<LAN_IP>:8000/admin`
- Projector Board: `http://<LAN_IP>:8000/projector`
- Participant UI: `http://<LAN_IP>:8000/`

## iPhone Participant Guide

1. Join the event using the participant URL in Safari and enter the organiser-issued join code and display name.
2. For a full-screen app-like shortcut, use Safari's **Share** button → **Add to Home Screen**. This is optional; the event works directly in Safari.
3. Scan station QRs with the regular iPhone Camera app. With `PUBLIC_BASE_URL` set to `http://<LAN_IP>:8000`, each printed QR opens Safari with the station code prefilled. Tap **Confirm Scan** after checking the code; it is never submitted automatically on page load. If the QR URL is unavailable, type the printed `STN-01`–`STN-04` code in the Scan QR tab.
4. Use the Camera app to open the LAN URL over HTTP. iPhone Safari may block browser camera access over HTTP, so browser-based camera scanning is optional and not required.

No iOS native app install, App Store listing, TestFlight invitation, or sideloading is needed; the participant experience is the responsive web app.

## 2. Optional Android Dual-Mode APK Build

Browser-only participants do **not** need the APK. To inject the LAN URL into the Android wrapper:

1. Edit `app_src/res/values/strings.xml`:
   ```xml
   <string name="event_server_url">http://<LAN_IP>:8000</string>
   ```
2. Build & sign outside the repo:
   ```powershell
   cmd /c "echo. | apktool b app_src -o %TEMP%\horoqih-dualmode-unsigned.apk"
   java -jar C:\Windows\uber-apk-signer.jar --apks "%TEMP%\horoqih-dualmode-unsigned.apk" --out "%TEMP%\signed"
   ```
   Install `%TEMP%\signed\horoqih-dualmode-aligned-debugSigned.apk` via `adb install -r` or sideload.

## 3. Print Static Station QRs

Log into `/admin` and print the 4 static station PNGs (`STN-01`..`STN-04`) from the **Printable Static Station QRs** grid. Write the short code (`STN-01`..`STN-04`) below each QR as a manual fallback.

## 4. Volunteer Cheatsheet

- **4-phone check-in:** Create a team in `/admin` and hand each member their one-time `XXXX-XXXX` join code.
- **Online / Offline toggle:** Tap `ONLINE EVENT MODE` on the Android app home screen to launch the WebView; tap `Offline` in the top bar to return to built-in offline quizzes.
- **Dead-phone recovery:** In `/admin` → **Participant Availability / Recovery**, enter `participant_id`, select **Reset session + new code**, and give the player the fresh join code. Team progress is preserved.
- **180s cooldown & redraw rule:** Each team has 1 secret assigned device per station. A wrong scan starts a 180s cooldown for that team only. After cooldown, the server redraws an unused teammate (max 2 redraws; the 3rd assignee stays fixed).
- **Tech Rush waves:** Create → Open → Close → Reveal from `/admin`. Use **Redraw** if the selected player is absent.
- **Wi-Fi outage / restart:** Restart `uvicorn` with the **same `SECRET_KEY`**. Sessions and cooldowns persist in SQLite. Back up `data/event_platform.db` every 30 minutes:
  ```powershell
  Copy-Item event_platform\data\event_platform.db "event_platform\data\backup-$(Get-Date -Format HHmm).db"
  ```

## 5. Adding Real Web Challenges & Offline Tooling

- Drop route-only Flask source into `event_platform/ctf_challenges/teams/<slug>/web/participant/` and update checksums in `manifest.yaml`.
- Use `app.services.tooling.run_offline_tool()` only offline as an admin; it mounts **strictly** `ctf_challenges/teams/<team-slug>/<category>/` with `--network none`.

## 6. Post-Event Judging & Finalisation

1. Enter marks in `/admin` → **Post-Event Judge Marks** (single entry or CSV import `team_slug,category,marks,max_marks,judge_notes`, max 512 KB).
2. Click **Finalise Results (Lock Board)** to flip `/projector` from `PROVISIONAL — CTF PENDING JUDGING` to `FINAL STANDINGS`.
3. Download **Export JSON** and **Export CSV** for archival.
