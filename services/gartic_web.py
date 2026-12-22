"""Встроенный веб-сервер (aiohttp) и HTML5 Paint (Telegram Mini App) для игры «Гартик»."""

from __future__ import annotations

import base64
import html
import json
import logging
import struct
import time
import zlib
from dataclasses import dataclass
from typing import Awaitable, Callable

from aiohttp import web

logger = logging.getLogger(__name__)

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_MAX_PNG_BYTES = 2_500_000  # 2.5 МБ максимум на рисунок


@dataclass
class GarticDrawSession:
    token: str
    game_id: str
    chat_id: int
    user_id: int
    user_name: str
    topic: str
    deadline_ts: float
    on_submit: Callable[[int, bytes], Awaitable[bool]]
    submitted: bool = False


_DRAW_SESSIONS: dict[str, GarticDrawSession] = {}


def register_draw_session(session: GarticDrawSession) -> None:
    _DRAW_SESSIONS[session.token] = session


def unregister_game_sessions(game_id: str) -> None:
    stale = [tok for tok, s in _DRAW_SESSIONS.items() if s.game_id == game_id]
    for tok in stale:
        _DRAW_SESSIONS.pop(tok, None)


def get_draw_session(token: str) -> GarticDrawSession | None:
    return _DRAW_SESSIONS.get(token)


def make_blank_canvas_png(width: int = 800, height: int = 600) -> bytes:
    """Сгенерировать чистый белый PNG-холст 800x600 без внешних зависимостей (резервный режим ЛС)."""

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    # Тонкая серая рамка + чисто белый фон RGB (8 бит)
    border_row = b"\x00" + (b"\xd0\xd5\xdd" * width)
    inner_row = b"\x00" + (b"\xd0\xd5\xdd" * 4) + (b"\xff\xff\xff" * (width - 8)) + (b"\xd0\xd5\xdd" * 4)
    raw_rows = [border_row] * 4 + [inner_row] * (height - 8) + [border_row] * 4
    compressed = zlib.compress(b"".join(raw_rows), level=6)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        _PNG_MAGIC
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", compressed)
        + _chunk(b"IEND", b"")
    )


_STATUS_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Гартик — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: #141722; color: #f3f6ff; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    padding: 20px; box-sizing: border-box; text-align: center;
  }
  .card {
    background: #1f2437; border: 1px solid #303854; border-radius: 18px;
    padding: 28px 22px; max-width: 380px; width: 100%; box-shadow: 0 12px 32px rgba(0,0,0,0.4);
  }
  .icon { font-size: 48px; margin-bottom: 10px; }
  h2 { margin: 0 0 10px; font-size: 20px; }
  p { margin: 0 0 20px; color: #b7c0d8; font-size: 14px; line-height: 1.45; }
  button {
    background: #4e8df5; color: #fff; border: none; border-radius: 12px;
    padding: 12px 24px; font-size: 15px; font-weight: 600; cursor: pointer; width: 100%;
  }
</style>
</head>
<body>
  <div class="card">
    <div class="icon">__ICON__</div>
    <h2>__TITLE__</h2>
    <p>__BODY__</p>
    <button onclick="if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.close();}else{window.close();}">Вернуться в чат</button>
  </div>
  <script>if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.ready();Telegram.WebApp.expand();}</script>
</body>
</html>"""


_PAINT_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Гартик Paint — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; user-select: none; }
  html, body {
    margin: 0; padding: 0; width: 100%; min-height: 100%;
    background: #121520; color: #f1f4ff;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    overflow-x: hidden;
  }
  .app {
    max-width: 720px; margin: 0 auto; padding: 10px 10px 16px;
    display: flex; flex-direction: column; gap: 8px;
  }
  .topbar {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    background: #1c2133; border: 1px solid #2c344f; border-radius: 14px; padding: 8px 12px;
  }
  .topic-wrap { min-width: 0; flex: 1; }
  .topic-lbl { font-size: 11px; color: #8c98b8; text-transform: uppercase; letter-spacing: 0.5px; }
  .topic-txt {
    font-size: 15px; font-weight: 700; color: #ffffff;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .timer {
    background: #28314c; color: #7ce2a4; font-weight: 800; font-size: 16px;
    padding: 6px 12px; border-radius: 10px; font-variant-numeric: tabular-nums;
    flex-shrink: 0;
  }
  .timer.urgent { background: #5a1f28; color: #ff6b7d; animation: pulse 0.8s infinite; }
  @keyframes pulse { 0%,100% { transform: scale(1); } 50% { transform: scale(1.06); } }

  .canvas-box {
    position: relative; width: 100%; aspect-ratio: 4 / 3;
    background: #ffffff; border-radius: 14px; overflow: hidden;
    border: 2px solid #303a59; box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  }
  canvas {
    width: 100%; height: 100%; display: block;
    touch-action: none; cursor: crosshair;
  }

  .panel {
    background: #1c2133; border: 1px solid #2c344f; border-radius: 14px;
    padding: 8px 10px; display: flex; flex-direction: column; gap: 8px;
  }
  .row {
    display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap;
  }
  .tools, .sizes { display: flex; align-items: center; gap: 6px; }
  .btn-tool {
    background: #272e47; color: #e2e8ff; border: 2px solid transparent;
    border-radius: 10px; padding: 7px 10px; font-size: 14px; font-weight: 600; cursor: pointer;
  }
  .btn-tool.active { border-color: #5b9bff; background: #31436e; color: #fff; }
  .btn-tool:active { transform: scale(0.95); }

  .size-btn {
    width: 34px; height: 34px; border-radius: 10px; border: 2px solid transparent;
    background: #272e47; display: flex; align-items: center; justify-content: center; cursor: pointer;
  }
  .size-btn.active { border-color: #5b9bff; background: #31436e; }
  .dot { border-radius: 50%; background: #f1f4ff; }

  .colors {
    display: grid; grid-template-columns: repeat(8, 1fr); gap: 6px;
  }
  .swatch {
    width: 100%; aspect-ratio: 1 / 1; max-height: 34px; border-radius: 9px;
    border: 2px solid rgba(255,255,255,0.18); cursor: pointer;
  }
  .swatch.active {
    border-color: #ffffff; box-shadow: 0 0 0 2px #5b9bff; transform: scale(1.06);
  }

  .submit-btn {
    width: 100%; padding: 13px 16px; border: none; border-radius: 13px;
    background: linear-gradient(135deg, #2ecc71, #22a85c);
    color: #fff; font-size: 16px; font-weight: 800; cursor: pointer;
    box-shadow: 0 6px 18px rgba(46, 204, 113, 0.35);
  }
  .submit-btn:disabled { opacity: 0.6; cursor: default; }

  .overlay {
    position: fixed; inset: 0; background: rgba(14, 17, 28, 0.92);
    display: none; align-items: center; justify-content: center; padding: 20px; z-index: 99;
  }
  .overlay.show { display: flex; }
  .overlay-card {
    background: #1f2437; border: 1px solid #354063; border-radius: 18px;
    padding: 26px 22px; text-align: center; max-width: 340px; width: 100%;
  }
  .overlay-card .ic { font-size: 46px; margin-bottom: 8px; }
  .overlay-card h3 { margin: 0 0 8px; font-size: 20px; }
  .overlay-card p { margin: 0; color: #b7c0d8; font-size: 14px; }
</style>
</head>
<body>
<div class="app">
  <div class="topbar">
    <div class="topic-wrap">
      <div class="topic-lbl">🎯 Тема рисунка</div>
      <div class="topic-txt" title="__TOPIC_ESC__">__TOPIC_ESC__</div>
    </div>
    <div class="timer" id="timer">--:--</div>
  </div>

  <div class="canvas-box">
    <canvas id="board" width="800" height="600"></canvas>
  </div>

  <div class="panel">
    <div class="row">
      <div class="tools">
        <button class="btn-tool active" id="t-brush" onclick="setTool('brush')">🖌 Кисть</button>
        <button class="btn-tool" id="t-fill" onclick="setTool('fill')">🪣 Заливка</button>
        <button class="btn-tool" id="t-eraser" onclick="setTool('eraser')">🧽 Ластик</button>
        <button class="btn-tool" onclick="undo()" title="Отменить">↩️</button>
        <button class="btn-tool" onclick="clearCanvas()" title="Очистить">🗑</button>
      </div>
      <div class="sizes">
        <button class="size-btn" data-s="4" onclick="setSize(4)"><span class="dot" style="width:5px;height:5px"></span></button>
        <button class="size-btn active" data-s="9" onclick="setSize(9)"><span class="dot" style="width:10px;height:10px"></span></button>
        <button class="size-btn" data-s="17" onclick="setSize(17)"><span class="dot" style="width:15px;height:15px"></span></button>
        <button class="size-btn" data-s="30" onclick="setSize(30)"><span class="dot" style="width:21px;height:21px"></span></button>
      </div>
    </div>

    <div class="colors" id="palette"></div>
  </div>

  <button class="submit-btn" id="sendBtn" onclick="submitDrawing(false)">✅ Отправить рисунок в беседу</button>
</div>

<div class="overlay" id="overlay">
  <div class="overlay-card">
    <div class="ic" id="ovIcon">🎉</div>
    <h3 id="ovTitle">Рисунок отправлен!</h3>
    <p id="ovText">Возвращайтесь в беседу SchoolVips — скоро начнётся голосование!</p>
  </div>
</div>

<script>
const TOKEN = __TOKEN_JSON__;
const REMAINING_SEC = __REMAINING_SEC__;
const tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); }

const COLORS = [
  "#000000","#6b7280","#8b4513","#e11d48",
  "#f97316","#facc15","#22c55e","#15803d",
  "#ffffff","#cbd5e1","#f5cba7","#ec4899",
  "#a855f7","#3b82f6","#06b6d4","#1e3a8a"
];

const canvas = document.getElementById("board");
const ctx = canvas.getContext("2d", { willReadFrequently: true });
let tool = "brush";
let color = "#000000";
let brushSize = 9;
let drawing = false;
let hasDrawn = false;
let submitted = false;
let lastX = 0, lastY = 0;
const undoStack = [];
const MAX_UNDO = 25;

// Заливка белым при старте
ctx.fillStyle = "#ffffff";
ctx.fillRect(0, 0, canvas.width, canvas.height);

// Строим палитру
const paletteEl = document.getElementById("palette");
COLORS.forEach((c) => {
  const b = document.createElement("button");
  b.className = "swatch" + (c === color ? " active" : "");
  b.style.background = c;
  b.onclick = () => {
    color = c;
    if (tool === "eraser") setTool("brush");
    document.querySelectorAll(".swatch").forEach(el => el.classList.remove("active"));
    b.classList.add("active");
  };
  paletteEl.appendChild(b);
});

function pushUndo() {
  if (undoStack.length >= MAX_UNDO) undoStack.shift();
  undoStack.push(ctx.getImageData(0, 0, canvas.width, canvas.height));
}

function undo() {
  if (!undoStack.length) return;
  ctx.putImageData(undoStack.pop(), 0, 0);
}

function clearCanvas() {
  pushUndo();
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
}

function setTool(next) {
  tool = next;
  ["brush", "fill", "eraser"].forEach(id => {
    const el = document.getElementById("t-" + id);
    if (el) el.classList.toggle("active", id === next);
  });
}

function setSize(sz) {
  brushSize = sz;
  document.querySelectorAll(".size-btn").forEach(el => {
    el.classList.toggle("active", Number(el.dataset.s) === sz);
  });
}

function getPos(e) {
  const rect = canvas.getBoundingClientRect();
  return {
    x: (e.clientX - rect.left) * (canvas.width / rect.width),
    y: (e.clientY - rect.top) * (canvas.height / rect.height)
  };
}

function hexToRgb(hex) {
  const v = parseInt(hex.slice(1), 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

function floodFill(startX, startY, fillHex) {
  const sx = Math.floor(startX), sy = Math.floor(startY);
  if (sx < 0 || sy < 0 || sx >= canvas.width || sy >= canvas.height) return;
  const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const data = img.data;
  const w = canvas.width, h = canvas.height;
  const idx0 = (sy * w + sx) * 4;
  const tr = data[idx0], tgC = data[idx0+1], tb = data[idx0+2];
  const [fr, fg, fb] = hexToRgb(fillHex);
  if (Math.abs(tr - fr) <= 4 && Math.abs(tgC - fg) <= 4 && Math.abs(tb - fb) <= 4) return;

  const tol = 36;
  const visited = new Uint8Array(w * h);
  const stack = [sx, sy];
  function match(i4) {
    return Math.abs(data[i4]-tr) <= tol && Math.abs(data[i4+1]-tgC) <= tol && Math.abs(data[i4+2]-tb) <= tol;
  }
  while (stack.length) {
    const y = stack.pop();
    const x = stack.pop();
    let lx = x;
    while (lx >= 0 && !visited[y*w + lx] && match((y*w + lx)*4)) lx--;
    lx++;
    let rx = x;
    while (rx < w && !visited[y*w + rx] && match((y*w + rx)*4)) rx++;
    rx--;
    let spanUp = false, spanDown = false;
    for (let px = lx; px <= rx; px++) {
      const pIdx = y*w + px;
      visited[pIdx] = 1;
      const i4 = pIdx * 4;
      data[i4] = fr; data[i4+1] = fg; data[i4+2] = fb; data[i4+3] = 255;
      if (y > 0) {
        const upOk = !visited[(y-1)*w + px] && match(((y-1)*w + px)*4);
        if (!spanUp && upOk) { stack.push(px, y-1); spanUp = true; }
        else if (spanUp && !upOk) spanUp = false;
      }
      if (y < h - 1) {
        const dnOk = !visited[(y+1)*w + px] && match(((y+1)*w + px)*4);
        if (!spanDown && dnOk) { stack.push(px, y+1); spanDown = true; }
        else if (spanDown && !dnOk) spanDown = false;
      }
    }
  }
  ctx.putImageData(img, 0, 0);
}

canvas.addEventListener("pointerdown", (e) => {
  if (submitted) return;
  e.preventDefault();
  canvas.setPointerCapture(e.pointerId);
  const p = getPos(e);
  pushUndo();
  hasDrawn = true;
  if (tool === "fill") {
    floodFill(p.x, p.y, color);
    return;
  }
  drawing = true;
  lastX = p.x; lastY = p.y;
  ctx.beginPath();
  ctx.fillStyle = (tool === "eraser") ? "#ffffff" : color;
  ctx.arc(p.x, p.y, brushSize / 2, 0, Math.PI * 2);
  ctx.fill();
});

canvas.addEventListener("pointermove", (e) => {
  if (!drawing || submitted) return;
  e.preventDefault();
  const p = getPos(e);
  ctx.beginPath();
  ctx.moveTo(lastX, lastY);
  ctx.lineTo(p.x, p.y);
  ctx.strokeStyle = (tool === "eraser") ? "#ffffff" : color;
  ctx.lineWidth = brushSize;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.stroke();
  lastX = p.x; lastY = p.y;
});

function stopDraw() { drawing = false; }
canvas.addEventListener("pointerup", stopDraw);
canvas.addEventListener("pointercancel", stopDraw);

// Таймер и автоотправка в конце времени
const endMs = Date.now() + REMAINING_SEC * 1000;
const timerEl = document.getElementById("timer");
function tickTimer() {
  const left = Math.max(0, Math.ceil((endMs - Date.now()) / 1000));
  const m = String(Math.floor(left / 60)).padStart(2, "0");
  const s = String(left % 60).padStart(2, "0");
  timerEl.textContent = "⏱ " + m + ":" + s;
  timerEl.classList.toggle("urgent", left <= 15);
  if (left <= 1 && !submitted) {
    if (hasDrawn) {
      submitDrawing(true);
    } else if (left === 0) {
      showOverlay("⏰", "Время вышло!", "Вы не успели ничего нарисовать. Вернитесь в беседу, чтобы голосовать за других!");
      submitted = true;
    }
  }
}
tickTimer();
const timerInterval = setInterval(tickTimer, 400);

function showOverlay(icon, title, text) {
  document.getElementById("ovIcon").textContent = icon;
  document.getElementById("ovTitle").textContent = title;
  document.getElementById("ovText").textContent = text;
  document.getElementById("overlay").classList.add("show");
}

async function submitDrawing(isAuto) {
  if (submitted) return;
  const btn = document.getElementById("sendBtn");
  btn.disabled = true;
  btn.textContent = "⏳ Отправка рисунка...";
  submitted = true;
  clearInterval(timerInterval);
  try {
    const dataUrl = canvas.toDataURL("image/png");
    const resp = await fetch("/gartic/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: TOKEN, image: dataUrl })
    });
    const res = await resp.json();
    if (resp.ok && res.ok) {
      showOverlay("🎉", isAuto ? "Время вышло — рисунок сдан!" : "Рисунок отправлен!", "Возвращайтесь в беседу SchoolVips — скоро начнётся голосование!");
      setTimeout(() => { if (tg) tg.close(); }, 1200);
    } else {
      showOverlay("⚠️", "Не удалось отправить", res.error || "Время раунда уже закончилось.");
    }
  } catch (err) {
    submitted = false;
    btn.disabled = false;
    btn.textContent = "✅ Отправить рисунок в беседу";
    alert("Ошибка сети при отправке. Попробуйте нажать ещё раз!");
  }
}
</script>
</body>
</html>"""


def _render_status_page(icon: str, title: str, body: str) -> str:
    return (
        _STATUS_HTML.replace("__ICON__", html.escape(icon))
        .replace("__TITLE__", html.escape(title))
        .replace("__BODY__", html.escape(body))
    )


async def _handle_health(_request: web.Request) -> web.Response:
    return web.Response(text="SchoolVips Gartic WebApp OK", content_type="text/plain")


async def _handle_draw_page(request: web.Request) -> web.Response:
    token = (request.query.get("token") or "").strip()
    session = get_draw_session(token)
    if not session:
        return web.Response(
            text=_render_status_page(
                "⏳",
                "Ссылка устарела",
                "Этот раунд Гартика уже завершён или отменён. Вернитесь в беседу!",
            ),
            content_type="text/html",
            charset="utf-8",
        )
    if session.submitted:
        return web.Response(
            text=_render_status_page(
                "✅",
                "Рисунок уже сдан!",
                "Вы уже отправили свою работу в этот раунд. Ждите начала анонимного голосования в беседе!",
            ),
            content_type="text/html",
            charset="utf-8",
        )
    remaining = max(0, int(session.deadline_ts - time.time()))
    if remaining <= 0:
        return web.Response(
            text=_render_status_page(
                "⏰",
                "Время вышло",
                "Время на рисование уже закончилось. Вернитесь в беседу, чтобы оценить рисунки других игроков!",
            ),
            content_type="text/html",
            charset="utf-8",
        )

    page = (
        _PAINT_HTML.replace("__TOPIC_ESC__", html.escape(session.topic))
        .replace("__TOKEN_JSON__", json.dumps(session.token))
        .replace("__REMAINING_SEC__", str(remaining))
    )
    return web.Response(text=page, content_type="text/html", charset="utf-8")


async def _handle_submit_drawing(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)

    token = str(payload.get("token") or "").strip()
    image_raw = str(payload.get("image") or "")
    session = get_draw_session(token)
    if not session:
        return web.json_response({"ok": False, "error": "Раунд уже завершён."}, status=404)
    if session.submitted:
        return web.json_response({"ok": False, "error": "Рисунок уже был отправлен."}, status=409)
    # Даём небольшой буфер 6 сек на автоотправку в момент истечения таймера
    if time.time() > session.deadline_ts + 6.0:
        return web.json_response({"ok": False, "error": "Время на рисование истекло."}, status=410)

    if "," in image_raw:
        image_raw = image_raw.split(",", 1)[1]
    try:
        png_bytes = base64.b64decode(image_raw, validate=True)
    except Exception:
        return web.json_response({"ok": False, "error": "Повреждённые данные рисунка."}, status=400)

    if len(png_bytes) < 64 or len(png_bytes) > _MAX_PNG_BYTES or not png_bytes.startswith(_PNG_MAGIC):
        return web.json_response({"ok": False, "error": "Ожидается корректное изображение PNG."}, status=400)

    session.submitted = True
    accepted = await session.on_submit(session.user_id, png_bytes)
    if not accepted:
        return web.json_response({"ok": False, "error": "Приём рисунков уже закрыт."}, status=410)
    return web.json_response({"ok": True})


def create_gartic_web_app() -> web.Application:
    from services.aim_web import register_aim_routes
    from services.battleship_web import register_battleship_routes

    app = web.Application(client_max_size=4 * 1024 * 1024)
    app.router.add_get("/", _handle_health)
    app.router.add_get("/health", _handle_health)
    app.router.add_get("/gartic/draw", _handle_draw_page)
    app.router.add_post("/gartic/submit", _handle_submit_drawing)
    register_battleship_routes(app)
    register_aim_routes(app)
    return app


async def start_gartic_web_server(port: int) -> web.AppRunner | None:
    """Запустить встроенный HTTP-сервер Mini App «Гартик» (безопасно, не роняет бота при занятом порте)."""
    app = create_gartic_web_app()
    runner = web.AppRunner(app, access_log=None)
    try:
        await runner.setup()
        site = web.TCPSite(runner, host="0.0.0.0", port=port)
        await site.start()
        logger.info("Веб-сервер «Гартик Paint» (Mini App) запущен на порту %d.", port)
        return runner
    except OSError as exc:
        logger.warning("Не удалось запустить веб-сервер Гартика на порту %d: %s", port, exc)
        try:
            await runner.cleanup()
        except Exception:
            pass
        return None
