#!/usr/bin/env python3
"""Lightweight local HTTP status UI for couch.sh."""

import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from urllib.parse import urlparse

DEFAULT_HOST = "mini"
DEFAULT_SERVICES = "strawn:3004 api:8000 rig:8080 flow:3002"
DEFAULT_PROXY = "tailscale:1337"
DEFAULT_AWAKE = "8h"
POLL_SECONDS = 15

SERVICE_DESCS = {
    "up": ("up", "up", ""),
    "off": ("off", "not running", ""),
    "slow": ("warn", "not answering", "accepted the connection, no reply within 8s"),
    "wedged": ("down", "dropping connections", "listening but resetting them, likely wedged"),
}

HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>couch</title>
<style>
  :root {
    --bg: #ffffff;
    --card: #f6f8fa;
    --border: #d0d7de;
    --text: #1f2328;
    --muted: #656d76;
    --green: #1a7f37;
    --red: #cf222e;
    --yellow: #9a6700;
    --gray: #8c959f;
    --accent: #0969da;
    --btn-bg: #ffffff;
    --btn-hover: #f3f4f6;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0d1117;
      --card: #161b22;
      --border: #30363d;
      --text: #e6edf3;
      --muted: #8b949e;
      --green: #3fb950;
      --red: #f85149;
      --yellow: #d29922;
      --gray: #6e7681;
      --accent: #58a6ff;
      --btn-bg: #21262d;
      --btn-hover: #30363d;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 24px 16px 48px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    font-size: 14px;
    line-height: 1.5;
  }
  .wrap { max-width: 780px; margin: 0 auto; }
  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 18px;
  }
  .title { display: flex; align-items: baseline; gap: 8px; }
  .title h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: -0.01em; }
  .title .host { color: var(--muted); font-family: var(--mono); font-size: 13px; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; }
  button {
    appearance: none;
    border: 1px solid var(--border);
    background: var(--btn-bg);
    color: var(--text);
    border-radius: 6px;
    padding: 5px 11px;
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
  }
  button:hover:not(:disabled) { background: var(--btn-hover); }
  button:disabled { opacity: 0.5; cursor: default; }
  button.danger { color: var(--red); }
  .flash {
    min-height: 20px;
    margin-bottom: 10px;
    font-size: 12.5px;
    color: var(--muted);
  }
  .flash.warn { color: var(--yellow); }
  .flash.err { color: var(--red); }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 14px;
  }
  .row {
    display: grid;
    grid-template-columns: 18px 92px 1fr auto;
    align-items: baseline;
    gap: 8px;
    padding: 5px 0;
  }
  .row + .row { border-top: 1px solid color-mix(in srgb, var(--border) 55%, transparent); }
  .sub {
    grid-column: 3 / -1;
    font-size: 12.5px;
    color: var(--muted);
    margin-top: -2px;
    word-break: break-word;
  }
  .glyph { font-family: var(--mono); text-align: center; font-size: 13px; }
  .g-up { color: var(--green); }
  .g-down { color: var(--red); }
  .g-warn, .g-wait { color: var(--yellow); }
  .g-off, .g-unknown { color: var(--gray); }
  .name { font-weight: 600; }
  .mono { font-family: var(--mono); }
  .muted { color: var(--muted); }
  .warn-text { color: var(--yellow); }
  .svc-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
  .svc-link {
    font-family: var(--mono);
    font-size: 13px;
    color: var(--accent);
    text-decoration: none;
  }
  .svc-link:hover { text-decoration: underline; }
  .right { color: var(--muted); font-size: 12.5px; white-space: nowrap; }
  .meta-line {
    padding-top: 6px;
    padding-left: 26px;
    font-size: 12.5px;
    color: var(--muted);
  }
  .events-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 8px;
  }
  .events-head h2 { margin: 0; font-size: 13px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .filter {
    border: 1px solid var(--border);
    background: var(--bg);
    color: var(--text);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 12.5px;
    width: 190px;
  }
  .events {
    font-family: var(--mono);
    font-size: 12px;
    max-height: 360px;
    overflow-y: auto;
  }
  .day { font-weight: 700; margin: 10px 0 4px; font-family: inherit; font-size: 12.5px; }
  .day:first-child { margin-top: 0; }
  .ev { display: grid; grid-template-columns: 64px 16px 1fr; gap: 6px; padding: 2px 0; }
  .ev-time { color: var(--muted); }
  @media (max-width: 560px) {
    .row { grid-template-columns: 18px 76px 1fr; }
    .right { grid-column: 3; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="title">
      <h1>couch</h1>
      <span class="host" id="host"></span>
    </div>
    <div class="actions">
      <button id="btn-reconnect">Reconnect</button>
      <button id="btn-check">Check now</button>
      <button id="btn-awake">Awake</button>
      <button id="btn-toggle">Start</button>
    </div>
  </header>

  <div class="flash" id="flash"></div>

  <section class="card" id="links-card"></section>

  <section class="card" id="services-card"></section>

  <section class="card">
    <div class="events-head">
      <h2>Recent Events</h2>
      <input class="filter" id="filter" type="search" placeholder="Filter events...">
    </div>
    <div class="events" id="events"></div>
  </section>
</div>

<script>
const TOKEN = __TOKEN__;
const GLYPHS = { up: "●", down: "✕", warn: "▲", wait: "◌", off: "○", unknown: "·" };
const ICON_COLORS = { up: "#2da44e", warn: "#d29922", down: "#cf222e", off: "#8c959f" };

let lastData = null;
let confirmStop = false;
let flashMsg = "";
let flashKind = "";
let flashUntil = 0;

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
}

function dur(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, "0")}s`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ${String(Math.floor((sec % 3600) / 60)).padStart(2, "0")}m`;
  return `${Math.floor(sec / 86400)}d ${Math.floor((sec % 86400) / 3600)}h`;
}

function clockOf(epoch) {
  if (!epoch) return "";
  const d = new Date(epoch * 1000);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

function untilText(epoch, now) {
  const d = new Date(epoch * 1000);
  const n = new Date(now * 1000);
  const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  if (d.toDateString() === n.toDateString()) return hm;
  return d.toLocaleDateString([], { weekday: "short" }) + " " + hm;
}

function fmtMs(ms) {
  if (ms === null || ms === undefined) return "";
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

function setFlash(msg, secs = 4, kind = "") {
  flashMsg = msg;
  flashKind = kind;
  flashUntil = Date.now() + secs * 1000;
  renderFlash();
}

function renderFlash() {
  const el = document.getElementById("flash");
  if (Date.now() < flashUntil && flashMsg) {
    el.textContent = flashMsg;
    el.className = "flash" + (flashKind ? " " + flashKind : "");
  } else {
    el.textContent = "";
    el.className = "flash";
  }
}

function setFavicon(kind, titlePrefix) {
  const color = ICON_COLORS[kind] || ICON_COLORS.off;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" fill="${color}"/></svg>`;
  let link = document.querySelector("link[rel='icon']");
  if (!link) {
    link = document.createElement("link");
    link.rel = "icon";
    document.head.appendChild(link);
  }
  link.href = "data:image/svg+xml," + encodeURIComponent(svg);
  if (lastData) document.title = `${titlePrefix} couch · ${lastData.host}`;
}

function linkRowHtml(name, link, host, note, running, now) {
  let kind = "off", text = "not running", right = "", sub = "";
  if (running) {
    if (link.state === "up") {
      kind = "up";
      text = `up for ${dur(now - link.since)}`;
    } else if (link.state === "down") {
      kind = "down";
      text = `down for ${dur(now - link.down_since)}, retrying`;
      if (link.retry_at > now) text += ` in ${link.retry_at - now}s`;
    } else if (link.state === "none") {
      kind = "off";
      text = "not started; couch restart starts it";
    } else {
      kind = "wait";
      text = `connecting to ${host}`;
      if (link.attempt > 1) text += `, down for ${dur(now - link.down_since)}`;
    }
    const notes = [];
    if (note) notes.push(note);
    if (link.drops > 0) notes.push(`dropped ${link.drops}× since ${clockOf(link.started)}`);
    right = notes.join(" · ");
    if (link.state !== "up" && link.reason) sub = link.reason;
  }
  return `
    <div class="row">
      <span class="glyph g-${kind}">${GLYPHS[kind]}</span>
      <span class="name">${esc(name)}</span>
      <span>${esc(text)}</span>
      <span class="right">${esc(right)}</span>
      ${sub ? `<div class="sub">${esc(sub)}</div>` : ""}
    </div>`;
}

function render(d) {
  lastData = d;
  const now = d.now;
  document.getElementById("host").textContent = "· " + d.host;

  document.getElementById("btn-reconnect").disabled = !d.running;
  document.getElementById("btn-check").disabled = !d.running;
  const awakeBtn = document.getElementById("btn-awake");
  awakeBtn.textContent = d.awake.active ? "Awake off" : `Awake ${d.awake.default}`;
  const toggleBtn = document.getElementById("btn-toggle");
  if (!d.running) {
    confirmStop = false;
    toggleBtn.textContent = "Start";
    toggleBtn.className = "";
  } else if (confirmStop) {
    toggleBtn.textContent = "Confirm stop";
    toggleBtn.className = "danger";
  } else {
    toggleBtn.textContent = "Stop";
    toggleBtn.className = "";
  }

  // Links + awake card
  const modeNote = d.running ? (d.mode === "launchd" ? "in the background" : `foreground, pid ${d.pid}`) : "";
  let linksHtml = linkRowHtml("tunnel", d.tunnel, d.host, modeNote, d.running, now);
  if (d.proxy.configured) {
    linksHtml += linkRowHtml("proxy", d.proxy, d.proxy.host, `socks :${d.proxy.port} through ${d.proxy.host}`, d.running, now);
  }
  if (d.awake.active) {
    linksHtml += `
      <div class="row">
        <span class="glyph g-up">${GLYPHS.up}</span>
        <span class="name">awake</span>
        <span>until ${esc(untilText(d.awake.until, now))}</span>
        <span class="right">${esc(dur(d.awake.until - now))} left</span>
      </div>`;
  } else {
    linksHtml += `
      <div class="row">
        <span class="glyph g-off">${GLYPHS.off}</span>
        <span class="name">awake</span>
        <span class="muted">no, the Mac sleeps as usual</span>
        <span class="right"></span>
      </div>`;
  }
  document.getElementById("links-card").innerHTML = linksHtml;

  // Services card
  const age = d.health.checked ? now - d.health.checked : 0;
  const fresh = d.health.checked > 0 && age <= (POLL_SECONDS_JS * 3 + 20);
  const stale = !fresh || d.health.reach === "lost";
  let svcHtml = "";
  for (const s of d.services) {
    const gKind = stale ? "unknown" : s.kind;
    let status = s.text;
    if (s.key === "up" && s.ms !== null) status = `up · ${fmtMs(s.ms)}`;
    const right = (!stale && s.since > 0) ? `for ${dur(now - s.since)}` : "";
    svcHtml += `
      <div class="row">
        <span class="glyph g-${gKind}">${GLYPHS[gKind] || GLYPHS.unknown}</span>
        <span class="name">${esc(s.name)}</span>
        <span class="svc-main">
          <a class="svc-link" href="${esc(s.url)}" target="_blank" rel="noopener">:${s.lport}</a>
          <span class="${stale ? "muted" : ""}">${esc(status)}</span>
        </span>
        <span class="right">${esc(right)}</span>
        ${s.why ? `<div class="sub">${esc(s.why)}</div>` : ""}
      </div>`;
  }
  let meta = "";
  if (d.health.checked === 0) {
    if (d.running) meta = `<div class="meta-line">checking…</div>`;
  } else if (d.health.reach === "lost" && !d.running) {
    meta = `<div class="meta-line warn-text">can't reach ${esc(d.host)} over ssh</div>`;
  } else if (d.health.reach === "lost") {
    meta = `<div class="meta-line warn-text">can't reach ${esc(d.host)} over ssh since ${esc(clockOf(d.health.reach_since))}; showing last known state</div>`;
  } else if (!fresh) {
    meta = `<div class="meta-line ${d.running ? "warn-text" : ""}">last checked ${dur(age)} ago${d.running ? "" : ", while it was running"}</div>`;
  } else {
    meta = `<div class="meta-line">checked ${dur(age)} ago</div>`;
  }
  document.getElementById("services-card").innerHTML = svcHtml + meta;

  // Overall status icon
  if (!d.running) setFavicon("off", "○");
  else if (d.tunnel.state === "down") setFavicon("down", "✕");
  else if (d.tunnel.state !== "up" || stale || d.services.some(s => s.key === "slow" || s.key === "wedged")) setFavicon("warn", "▲");
  else setFavicon("up", "●");

  // Events
  const q = document.getElementById("filter").value.trim().toLowerCase();
  const evBox = document.getElementById("events");
  const today = d.today;
  const filtered = d.events.filter(e => !q || e.msg.toLowerCase().includes(q) || e.kind.toLowerCase().includes(q));
  let evHtml = "";
  let lastDay = "";
  for (let i = filtered.length - 1; i >= 0; i--) {
    const e = filtered[i];
    if (e.day !== lastDay) {
      if (lastDay !== "" || e.day !== today) {
        evHtml += `<div class="day">${esc(e.day === today ? "today" : e.day_label)}</div>`;
      }
      lastDay = e.day;
    }
    evHtml += `
      <div class="ev">
        <span class="ev-time">${esc(e.time)}</span>
        <span class="glyph g-${esc(e.kind)}">${GLYPHS[e.kind] || "·"}</span>
        <span>${esc(e.msg)}</span>
      </div>`;
  }
  evBox.innerHTML = evHtml || `<div class="muted">No matching events.</div>`;
  renderFlash();
}

const POLL_SECONDS_JS = 15;

async function postAction(path, body = {}) {
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Couch-Token": TOKEN },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      setFlash(data.error || "action failed", 5, "err");
    } else if (data.message) {
      setFlash(data.message, 4);
    }
  } catch (err) {
    setFlash("could not reach couch web server", 5, "err");
  }
  await refresh();
}

async function refresh() {
  try {
    const res = await fetch("/api/status", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    render(data);
  } catch (_) {}
}

document.getElementById("btn-reconnect").addEventListener("click", () => postAction("/api/reconnect"));
document.getElementById("btn-check").addEventListener("click", () => postAction("/api/check"));
document.getElementById("btn-awake").addEventListener("click", () => {
  const val = lastData && lastData.awake.active ? "off" : (lastData ? lastData.awake.default : "8h");
  postAction("/api/awake", { value: val });
});
document.getElementById("btn-toggle").addEventListener("click", () => {
  if (!lastData || !lastData.running) {
    setFlash("starting tunnel…", 10);
    postAction("/api/start");
  } else if (!confirmStop) {
    confirmStop = true;
    render(lastData);
    setTimeout(() => { if (confirmStop) { confirmStop = false; if (lastData) render(lastData); } }, 4000);
  } else {
    confirmStop = false;
    postAction("/api/stop");
  }
});
document.getElementById("filter").addEventListener("input", () => { if (lastData) render(lastData); });

refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""


def parse_services(raw):
    items = []
    for entry in raw.split():
        parts = entry.split(":")
        if len(parts) == 2:
            name, port = parts
            items.append((name, int(port), int(port)))
        elif len(parts) >= 3:
            name, lport, rport = parts[0], parts[1], parts[-1]
            items.append((name, int(lport), int(rport)))
    return items


def read_kv(path):
    out = {
        "state": "none",
        "since": 0,
        "started": 0,
        "mode": "",
        "attempt": 0,
        "down_since": 0,
        "retry_at": 0,
        "drops": 0,
        "reason": "",
    }
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k in ("since", "started", "attempt", "down_since", "retry_at", "drops"):
                    try:
                        out[k] = int(v)
                    except ValueError:
                        out[k] = 0
                elif k in out:
                    out[k] = v
    except OSError:
        pass
    return out


def process_matches(pid, needle):
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        res = subprocess.run(
            ["ps", "-ww", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
        return needle in res.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def running_pid(state_dir):
    try:
        with open(os.path.join(state_dir, "pid"), "r", encoding="utf-8") as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return None
    return pid if process_matches(pid, "couch") else None


def awake_state(state_dir, default_awake):
    until = 0
    active = False
    try:
        with open(os.path.join(state_dir, "awake"), "r", encoding="utf-8") as f:
            parts = f.read().strip().split()
            if len(parts) >= 2:
                pid = int(parts[0])
                until = int(parts[1])
                res = subprocess.run(
                    ["ps", "-o", "comm=", "-p", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=1,
                    check=False,
                )
                if "caffeinate" in res.stdout:
                    os.kill(pid, 0)
                    active = True
    except (OSError, ValueError, subprocess.SubprocessError):
        active = False
    return {"active": active, "until": until if active else 0, "default": default_awake}


def read_health(state_dir, services):
    checked = 0
    reach = "unknown"
    reach_since = 0
    by_name = {}
    try:
        with open(os.path.join(state_dir, "health"), "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.strip().split()
                if not parts:
                    continue
                if parts[0] == "checked" and len(parts) >= 2:
                    checked = int(parts[1])
                elif parts[0] == "reach" and len(parts) >= 3:
                    reach = parts[1]
                    reach_since = int(parts[2])
                elif parts[0] == "svc" and len(parts) >= 5:
                    ms = None if parts[4] == "-" else int(parts[4])
                    by_name[parts[1]] = (parts[2], int(parts[3]), ms)
    except (OSError, ValueError):
        pass

    svc_rows = []
    for name, lport, rport in services:
        key, since, ms = by_name.get(name, ("unknown", 0, None))
        kind, text, why = SERVICE_DESCS.get(key, ("unknown", "unknown", ""))
        svc_rows.append(
            {
                "name": name,
                "lport": lport,
                "rport": rport,
                "url": f"http://localhost:{lport}",
                "key": key,
                "kind": kind,
                "text": text,
                "why": why,
                "since": since,
                "ms": ms,
            }
        )
    return {"checked": checked, "reach": reach, "reach_since": reach_since}, svc_rows


def read_events(state_dir, limit=120):
    path = os.path.join(state_dir, "events.log")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    events = []
    for raw in lines:
        parts = raw.rstrip("\n").split(" ", 3)
        if len(parts) < 4:
            continue
        day, tm, kind, msg = parts
        try:
            day_label = datetime.strptime(day, "%Y-%m-%d").strftime("%a %b %-d")
        except ValueError:
            day_label = day
        events.append({"day": day, "day_label": day_label, "time": tm, "kind": kind, "msg": msg})
    return events


def build_status(cfg):
    state_dir = cfg["state_dir"]
    pid = running_pid(state_dir)
    tunnel = read_kv(os.path.join(state_dir, "tunnel"))
    proxy_kv = read_kv(os.path.join(state_dir, "proxy"))
    proxy_kv["configured"] = bool(cfg["proxy"])
    proxy_kv["host"] = cfg["proxy_host"]
    proxy_kv["port"] = cfg["proxy_port"]
    health, services = read_health(state_dir, cfg["services"])
    return {
        "host": cfg["host"],
        "now": int(time.time()),
        "today": datetime.now().strftime("%Y-%m-%d"),
        "running": pid is not None,
        "pid": pid,
        "mode": tunnel["mode"],
        "tunnel": tunnel,
        "proxy": proxy_kv,
        "awake": awake_state(state_dir, cfg["awake_default"]),
        "health": health,
        "services": services,
        "events": read_events(state_dir),
    }


def make_handler(cfg):
    html_bytes = HTML_PAGE.replace("__TOKEN__", json.dumps(cfg["token"])).encode("utf-8")
    allowed_hosts = {f"{cfg['bind_host']}:{cfg['port']}", f"localhost:{cfg['port']}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def send_json(self, code, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def check_csrf(self):
            host = self.headers.get("Host", "")
            if host not in allowed_hosts:
                self.send_json(403, {"error": "invalid host"})
                return False
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.netloc not in allowed_hosts:
                    self.send_json(403, {"error": "invalid origin"})
                    return False
            if self.headers.get("X-Couch-Token") != cfg["token"]:
                self.send_json(403, {"error": "missing or invalid token"})
                return False
            return True

        def read_json_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return {}
            if length <= 0 or length > 4096:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {}

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
            elif path == "/api/status":
                self.send_json(200, build_status(cfg))
            else:
                self.send_json(404, {"error": "not found"})

        def do_POST(self):
            if not self.check_csrf():
                return
            path = urlparse(self.path).path
            body = self.read_json_body()
            env = os.environ.copy()
            env["COUCH_STATE_DIR"] = cfg["state_dir"]

            if path == "/api/reconnect":
                pid = running_pid(cfg["state_dir"])
                if not pid:
                    self.send_json(409, {"error": "couch is not running"})
                    return
                os.kill(pid, signal.SIGUSR1)
                self.send_json(200, {"message": "reconnecting…"})
            elif path == "/api/check":
                pid = running_pid(cfg["state_dir"])
                if not pid:
                    self.send_json(409, {"error": "couch is not running"})
                    return
                os.kill(pid, signal.SIGUSR2)
                self.send_json(200, {"message": "checking…"})
            elif path == "/api/awake":
                val = str(body.get("value") or cfg["awake_default"])
                res = subprocess.run(
                    [cfg["couch"], "awake", val],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=10,
                    check=False,
                )
                if res.returncode != 0:
                    err = (res.stderr or res.stdout).strip() or "awake failed"
                    self.send_json(400, {"error": err})
                    return
                msg = (res.stdout.strip().splitlines() or ["updated"])[0]
                self.send_json(200, {"message": msg})
            elif path in ("/api/start", "/api/stop"):
                cmd = "start" if path.endswith("start") else "stop"
                res = subprocess.run(
                    [cfg["couch"], cmd],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=30,
                    check=False,
                )
                if res.returncode != 0:
                    err = (res.stderr or res.stdout).strip() or f"{cmd} failed"
                    self.send_json(500, {"error": err})
                    return
                msg = (res.stdout.strip().splitlines() or [cmd])[0]
                self.send_json(200, {"message": msg})
            else:
                self.send_json(404, {"error": "not found"})

    return Handler


def cleanup_web_file(web_file):
    try:
        with open(web_file, "r", encoding="utf-8") as f:
            parts = f.read().strip().split()
        if parts and int(parts[0]) == os.getpid():
            os.remove(web_file)
    except (OSError, ValueError):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3099)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--couch", required=True)
    args = parser.parse_args()

    proxy = os.environ.get("COUCH_PROXY", DEFAULT_PROXY)
    if proxy == "off":
        proxy = ""
    proxy_host, _, proxy_port = proxy.rpartition(":") if ":" in proxy else ("", "", "")

    cfg = {
        "bind_host": args.host,
        "port": args.port,
        "state_dir": args.state_dir,
        "couch": args.couch,
        "host": os.environ.get("COUCH_HOST", DEFAULT_HOST),
        "services": parse_services(os.environ.get("COUCH_SERVICES", DEFAULT_SERVICES)),
        "proxy": proxy,
        "proxy_host": proxy_host,
        "proxy_port": proxy_port,
        "awake_default": os.environ.get("COUCH_AWAKE", DEFAULT_AWAKE),
        "token": secrets.token_urlsafe(24),
    }

    os.makedirs(args.state_dir, exist_ok=True)
    web_file = os.path.join(args.state_dir, "web")

    server = ThreadingHTTPServer((args.host, args.port), make_handler(cfg))
    tmp_file = f"{web_file}.{os.getpid()}"
    with open(tmp_file, "w", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {args.port}\n")
    os.replace(tmp_file, web_file)

    def handle_sig(_signum, _frame):
        cleanup_web_file(web_file)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        cleanup_web_file(web_file)


if __name__ == "__main__":
    main()
