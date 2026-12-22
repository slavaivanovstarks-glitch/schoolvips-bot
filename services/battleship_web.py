"""Встроенный Mini App и игровой движок «Морской бой 10×10» (aiohttp)."""

from __future__ import annotations

import html
import json
import random
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from aiohttp import web

EXPECTED_FLEET_SIZES = [1, 1, 1, 1, 2, 2, 2, 3, 3, 4]


@dataclass
class BattleshipPlayer:
    user_id: int
    name: str
    token: str
    ready: bool = False
    # 0 = пусто, 1 = живой корабль, 2 = промах/вода, 3 = ранен, 4 = потоплен
    board: list[list[int]] = field(default_factory=lambda: [[0] * 10 for _ in range(10)])
    ships: list[list[tuple[int, int]]] = field(default_factory=list)
    shots_fired: int = 0
    hits_landed: int = 0
    ships_sunk: int = 0


@dataclass
class BattleshipMatch:
    match_id: str
    chat_id: int
    players: list[BattleshipPlayer]  # ровно 2 игрока: [0, 1]
    phase: str = "setup"  # setup | battle | finished
    turn_idx: int = 0
    winner_idx: int | None = None
    finish_reason: str = ""
    last_event: str = "Расставьте 10 кораблей и нажмите «Готов к бою!»"
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    last_move_at: float = field(default_factory=time.time)
    on_finish: Callable[["BattleshipMatch"], Awaitable[None]] | None = None
    finish_notified: bool = False


# token -> (match_id, player_idx)
_BS_TOKENS: dict[str, tuple[str, int]] = {}
# match_id -> BattleshipMatch
_BS_MATCHES: dict[str, BattleshipMatch] = {}


def register_battleship_match(match: BattleshipMatch) -> None:
    _BS_MATCHES[match.match_id] = match
    for idx, p in enumerate(match.players):
        _BS_TOKENS[p.token] = (match.match_id, idx)


def unregister_battleship_match(match_id: str) -> None:
    m = _BS_MATCHES.pop(match_id, None)
    if m:
        for p in m.players:
            _BS_TOKENS.pop(p.token, None)


def get_bs_by_token(token: str) -> tuple[BattleshipMatch, int] | None:
    info = _BS_TOKENS.get(token)
    if not info:
        return None
    m = _BS_MATCHES.get(info[0])
    if not m:
        return None
    return m, info[1]


def validate_fleet_placement(
    grid: list[list[int]],
) -> tuple[bool, list[list[tuple[int, int]]], str]:
    """
    Проверить расстановку 10×10 по классическим правилам Морского боя:
    ровно 1×4, 2×3, 3×2, 4×1 палубы, корабли прямые и не касаются даже углами.
    """
    if not isinstance(grid, list) or len(grid) != 10:
        return False, [], "Поле должно быть 10×10."
    clean: list[list[int]] = []
    for row in grid:
        if not isinstance(row, list) or len(row) != 10:
            return False, [], "Поле должно быть 10×10."
        clean.append([1 if int(v) == 1 else 0 for v in row])

    visited = [[False] * 10 for _ in range(10)]
    ships: list[list[tuple[int, int]]] = []

    for r in range(10):
        for c in range(10):
            if clean[r][c] == 1 and not visited[r][c]:
                # BFS по 8 направлениям: если два корабля касаются углом — сольются в кривую компоненту!
                comp: list[tuple[int, int]] = []
                q = deque([(r, c)])
                visited[r][c] = True
                while q:
                    cr, cc = q.popleft()
                    comp.append((cr, cc))
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            if dr == 0 and dc == 0:
                                continue
                            nr, nc = cr + dr, cc + dc
                            if 0 <= nr < 10 and 0 <= nc < 10 and clean[nr][nc] == 1 and not visited[nr][nc]:
                                visited[nr][nc] = True
                                q.append((nr, nc))

                rows_set = {x for x, _ in comp}
                cols_set = {y for _, y in comp}
                if len(rows_set) > 1 and len(cols_set) > 1:
                    return False, [], "Корабли должны быть прямыми и не касаться друг друга даже углами!"

                # Проверяем непрерывность
                comp.sort()
                if len(rows_set) == 1:
                    ys = [y for _, y in comp]
                    if ys[-1] - ys[0] + 1 != len(comp):
                        return False, [], "Внутри корабля не должно быть разрывов."
                else:
                    xs = [x for x, _ in comp]
                    if xs[-1] - xs[0] + 1 != len(comp):
                        return False, [], "Внутри корабля не должно быть разрывов."
                ships.append(comp)

    sizes = sorted(len(s) for s in ships)
    if sizes != EXPECTED_FLEET_SIZES:
        return (
            False,
            [],
            "Нужен точный флот: 1×4-палубный, 2×3-палубных, 3×2-палубных и 4×1-палубных корабля!",
        )
    return True, ships, ""


def generate_random_fleet() -> list[list[int]]:
    """Сгенерировать гарантированно корректную случайную расстановку флота 10×10."""
    sizes = [4, 3, 3, 2, 2, 2, 1, 1, 1, 1]
    for _attempt in range(200):
        grid = [[0] * 10 for _ in range(10)]
        ok_all = True
        for sz in sizes:
            placed = False
            for _ in range(120):
                horiz = random.choice([True, False])
                r = random.randint(0, 9 if horiz else 10 - sz)
                c = random.randint(0, 10 - sz if horiz else 9)
                cells = [(r, c + i) if horiz else (r + i, c) for i in range(sz)]
                conflict = False
                for cr, cc in cells:
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            nr, nc = cr + dr, cc + dc
                            if 0 <= nr < 10 and 0 <= nc < 10 and grid[nr][nc] == 1:
                                conflict = True
                                break
                        if conflict:
                            break
                    if conflict:
                        break
                if not conflict:
                    for cr, cc in cells:
                        grid[cr][cc] = 1
                    placed = True
                    break
            if not placed:
                ok_all = False
                break
        if ok_all:
            return grid
    raise RuntimeError("Не удалось сгенерировать случайный флот.")


def apply_battleship_shot(
    match: BattleshipMatch, shooter_idx: int, r: int, c: int
) -> tuple[bool, str, str]:
    """
    Выполнить выстрел shooter_idx по полю соперника (r, c).
    Возвращает (ok, outcome: 'miss'|'hit'|'sunk'|'win'|'err', message).
    """
    if match.phase != "battle":
        return False, "err", "Бой ещё не начался или уже завершён."
    if match.turn_idx != shooter_idx:
        return False, "err", "Сейчас ход соперника!"
    if not (0 <= r < 10 and 0 <= c < 10):
        return False, "err", "Координаты вне поля."

    shooter = match.players[shooter_idx]
    enemy = match.players[1 - shooter_idx]
    cell = enemy.board[r][c]
    if cell in (2, 3, 4):
        return False, "err", "Вы уже стреляли в эту клетку!"

    shooter.shots_fired += 1
    match.last_move_at = time.time()
    col_ch = "АБВГДЕЖЗИК"[c]
    coord = f"{col_ch}{r + 1}"

    if cell == 0:
        enemy.board[r][c] = 2
        match.turn_idx = 1 - shooter_idx
        match.last_event = f"💦 {shooter.name} выстрелил в {coord} — мимо! Ход переходит к {enemy.name}."
        return True, "miss", f"💦 Мимо ({coord})"

    # Попадание!
    shooter.hits_landed += 1
    enemy.board[r][c] = 3

    # Проверяем, потоплен ли корабль целиком
    sunk_ship: list[tuple[int, int]] | None = None
    for ship in enemy.ships:
        if (r, c) in ship:
            if all(enemy.board[sr][sc] in (3, 4) for sr, sc in ship):
                sunk_ship = ship
            break

    if sunk_ship is not None:
        shooter.ships_sunk += 1
        for sr, sc in sunk_ship:
            enemy.board[sr][sc] = 4
        # Автоматически обводим водой все соседние клетки вокруг потопленного корабля
        for sr, sc in sunk_ship:
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nr, nc = sr + dr, sc + dc
                    if 0 <= nr < 10 and 0 <= nc < 10 and enemy.board[nr][nc] == 0:
                        enemy.board[nr][nc] = 2

        alive_ships = sum(
            1 for sh in enemy.ships if any(enemy.board[sr][sc] == 1 for sr, sc in sh)
        )
        if alive_ships == 0:
            match.phase = "finished"
            match.winner_idx = shooter_idx
            match.finish_reason = "Весь флот противника потоплен!"
            match.last_event = f"🏆 {shooter.name} потопил последний корабль ({coord}) и ПОБЕДИЛ!"
            return True, "win", f"🏆 ПОБЕДА! Последний корабль потоплен ({coord})!"

        match.last_event = (
            f"☠️ {shooter.name} ПОТОПИЛ корабль ({coord})! Осталось вражеских кораблей: {alive_ships}. Ход снова у {shooter.name}!"
        )
        return True, "sunk", f"☠️ Потоплен ({coord})! Стреляйте ещё!"

    match.last_event = f"💥 {shooter.name} попал в {coord}! Ход остаётся за {shooter.name}!"
    return True, "hit", f"💥 Попадание ({coord})! Стреляйте ещё!"


def _serialize_state(match: BattleshipMatch, viewer_idx: int) -> dict:
    me = match.players[viewer_idx]
    enemy = match.players[1 - viewer_idx]

    # Маскируем неподбитые корабли врага (1 -> 0), пока игра не завершена!
    enemy_view: list[list[int]] = []
    for r in range(10):
        row_v = []
        for c in range(10):
            val = enemy.board[r][c]
            if val == 1 and match.phase != "finished":
                row_v.append(0)
            else:
                row_v.append(val)
        enemy_view.append(row_v)

    my_alive = (
        sum(1 for sh in me.ships if any(me.board[sr][sc] == 1 for sr, sc in sh))
        if me.ready
        else 10
    )
    en_alive = (
        sum(1 for sh in enemy.ships if any(enemy.board[sr][sc] == 1 for sr, sc in sh))
        if enemy.ready
        else 10
    )

    return {
        "ok": True,
        "phase": match.phase,
        "my_idx": viewer_idx,
        "my_name": me.name,
        "enemy_name": enemy.name,
        "my_ready": me.ready,
        "enemy_ready": enemy.ready,
        "is_my_turn": match.phase == "battle" and match.turn_idx == viewer_idx,
        "winner_idx": match.winner_idx,
        "i_won": match.winner_idx == viewer_idx if match.winner_idx is not None else None,
        "finish_reason": match.finish_reason,
        "last_event": match.last_event,
        "my_board": me.board,
        "enemy_board": enemy_view,
        "my_ships_alive": my_alive,
        "enemy_ships_alive": en_alive,
    }


_BS_ERR_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Морской бой — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0b1324; color:#eef4ff; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; padding:20px; text-align:center; }
  .card { background:#152038; border:1px solid #263a61; border-radius:18px; padding:26px; max-width:360px; width:100%; }
  button { margin-top:16px; width:100%; padding:12px; border:none; border-radius:12px; background:#3b82f6; color:#fff; font-weight:700; font-size:15px; cursor:pointer; }
</style>
</head>
<body>
  <div class="card">
    <div style="font-size:44px">⚓</div>
    <h2>__TITLE__</h2>
    <p style="color:#a7b8d8;font-size:14px">__BODY__</p>
    <button onclick="if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.close();}else{window.close();}">Вернуться в чат</button>
  </div>
  <script>if(window.Telegram&&Telegram.WebApp){Telegram.WebApp.ready();Telegram.WebApp.expand();}</script>
</body>
</html>"""


_BS_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>Морской бой 10×10 — SchoolVips</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; user-select:none; }
  body {
    margin:0; padding:0; background:#091121; color:#eef4ff;
    font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  }
  .wrap { max-width:520px; margin:0 auto; padding:10px 10px 24px; display:flex; flex-direction:column; gap:10px; }
  .header {
    background:#13203a; border:1px solid #253b66; border-radius:14px; padding:10px 12px;
    display:flex; justify-content:space-between; align-items:center; gap:8px;
  }
  .title { font-weight:800; font-size:15px; }
  .score { font-size:13px; color:#9ec5ff; font-weight:700; }
  .banner {
    border-radius:12px; padding:10px 12px; font-weight:700; font-size:14px; text-align:center;
    background:#192a4c; border:1px solid #2d4a82;
  }
  .banner.myturn { background:#113b29; border-color:#22c55e; color:#86efac; }
  .banner.wait { background:#2a2438; border-color:#6d59a8; color:#d4c8ff; }
  .banner.win { background:#134224; border-color:#4ade80; color:#bbf7d0; font-size:16px; }
  .banner.lose { background:#451822; border-color:#f43f5e; color:#fecdd3; font-size:16px; }
  .log { font-size:12px; color:#9fb3d6; text-align:center; min-height:16px; }

  .sec-title { font-size:13px; font-weight:700; color:#9bc0f5; margin:2px 0 4px; display:flex; justify-content:space-between; }
  .grid-wrap { background:#101c33; border:1px solid #253b66; border-radius:14px; padding:8px; }
  .grid {
    display:grid; grid-template-columns:18px repeat(10, 1fr); gap:2px; width:100%;
  }
  .hdr { display:flex; align-items:center; justify-content:center; font-size:10px; color:#6d88b8; font-weight:700; }
  .cell {
    aspect-ratio:1/1; border-radius:4px; background:#16294a; border:1px solid #24406e;
    display:flex; align-items:center; justify-content:center; font-size:14px; cursor:pointer;
    transition:transform 0.08s;
  }
  .cell:active { transform:scale(0.92); }
  .cell.ship { background:#38bdf8; border-color:#7dd3fc; }
  .cell.miss { background:#0e1b33; border-color:#1c2e52; color:#5b7bb2; }
  .cell.hit { background:#b91c1c; border-color:#f87171; }
  .cell.sunk { background:#58101c; border-color:#fb7185; }
  .cell.enemy-cell:hover { border-color:#60a5fa; }

  .grid.mini { max-width:300px; margin:0 auto; }
  .grid.mini .cell { font-size:10px; border-radius:3px; cursor:default; }

  .controls { display:flex; flex-direction:column; gap:8px; }
  .ships-tray { display:grid; grid-template-columns:repeat(4, 1fr); gap:6px; }
  .ship-btn {
    background:#172848; border:2px solid #274373; border-radius:10px; padding:8px 4px;
    color:#e2eeff; font-size:12px; font-weight:700; cursor:pointer; text-align:center;
  }
  .ship-btn.active { border-color:#38bdf8; background:#1f3d6e; }
  .ship-btn.done { opacity:0.4; }
  .btn-row { display:flex; gap:8px; }
  .btn {
    flex:1; padding:11px 10px; border:none; border-radius:11px; font-size:14px; font-weight:700;
    cursor:pointer; color:#fff; background:#253c66;
  }
  .btn.primary { background:linear-gradient(135deg,#22c55e,#16a34a); }
  .btn.primary:disabled { opacity:0.45; cursor:default; }
  .btn.danger { background:#7f1d1d; color:#fecaca; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div class="title">🚢 Морской бой — SchoolVips</div>
    <div class="score" id="scoreLine">Подготовка</div>
  </div>
  <div class="banner" id="banner">Расставьте 10 кораблей на вашем поле</div>
  <div class="log" id="logLine">Нажмите на клетку, чтобы поставить корабль (или нажмите «Авто»)</div>

  <!-- Секция расстановки -->
  <div id="setupBox">
    <div class="grid-wrap">
      <div class="sec-title"><span>🛡 Ваше поле (10×10)</span><span id="orientLbl">Направление: Гориз. ➡️</span></div>
      <div class="grid" id="setupGrid"></div>
    </div>
    <div class="controls" style="margin-top:8px">
      <div class="ships-tray" id="shipsTray"></div>
      <div class="btn-row">
        <button class="btn" onclick="toggleOrient()">🔄 Повернуть</button>
        <button class="btn" onclick="autoPlace()">🎲 Авто</button>
        <button class="btn" onclick="clearSetup()">🗑 Сброс</button>
      </div>
      <button class="btn primary" id="readyBtn" disabled onclick="submitFleet()">⚓ Готов к бою!</button>
    </div>
  </div>

  <!-- Секция боя -->
  <div id="battleBox" style="display:none; flex-direction:column; gap:10px;">
    <div class="grid-wrap">
      <div class="sec-title"><span>🎯 Поле соперника (<span id="enName"></span>)</span><span id="enLeft"></span></div>
      <div class="grid" id="enemyGrid"></div>
    </div>
    <div class="grid-wrap">
      <div class="sec-title"><span>🛡 Ваш флот</span><span id="myLeft"></span></div>
      <div class="grid mini" id="myGrid"></div>
    </div>
    <div class="btn-row" id="battleActions">
      <button class="btn danger" onclick="surrenderMatch()">🏳️ Сдаться</button>
    </div>
    <button class="btn primary" id="closeBtn" style="display:none" onclick="closeApp()">↩️ Вернуться в беседу</button>
  </div>
</div>

<script>
const TOKEN = __TOKEN_JSON__;
const COLS = ["А","Б","В","Г","Д","Е","Ж","З","И","К"];
const TARGET_COUNTS = {4:1, 3:2, 2:3, 1:4};
const tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); }

let setupGrid = Array.from({length:10}, () => Array(10).fill(0));
let placedShips = []; // [{size, cells:[[r,c],...]}]
let selectedSize = 4;
let horiz = true;
let phase = "setup";
let myReady = false;
let isMyTurn = false;
let busy = false;

function countLeft(sz) {
  return TARGET_COUNTS[sz] - placedShips.filter(s => s.size === sz).length;
}

function canPlace(grid, r, c, sz, isH) {
  const cells = [];
  for (let i = 0; i < sz; i++) {
    const nr = isH ? r : r + i;
    const nc = isH ? c + i : c;
    if (nr < 0 || nr >= 10 || nc < 0 || nc >= 10) return null;
    cells.push([nr, nc]);
  }
  for (const [cr, cc] of cells) {
    for (let dr = -1; dr <= 1; dr++) {
      for (let dc = -1; dc <= 1; dc++) {
        const nr = cr + dr, nc = cc + dc;
        if (nr >= 0 && nr < 10 && nc >= 0 && nc < 10 && grid[nr][nc] === 1) return null;
      }
    }
  }
  return cells;
}

function toggleOrient() {
  horiz = !horiz;
  document.getElementById("orientLbl").textContent = horiz ? "Направление: Гориз. ➡️" : "Направление: Верт. ⬇️";
}

function clearSetup() {
  if (myReady) return;
  setupGrid = Array.from({length:10}, () => Array(10).fill(0));
  placedShips = [];
  selectedSize = 4;
  renderSetup();
}

function autoPlace() {
  if (myReady) return;
  const sizes = [4,3,3,2,2,2,1,1,1,1];
  for (let attempt = 0; attempt < 200; attempt++) {
    const g = Array.from({length:10}, () => Array(10).fill(0));
    const list = [];
    let ok = true;
    for (const sz of sizes) {
      let placed = false;
      for (let tries = 0; tries < 120; tries++) {
        const h = Math.random() < 0.5;
        const r = Math.floor(Math.random() * (h ? 10 : 11 - sz));
        const c = Math.floor(Math.random() * (h ? 11 - sz : 10));
        const cells = canPlace(g, r, c, sz, h);
        if (cells) {
          cells.forEach(([x,y]) => g[x][y] = 1);
          list.push({size: sz, cells});
          placed = true;
          break;
        }
      }
      if (!placed) { ok = false; break; }
    }
    if (ok) {
      setupGrid = g;
      placedShips = list;
      renderSetup();
      return;
    }
  }
}

function onSetupCellClick(r, c) {
  if (myReady) return;
  // Клик по уже стоящему кораблю — убирает его обратно в лоток
  if (setupGrid[r][c] === 1) {
    const idx = placedShips.findIndex(s => s.cells.some(([x,y]) => x === r && y === c));
    if (idx !== -1) {
      const removed = placedShips.splice(idx, 1)[0];
      removed.cells.forEach(([x,y]) => setupGrid[x][y] = 0);
      selectedSize = removed.size;
      renderSetup();
    }
    return;
  }
  if (countLeft(selectedSize) <= 0) {
    for (const sz of [4,3,2,1]) { if (countLeft(sz) > 0) { selectedSize = sz; break; } }
  }
  if (countLeft(selectedSize) <= 0) return;
  const cells = canPlace(setupGrid, r, c, selectedSize, horiz);
  if (!cells) {
    document.getElementById("logLine").textContent = "⚠️ Сюда нельзя поставить корабль (касание или край поля)!";
    return;
  }
  cells.forEach(([x,y]) => setupGrid[x][y] = 1);
  placedShips.push({size: selectedSize, cells});
  document.getElementById("logLine").textContent = "Корабль поставлен! Нажмите на корабль, чтобы убрать его.";
  if (countLeft(selectedSize) <= 0) {
    for (const sz of [4,3,2,1]) { if (countLeft(sz) > 0) { selectedSize = sz; break; } }
  }
  renderSetup();
}

function renderGrid(containerId, matrix, clickable, onClickCb, isEnemy) {
  const el = document.getElementById(containerId);
  el.innerHTML = "";
  const corner = document.createElement("div"); corner.className = "hdr"; el.appendChild(corner);
  for (let c = 0; c < 10; c++) {
    const h = document.createElement("div"); h.className = "hdr"; h.textContent = COLS[c]; el.appendChild(h);
  }
  for (let r = 0; r < 10; r++) {
    const rh = document.createElement("div"); rh.className = "hdr"; rh.textContent = String(r + 1); el.appendChild(rh);
    for (let c = 0; c < 10; c++) {
      const val = matrix[r][c];
      const cell = document.createElement("div");
      cell.className = "cell" + (isEnemy ? " enemy-cell" : "");
      if (val === 1) cell.classList.add("ship");
      else if (val === 2) { cell.classList.add("miss"); cell.textContent = "•"; }
      else if (val === 3) { cell.classList.add("hit"); cell.textContent = "💥"; }
      else if (val === 4) { cell.classList.add("sunk"); cell.textContent = "☠️"; }
      if (clickable) cell.onclick = () => onClickCb(r, c);
      el.appendChild(cell);
    }
  }
}

function renderSetup() {
  renderGrid("setupGrid", setupGrid, !myReady, onSetupCellClick, false);
  const tray = document.getElementById("shipsTray");
  tray.innerHTML = "";
  [4,3,2,1].forEach(sz => {
    const left = countLeft(sz);
    const b = document.createElement("button");
    b.className = "ship-btn" + (selectedSize === sz && left > 0 ? " active" : "") + (left === 0 ? " done" : "");
    b.innerHTML = "🟦".repeat(sz) + "<br>" + sz + "-пал: " + left;
    b.onclick = () => { if (left > 0) { selectedSize = sz; renderSetup(); } };
    tray.appendChild(b);
  });
  const totalPlaced = placedShips.length;
  const rBtn = document.getElementById("readyBtn");
  rBtn.disabled = myReady || totalPlaced !== 10;
  rBtn.textContent = myReady ? "⏳ Ждём готовности соперника..." : ("⚓ Готов к бою! (" + totalPlaced + "/10)");
}

async function submitFleet() {
  if (myReady || placedShips.length !== 10) return;
  const rBtn = document.getElementById("readyBtn");
  rBtn.disabled = true;
  rBtn.textContent = "⏳ Отправка флота...";
  try {
    const resp = await fetch("/bs/place", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({token: TOKEN, grid: setupGrid})
    });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      alert(data.error || "Ошибка расстановки!");
      rBtn.disabled = false;
      renderSetup();
      return;
    }
    myReady = true;
    applyState(data.state);
  } catch (e) {
    rBtn.disabled = false;
    alert("Ошибка сети, попробуйте снова.");
  }
}

async function fireAt(r, c) {
  if (!isMyTurn || busy || phase !== "battle") return;
  busy = true;
  try {
    const resp = await fetch("/bs/fire", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({token: TOKEN, r, c})
    });
    const data = await resp.json();
    if (data.state) applyState(data.state);
    if (!resp.ok && data.error) {
      document.getElementById("logLine").textContent = "⚠️ " + data.error;
    }
  } finally {
    busy = false;
  }
}

async function surrenderMatch() {
  if (!confirm("Точно сдаться и отдать победу сопернику?")) return;
  const resp = await fetch("/bs/surrender", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({token: TOKEN})
  });
  const data = await resp.json();
  if (data.state) applyState(data.state);
}

function closeApp() {
  if (tg) tg.close(); else window.close();
}

function applyState(st) {
  if (!st || !st.ok) return;
  phase = st.phase;
  myReady = st.my_ready;
  isMyTurn = st.is_my_turn;

  const banner = document.getElementById("banner");
  const score = document.getElementById("scoreLine");
  const log = document.getElementById("logLine");
  banner.className = "banner";

  if (phase === "setup") {
    document.getElementById("setupBox").style.display = "block";
    document.getElementById("battleBox").style.display = "none";
    score.textContent = "vs " + st.enemy_name;
    if (myReady) {
      banner.classList.add("wait");
      banner.textContent = "⏳ Вы готовы! Ждём, пока " + st.enemy_name + " расставит флот...";
    } else {
      banner.textContent = "⚓ Расставьте 10 кораблей на поле";
    }
    renderSetup();
    return;
  }

  document.getElementById("setupBox").style.display = "none";
  document.getElementById("battleBox").style.display = "flex";
  document.getElementById("enName").textContent = st.enemy_name;
  document.getElementById("enLeft").textContent = "Кораблей: " + st.enemy_ships_alive + "/10";
  document.getElementById("myLeft").textContent = "Кораблей: " + st.my_ships_alive + "/10";
  score.textContent = "Вы " + st.my_ships_alive + " : " + st.enemy_ships_alive + " Враг";
  log.textContent = st.last_event || "";

  renderGrid("enemyGrid", st.enemy_board, phase === "battle" && isMyTurn, fireAt, true);
  renderGrid("myGrid", st.my_board, false, null, false);

  if (phase === "battle") {
    if (isMyTurn) {
      banner.classList.add("myturn");
      banner.textContent = "🟢 ВАШ ХОД — стреляйте по полю врага!";
    } else {
      banner.classList.add("wait");
      banner.textContent = "⏳ Ход соперника (" + st.enemy_name + ")...";
    }
  } else if (phase === "finished") {
    document.getElementById("battleActions").style.display = "none";
    document.getElementById("closeBtn").style.display = "block";
    if (st.i_won) {
      banner.classList.add("win");
      banner.textContent = "🏆 ПОБЕДА! Вы разгромили флот " + st.enemy_name + "!";
    } else {
      banner.classList.add("lose");
      banner.textContent = "💀 ПОРАЖЕНИЕ! Победил " + st.enemy_name;
    }
  }
}

async function pollState() {
  try {
    const resp = await fetch("/bs/state?token=" + encodeURIComponent(TOKEN));
    if (resp.ok) {
      const data = await resp.json();
      if (data.ok) applyState(data);
    }
  } catch (e) {}
}

renderSetup();
pollState();
setInterval(() => { if (phase !== "finished") pollState(); }, 950);
</script>
</body>
</html>"""


def _render_bs_err(title: str, body: str) -> str:
    return _BS_ERR_HTML.replace("__TITLE__", html.escape(title)).replace("__BODY__", html.escape(body))


async def _handle_bs_play(request: web.Request) -> web.Response:
    token = (request.query.get("token") or "").strip()
    found = get_bs_by_token(token)
    if not found:
        return web.Response(
            text=_render_bs_err("Бой завершён", "Эта партия Морского боя уже окончена или отменена."),
            content_type="text/html",
            charset="utf-8",
        )
    page = _BS_HTML.replace("__TOKEN_JSON__", json.dumps(token))
    return web.Response(text=page, content_type="text/html", charset="utf-8")


async def _handle_bs_state(request: web.Request) -> web.Response:
    token = (request.query.get("token") or "").strip()
    found = get_bs_by_token(token)
    if not found:
        return web.json_response({"ok": False, "error": "Бой не найден"}, status=404)
    match, idx = found
    return web.json_response(_serialize_state(match, idx))


async def _handle_bs_place(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
    token = str(payload.get("token") or "").strip()
    found = get_bs_by_token(token)
    if not found:
        return web.json_response({"ok": False, "error": "Бой не найден"}, status=404)
    match, idx = found
    if match.phase != "setup":
        return web.json_response({"ok": False, "error": "Расстановка уже завершена."}, status=409)

    ok, ships, err = validate_fleet_placement(payload.get("grid"))
    if not ok:
        return web.json_response({"ok": False, "error": err}, status=400)

    me = match.players[idx]
    me.board = [[0] * 10 for _ in range(10)]
    for sh in ships:
        for sr, sc in sh:
            me.board[sr][sc] = 1
    me.ships = ships
    me.ready = True
    match.last_move_at = time.time()

    if all(p.ready for p in match.players):
        match.phase = "battle"
        match.started_at = time.time()
        match.turn_idx = random.choice([0, 1])
        first_p = match.players[match.turn_idx]
        match.last_event = f"⚔️ Оба флота готовы! Первым стреляет {first_p.name}!"
    else:
        match.last_event = f"⚓ {me.name} расставил флот и ждёт соперника..."

    return web.json_response({"ok": True, "state": _serialize_state(match, idx)})


async def _handle_bs_fire(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
    token = str(payload.get("token") or "").strip()
    found = get_bs_by_token(token)
    if not found:
        return web.json_response({"ok": False, "error": "Бой не найден"}, status=404)
    match, idx = found
    try:
        r = int(payload.get("r"))
        c = int(payload.get("c"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "error": "Неверные координаты."}, status=400)

    ok, outcome, msg = apply_battleship_shot(match, idx, r, c)
    if not ok:
        return web.json_response(
            {"ok": False, "error": msg, "state": _serialize_state(match, idx)}, status=400
        )

    if outcome == "win" and match.on_finish and not match.finish_notified:
        match.finish_notified = True
        await match.on_finish(match)

    return web.json_response({"ok": True, "outcome": outcome, "message": msg, "state": _serialize_state(match, idx)})


async def _handle_bs_surrender(request: web.Request) -> web.Response:
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Некорректный JSON"}, status=400)
    token = str(payload.get("token") or "").strip()
    found = get_bs_by_token(token)
    if not found:
        return web.json_response({"ok": False, "error": "Бой не найден"}, status=404)
    match, idx = found
    if match.phase != "finished":
        match.phase = "finished"
        match.winner_idx = 1 - idx
        match.finish_reason = f"{match.players[idx].name} сдался."
        match.last_event = f"🏳️ {match.players[idx].name} сдался! Победа за {match.players[1 - idx].name}!"
        if match.on_finish and not match.finish_notified:
            match.finish_notified = True
            await match.on_finish(match)
    return web.json_response({"ok": True, "state": _serialize_state(match, idx)})


def register_battleship_routes(app: web.Application) -> None:
    app.router.add_get("/bs/play", _handle_bs_play)
    app.router.add_get("/bs/state", _handle_bs_state)
    app.router.add_post("/bs/place", _handle_bs_place)
    app.router.add_post("/bs/fire", _handle_bs_fire)
    app.router.add_post("/bs/surrender", _handle_bs_surrender)
