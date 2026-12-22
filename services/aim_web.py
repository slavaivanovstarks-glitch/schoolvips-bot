"""Встроенный Telegram Mini App «CS 1.6 Aim-Тир» (60fps HTML5 Canvas + aiohttp API)."""

from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from aiohttp import web

AIM_ROUND_SECONDS = 30


@dataclass
class AimResult:
    user_id: int
    user_name: str
    score: int
    hits: int
    headshots: int
    misses: int
    hostages_hit: int
    accuracy: int
    avg_reaction_ms: int
    max_combo: int


@dataclass
class AimSession:
    token: str
    room_id: str
    chat_id: int
    user_id: int
    user_name: str
    seed: int
    deadline_ts: float
    on_submit: Callable[[AimResult], Awaitable[bool]]
    submitted: bool = False


_AIM_SESSIONS: dict[str, AimSession] = {}


def register_aim_session(session: AimSession) -> None:
    _AIM_SESSIONS[session.token] = session


def unregister_aim_room(room_id: str) -> None:
    stale = [tok for tok, s in _AIM_SESSIONS.items() if s.room_id == room_id]
    for tok in stale:
        _AIM_SESSIONS.pop(tok, None)


def get_aim_session(token: str) -> AimSession | None:
    return _AIM_SESSIONS.get(token)


def sanitize_aim_payload(user_id: int, user_name: str, payload: dict) -> AimResult:
    """Проверить и нормализовать результаты стрельбы (базовая анти-чит защита от подделки)."""
    hits = max(0, min(150, int(payload.get("hits") or 0)))
    headshots = max(0, min(hits, int(payload.get("headshots") or 0)))
    misses = max(0, min(300, int(payload.get("misses") or 0)))
    hostages_hit = max(0, min(40, int(payload.get("hostages_hit") or 0)))
    max_combo = max(0, min(hits, int(payload.get("max_combo") or 0)))
    avg_react = max(120, min(5000, int(payload.get("avg_reaction_ms") or 0))) if hits > 0 else 0

    raw_score = int(payload.get("score") or 0)
    # Максимально возможный теоретический потолок при данном числе попаданий
    max_possible = hits * 450 + headshots * 150
    score = max(0, min(raw_score, max_possible))

    total_shots = hits + misses + hostages_hit
    accuracy = int(round((hits / total_shots) * 100)) if total_shots > 0 else 0

    return AimResult(
        user_id=user_id,
        user_name=user_name,
        score=score,
        hits=hits,
        headshots=headshots,
        misses=misses,
        hostages_hit=hostages_hit,
        accuracy=accuracy,
        avg_reaction_ms=avg_react,
        max_combo=max_combo,
    )


_AIM_STATUS_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CS 1.6 Aim-Тир — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#10141c; color:#f3f6ff; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; padding:20px; text-align:center; }
  .card { background:#1a2230; border:1px solid #2e3d57; border-radius:18px; padding:26px; max-width:360px; width:100%; }
  button { margin-top:16px; width:100%; padding:12px; border:none; border-radius:12px; background:#f59e0b; color:#111; font-weight:800; font-size:15px; cursor:pointer; }
</style>
</head>
<body>
  <div class="card">
    <div style="font-size:44px">🎯</div>
    <h2>__TITLE__</h2>
    <p style="color:#a9b8d4;font-size:14px">__BODY__</p>
    <button onclick="if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.close();}else{window.close();}">Вернуться в беседу</button>
  </div>
  <script>if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.ready();Telegram.WebApp.expand();}</script>
</body>
</html>"""


_AIM_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>CS 1.6 Aim-Тир — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; user-select:none; }
  body {
    margin:0; padding:0; background:#0d1118; color:#f1f5ff;
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
    overflow-x:hidden;
  }
  .wrap { max-width:680px; margin:0 auto; padding:10px; display:flex; flex-direction:column; gap:8px; }
  .hud {
    display:grid; grid-template-columns:repeat(4, 1fr); gap:6px;
    background:#171f2e; border:1px solid #2a3750; border-radius:14px; padding:8px;
  }
  .stat { text-align:center; background:#101723; border-radius:10px; padding:6px 4px; }
  .stat .lbl { font-size:10px; color:#8698b8; text-transform:uppercase; }
  .stat .val { font-size:16px; font-weight:800; font-variant-numeric:tabular-nums; }
  .val.gold { color:#fbbf24; }
  .val.green { color:#4ade80; }
  .val.red { color:#fb7185; }

  .arena-box {
    position:relative; width:100%; aspect-ratio:4/3;
    background:#121a26; border:2px solid #2e3e5c; border-radius:14px; overflow:hidden;
    box-shadow:0 10px 28px rgba(0,0,0,0.5);
  }
  canvas { width:100%; height:100%; display:block; touch-action:none; cursor:crosshair; }

  .legend {
    display:flex; justify-content:space-around; flex-wrap:wrap; gap:6px;
    background:#171f2e; border:1px solid #2a3750; border-radius:12px; padding:8px; font-size:12px; color:#c6d4ee;
  }
  .overlay {
    position:absolute; inset:0; background:rgba(10,14,22,0.88);
    display:flex; flex-direction:column; align-items:center; justify-content:center;
    padding:20px; text-align:center; z-index:10;
  }
  .overlay h2 { margin:0 0 8px; font-size:22px; color:#fbbf24; }
  .overlay p { margin:0 0 16px; font-size:14px; color:#c6d4ee; max-width:340px; line-height:1.4; }
  .btn-go {
    background:linear-gradient(135deg,#f59e0b,#d97706); color:#111; border:none; border-radius:13px;
    padding:14px 32px; font-size:17px; font-weight:900; cursor:pointer;
    box-shadow:0 6px 20px rgba(245,158,11,0.4);
  }
  .btn-go:active { transform:scale(0.96); }
  .res-grid {
    display:grid; grid-template-columns:1fr 1fr; gap:8px; width:100%; max-width:320px; margin-bottom:14px;
  }
  .res-item { background:#1a2438; border:1px solid #2e4063; border-radius:10px; padding:8px; }
  .res-item b { display:block; font-size:18px; color:#fbbf24; }
  .res-item span { font-size:11px; color:#9db2d6; }
</style>
</head>
<body>
<div class="wrap">
  <div class="hud">
    <div class="stat"><div class="lbl">🏆 Очки</div><div class="val gold" id="sScore">0</div></div>
    <div class="stat"><div class="lbl">⏱ Время</div><div class="val green" id="sTime">30.0</div></div>
    <div class="stat"><div class="lbl">🎯 Точн.</div><div class="val" id="sAcc">100%</div></div>
    <div class="stat"><div class="lbl">🔥 Комбо</div><div class="val red" id="sCombo">x0</div></div>
  </div>

  <div class="arena-box">
    <canvas id="arena" width="800" height="600"></canvas>
    <div class="overlay" id="startOv">
      <h2>🎯 CS 1.6 AIM-ТИР</h2>
      <p>
        Стреляй по мишеням за <b>30 секунд</b>!<br>
        🎯 В центр = <b>💀 HEADSHOT (+150)</b><br>
        ⚡ Золотая движущаяся = <b>+250</b><br>
        🙅 <b>НЕ стреляй в зелёного заложника (-200)!</b>
      </p>
      <button class="btn-go" onclick="startRange()">🔫 НАЧАТЬ СТРЕЛЬБУ!</button>
    </div>
    <div class="overlay" id="endOv" style="display:none">
      <h2 id="endTitle">🏁 РАУНД ЗАВЕРШЁН!</h2>
      <div class="res-grid" id="resGrid"></div>
      <p id="endStatus">⏳ Отправка результата в беседу SchoolVips...</p>
      <button class="btn-go" id="closeBtn" style="display:none" onclick="closeApp()">↩️ Вернуться в беседу</button>
    </div>
  </div>

  <div class="legend">
    <span>🎯 Мишень: +100</span>
    <span>💀 В центр (HS): +150</span>
    <span>⚡ Золотая: +250</span>
    <span>🙅 Заложник: -200</span>
  </div>
</div>

<script>
const TOKEN = __TOKEN_JSON__;
const SEED = __SEED_INT__;
const DURATION = __DURATION_SEC__;
const tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); }

// Детерминированный генератор (Mulberry32) — все игроки турнира видят ОДИНАКОВУЮ траекторию мишеней!
function mulberry32(a) {
  return function() {
    a |= 0; a = a + 0x6D2B79F5 | 0;
    let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}
const rand = mulberry32(SEED);

const canvas = document.getElementById("arena");
const ctx = canvas.getContext("2d");

let running = false;
let startMs = 0;
let score = 0, hits = 0, headshots = 0, misses = 0, hostagesHit = 0;
let combo = 0, maxCombo = 0;
let reactionSum = 0;
let flashRed = 0;

let targets = []; // {x,y,r,vx,vy,kind:'normal'|'gold'|'hostage', bornMs, ttlMs}
let popups = [];  // {x,y,txt,color,bornMs}
let spawnAccum = 0;
let lastFrameMs = 0;

function spawnTarget(nowMs) {
  const roll = rand();
  let kind = "normal";
  let r = 34 + rand() * 14;
  let ttl = 2050;
  let vx = 0, vy = 0;
  if (roll < 0.17) {
    kind = "hostage";
    r = 36;
    ttl = 1850;
  } else if (roll < 0.34) {
    kind = "gold";
    r = 28;
    ttl = 2150;
    const spd = 120 + rand() * 90;
    const ang = rand() * Math.PI * 2;
    vx = Math.cos(ang) * spd;
    vy = Math.sin(ang) * spd;
  }
  const margin = r + 24;
  const x = margin + rand() * (canvas.width - margin * 2);
  const y = margin + rand() * (canvas.height - margin * 2);
  targets.push({x, y, r, vx, vy, kind, bornMs: nowMs, ttlMs: ttl});
}

function updateHud(leftSec) {
  document.getElementById("sScore").textContent = String(score);
  document.getElementById("sTime").textContent = leftSec.toFixed(1);
  const tot = hits + misses + hostagesHit;
  const acc = tot > 0 ? Math.round((hits / tot) * 100) : 100;
  document.getElementById("sAcc").textContent = acc + "%";
  document.getElementById("sCombo").textContent = "x" + combo;
}

function drawArena(nowMs) {
  // Фон тактического тира CS 1.6
  ctx.fillStyle = "#111926";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // Сетка
  ctx.strokeStyle = "rgba(86, 120, 175, 0.14)";
  ctx.lineWidth = 1;
  for (let gx = 40; gx < canvas.width; gx += 40) {
    ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, canvas.height); ctx.stroke();
  }
  for (let gy = 40; gy < canvas.height; gy += 40) {
    ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(canvas.width, gy); ctx.stroke();
  }

  // Рисуем мишени
  for (const t of targets) {
    const life = (nowMs - t.bornMs) / t.ttlMs;
    const scale = life < 0.12 ? (0.4 + (life / 0.12) * 0.6) : (life > 0.85 ? Math.max(0.2, (1 - life) / 0.15) : 1);
    const rad = t.r * scale;

    ctx.save();
    ctx.translate(t.x, t.y);
    if (t.kind === "normal") {
      ctx.beginPath(); ctx.arc(0, 0, rad, 0, Math.PI * 2);
      ctx.fillStyle = "#dc2626"; ctx.fill();
      ctx.lineWidth = 3; ctx.strokeStyle = "#fca5a5"; ctx.stroke();

      ctx.beginPath(); ctx.arc(0, 0, rad * 0.62, 0, Math.PI * 2);
      ctx.fillStyle = "#f8fafc"; ctx.fill();

      ctx.beginPath(); ctx.arc(0, 0, rad * 0.34, 0, Math.PI * 2);
      ctx.fillStyle = "#facc15"; ctx.fill();
    } else if (t.kind === "gold") {
      ctx.beginPath(); ctx.arc(0, 0, rad, 0, Math.PI * 2);
      ctx.fillStyle = "#f59e0b"; ctx.fill();
      ctx.lineWidth = 3; ctx.strokeStyle = "#fef08a"; ctx.stroke();
      ctx.fillStyle = "#111"; ctx.font = "bold 20px sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("⚡", 0, 1);
    } else {
      // Заложник!
      ctx.beginPath(); ctx.arc(0, 0, rad, 0, Math.PI * 2);
      ctx.fillStyle = "#15803d"; ctx.fill();
      ctx.lineWidth = 3; ctx.strokeStyle = "#86efac"; ctx.stroke();
      ctx.fillStyle = "#fff"; ctx.font = "bold 13px sans-serif";
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText("STOP", 0, -6);
      ctx.font = "18px sans-serif";
      ctx.fillText("🙅", 0, 11);
    }
    ctx.restore();
  }

  // Всплывающие надписи (+150 HS, -200 STOP)
  for (const p of popups) {
    const age = (nowMs - p.bornMs) / 700;
    ctx.save();
    ctx.globalAlpha = Math.max(0, 1 - age);
    ctx.fillStyle = p.color;
    ctx.font = "900 20px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(p.txt, p.x, p.y - age * 42);
    ctx.restore();
  }

  if (flashRed > 0) {
    ctx.fillStyle = "rgba(239, 68, 68, " + (flashRed * 0.35).toFixed(2) + ")";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
}

function loop(nowMs) {
  if (!running) return;
  const dt = Math.min(0.08, (nowMs - lastFrameMs) / 1000);
  lastFrameMs = nowMs;

  const elapsed = (nowMs - startMs) / 1000;
  const left = Math.max(0, DURATION - elapsed);

  // Двигаем золотые мишени и удаляем истёкшие
  for (const t of targets) {
    t.x += t.vx * dt;
    t.y += t.vy * dt;
    if (t.x < t.r + 12 || t.x > canvas.width - t.r - 12) t.vx = -t.vx;
    if (t.y < t.r + 12 || t.y > canvas.height - t.r - 12) t.vy = -t.vy;
  }
  targets = targets.filter(t => (nowMs - t.bornMs) < t.ttlMs);
  popups = popups.filter(p => (nowMs - p.bornMs) < 700);
  if (flashRed > 0) flashRed = Math.max(0, flashRed - dt * 2.5);

  spawnAccum += dt;
  const spawnRate = Math.max(0.42, 0.72 - elapsed * 0.009);
  if (spawnAccum >= spawnRate && targets.length < 5) {
    spawnAccum = 0;
    spawnTarget(nowMs);
  }

  drawArena(nowMs);
  updateHud(left);

  if (left <= 0) {
    finishRange();
    return;
  }
  requestAnimationFrame(loop);
}

canvas.addEventListener("pointerdown", (e) => {
  if (!running) return;
  e.preventDefault();
  const rect = canvas.getBoundingClientRect();
  const px = (e.clientX - rect.left) * (canvas.width / rect.width);
  const py = (e.clientY - rect.top) * (canvas.height / rect.height);
  const nowMs = performance.now();

  // Ищем попадание сверху вниз
  let hitIdx = -1;
  for (let i = targets.length - 1; i >= 0; i--) {
    const t = targets[i];
    const d = Math.hypot(px - t.x, py - t.y);
    if (d <= t.r + 4) {
      hitIdx = i;
      break;
    }
  }

  if (hitIdx === -1) {
    misses++;
    combo = 0;
    popups.push({x: px, y: py, txt: "МИМО", color: "#94a3b8", bornMs: nowMs});
    return;
  }

  const t = targets.splice(hitIdx, 1)[0];
  if (t.kind === "hostage") {
    hostagesHit++;
    combo = 0;
    score = Math.max(0, score - 200);
    flashRed = 1.0;
    popups.push({x: t.x, y: t.y, txt: "-200 ЗАЛОЖНИК!", color: "#fb7185", bornMs: nowMs});
    return;
  }

  hits++;
  combo++;
  if (combo > maxCombo) maxCombo = combo;
  reactionSum += Math.max(120, nowMs - t.bornMs);

  const d = Math.hypot(px - t.x, py - t.y);
  let pts = 100;
  let label = "+100";
  let clr = "#4ade80";

  if (t.kind === "gold") {
    pts = 250 + Math.min(120, combo * 15);
    label = "⚡ +" + pts;
    clr = "#facc15";
  } else if (d <= t.r * 0.42) {
    headshots++;
    pts = 150 + Math.min(150, combo * 15);
    label = "💀 HS +" + pts;
    clr = "#fbbf24";
  } else {
    pts = 100 + Math.min(100, combo * 10);
    label = "+" + pts;
  }
  score += pts;
  popups.push({x: t.x, y: t.y, txt: label, color: clr, bornMs: nowMs});
});

function startRange() {
  document.getElementById("startOv").style.display = "none";
  running = true;
  startMs = performance.now();
  lastFrameMs = startMs;
  spawnTarget(startMs);
  spawnTarget(startMs);
  requestAnimationFrame(loop);
}

async function finishRange() {
  running = false;
  const avgReact = hits > 0 ? Math.round(reactionSum / hits) : 0;
  const tot = hits + misses + hostagesHit;
  const acc = tot > 0 ? Math.round((hits / tot) * 100) : 0;

  document.getElementById("resGrid").innerHTML =
    '<div class="res-item"><b>' + score + '</b><span>🏆 Очков</span></div>' +
    '<div class="res-item"><b>' + acc + '%</b><span>🎯 Точность</span></div>' +
    '<div class="res-item"><b>' + headshots + '</b><span>💀 Хедшоты</span></div>' +
    '<div class="res-item"><b>' + (avgReact ? avgReact + ' мс' : '—') + '</b><span>⚡ Реакция</span></div>';
  document.getElementById("endOv").style.display = "flex";

  try {
    const resp = await fetch("/aim/submit", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({
        token: TOKEN,
        score, hits, headshots, misses,
        hostages_hit: hostagesHit,
        avg_reaction_ms: avgReact,
        max_combo: maxCombo
      })
    });
    const res = await resp.json();
    if (resp.ok && res.ok) {
      document.getElementById("endStatus").textContent = "✅ Результат засчитан! Смотрите итоги в беседе!";
      document.getElementById("closeBtn").style.display = "inline-block";
      setTimeout(() => { if (tg) tg.close(); }, 2000);
    } else {
      document.getElementById("endStatus").textContent = "⚠️ " + (res.error || "Раунд уже закрыт.");
      document.getElementById("closeBtn").style.display = "inline-block";
    }
  } catch (e) {
    document.getElementById("endStatus").textContent = "⚠️ Ошибка сети при отправке результата.";
    document.getElementById("closeBtn").style.display = "inline-block";
  }
}

function closeApp() { if (tg) tg.close(); else window.close(); }
</script>
</body>
</html>"""


def _render_aim_status(title: str, body: str) -> str:
    return _AIM_STATUS_HTML.replace("__TITLE__", html.escape(title)).replace("__BODY__", html.escape(body))


async def _handle_aim_play(request: web.Request) -> web.Response:
    token = (request.query.get("token") or "").strip()
    sess = get_aim_session(token)
    if not sess:
        return web.Response(
            text=_render_aim_status("Раунд завершён", "Этот турнир CS 1.6 Aim-Тира уже окончен."),
            content_type="text/html",
            charset="utf-8",
        )
    if sess.submitted:
        return web.Response(
            text=_render_aim_status("Результат сдан!", "Вы уже отстрелялись в этом раунде. Ждите итогов в беседе!"),
            content_type="text/html",
            charset="utf-8",
        )
    if time.time() > sess.deadline_ts:
        return web.Response(
            text=_render_aim_status("Время вышло", "Время на прохождение тира истекло."),
            content_type="text/html",
            charset="utf-8",
        )

    page = (
        _AIM_HTML.replace("__TOKEN_JSON__", json.dumps(sess.token))
        .replace("__SEED_INT__", str(sess.seed))
        .replace("__DURATION_SEC__", str(AIM_ROUND_SECONDS))
    )
    return web.Response(text=page, content_type="text/html", charset="utf-8")


async def _handle_aim_submit(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    token = str(payload.get("token") or "").strip()
    sess = get_aim_session(token)
    if not sess:
        return web.json_response({"ok": False, "error": "Турнир уже завершён."}, status=404)
    if sess.submitted:
        return web.json_response({"ok": False, "error": "Результат уже отправлен."}, status=409)
    if time.time() > sess.deadline_ts + 10.0:
        return web.json_response({"ok": False, "error": "Время сдачи результата истекло."}, status=410)

    res = sanitize_aim_payload(sess.user_id, sess.user_name, payload)
    sess.submitted = True
    accepted = await sess.on_submit(res)
    if not accepted:
        return web.json_response({"ok": False, "error": "Приём результатов уже закрыт."}, status=410)
    return web.json_response({"ok": True, "score": res.score})


def register_aim_routes(app: web.Application) -> None:
    app.router.add_get("/aim/play", _handle_aim_play)
    app.router.add_post("/aim/submit", _handle_aim_submit)
