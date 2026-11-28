"""
Асинхронный UDP-клиент протокола Valve A2S для серверов Counter-Strike 1.6 (GoldSrc / HLDS / ReHLDS / Source).

Поддерживает:
- A2S_INFO (0x54) с автоматической обработкой challenge-пакетов (0x41)
- Парсинг обоих форматов ответа: Source/ReHLDS (0x49 'I') и классический GoldSrc (0x6D 'm')
- A2S_PLAYER (0x55) с двухэтапным challenge-рукопожатием (0x41 -> 0x44 'D')
- Сборку фрагментированных (split) UDP-пакетов (0xFFFFFFFE) для серверов с большим онлайном
- Декодирование русских ников (UTF-8 с откатом на CP1251)
"""

from __future__ import annotations

import asyncio
import re
import socket
import struct
from dataclasses import dataclass, field

A2S_HEADER_SINGLE = b"\xFF\xFF\xFF\xFF"
A2S_HEADER_SPLIT = b"\xFF\xFF\xFF\xFE"

A2S_INFO_REQUEST = b"\xFF\xFF\xFF\xFFTSource Engine Query\x00"
A2S_PLAYER_REQUEST_PREFIX = b"\xFF\xFF\xFF\xFF\x55"
A2S_CHALLENGE_DUMMY = b"\xFF\xFF\xFF\xFF"

S2C_CHALLENGE = 0x41
S2A_INFO_SOURCE = 0x49   # 'I'
S2A_INFO_GOLDSRC = 0x6D  # 'm'
S2A_PLAYER = 0x44        # 'D'

_HOST_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


@dataclass(slots=True)
class PlayerInfo:
    index: int
    name: str
    score: int
    duration: float


@dataclass(slots=True)
class ServerInfo:
    name: str
    map_name: str
    folder: str
    game: str
    players_count: int
    max_players: int
    bots_count: int = 0
    protocol: int = 48
    password_protected: bool = False
    vac_secured: bool = False


@dataclass(slots=True)
class ServerStatus:
    host: str
    port: int
    online: bool
    info: ServerInfo | None = None
    players: list[PlayerInfo] = field(default_factory=list)
    error: str | None = None
    ping_ms: int | None = None


def parse_server_address(raw: str) -> tuple[str, int] | None:
    """
    Разобрать строку адреса CS 1.6 сервера.
    Принимает форматы: '1.2.3.4:27015', '1.2.3.4', 'connect 1.2.3.4:27015', 'play.schoolvips.ru:27016'.
    """
    cleaned = raw.strip()
    if cleaned.lower().startswith("connect "):
        cleaned = cleaned[8:].strip()
    if not cleaned:
        return None

    # Берём первый токен до пробела, если передано вместе с названием
    token = cleaned.split()[0].strip()
    if ":" in token:
        host_part, port_part = token.rsplit(":", 1)
        if not port_part.isdigit():
            return None
        port = int(port_part)
        if not (1 <= port <= 65535):
            return None
    else:
        host_part = token
        port = 27015

    host_part = host_part.strip()
    if not host_part or len(host_part) > 253 or not _HOST_RE.match(host_part):
        return None
    return host_part, port


def _decode_str(raw: bytes) -> str:
    for enc in ("utf-8", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_cstring(data: bytes, offset: int) -> tuple[str, int]:
    end = data.find(b"\x00", offset)
    if end == -1:
        return _decode_str(data[offset:]), len(data)
    return _decode_str(data[offset:end]), end + 1


def parse_a2s_info(payload: bytes) -> ServerInfo:
    """Разобрать полезную нагрузку ответа A2S_INFO (без 4-байтного заголовка FF FF FF FF)."""
    if not payload:
        raise ValueError("Пустой ответ A2S_INFO")

    header = payload[0]
    offset = 1

    if header == S2A_INFO_SOURCE:
        if len(payload) < 6:
            raise ValueError("Слишком короткий пакет A2S_INFO (Source)")
        protocol = payload[offset]
        offset += 1
        name, offset = _read_cstring(payload, offset)
        map_name, offset = _read_cstring(payload, offset)
        folder, offset = _read_cstring(payload, offset)
        game, offset = _read_cstring(payload, offset)
        if offset + 2 > len(payload):
            raise ValueError("Повреждённый пакет A2S_INFO (app_id)")
        # app_id (uint16)
        offset += 2
        if offset + 7 > len(payload):
            raise ValueError("Повреждённый пакет A2S_INFO (счётчики игроков)")
        players_count = payload[offset]
        max_players = payload[offset + 1]
        bots_count = payload[offset + 2]
        # server_type = payload[offset + 3]
        # environment = payload[offset + 4]
        visibility = payload[offset + 5]
        vac = payload[offset + 6]
        return ServerInfo(
            name=name.strip(),
            map_name=map_name.strip(),
            folder=folder.strip(),
            game=game.strip(),
            players_count=players_count,
            max_players=max_players,
            bots_count=bots_count,
            protocol=protocol,
            password_protected=bool(visibility),
            vac_secured=bool(vac),
        )

    if header == S2A_INFO_GOLDSRC:
        # Устаревший формат GoldSrc ('m'): address, name, map, folder, game, players, max, protocol, ...
        _address, offset = _read_cstring(payload, offset)
        name, offset = _read_cstring(payload, offset)
        map_name, offset = _read_cstring(payload, offset)
        folder, offset = _read_cstring(payload, offset)
        game, offset = _read_cstring(payload, offset)
        if offset + 3 > len(payload):
            raise ValueError("Повреждённый пакет A2S_INFO (GoldSrc)")
        players_count = payload[offset]
        max_players = payload[offset + 1]
        protocol = payload[offset + 2]
        offset += 3
        visibility = payload[offset + 2] if offset + 2 < len(payload) else 0
        return ServerInfo(
            name=name.strip(),
            map_name=map_name.strip(),
            folder=folder.strip(),
            game=game.strip(),
            players_count=players_count,
            max_players=max_players,
            bots_count=0,
            protocol=protocol,
            password_protected=bool(visibility),
            vac_secured=False,
        )

    raise ValueError(f"Неожиданный заголовок A2S_INFO: 0x{header:02X}")


def parse_a2s_players(payload: bytes) -> list[PlayerInfo]:
    """Разобрать полезную нагрузку ответа A2S_PLAYER (без 4-байтного заголовка FF FF FF FF)."""
    if len(payload) < 2 or payload[0] != S2A_PLAYER:
        raise ValueError("Неожиданный заголовок A2S_PLAYER")

    player_count = payload[1]
    offset = 2
    players: list[PlayerInfo] = []

    for _ in range(player_count):
        if offset >= len(payload):
            break
        index = payload[offset]
        offset += 1
        name, offset = _read_cstring(payload, offset)
        if offset + 8 > len(payload):
            break
        score, duration = struct.unpack_from("<if", payload, offset)
        offset += 8
        # Фильтруем пустые строки от подключающихся клиентов, если их нет имени и нулевые очки
        clean_name = name.strip()
        if not clean_name:
            clean_name = "(Подключается...)"
        players.append(
            PlayerInfo(
                index=index,
                name=clean_name,
                score=score,
                duration=max(0.0, float(duration)),
            )
        )

    # Сортируем игроков по фрагам (убывание), затем по времени на сервере
    players.sort(key=lambda p: (p.score, p.duration), reverse=True)
    return players


class _A2SProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.error: Exception | None = None

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.queue.put_nowait(data)

    def error_received(self, exc: Exception) -> None:
        self.error = exc


async def _recv_packet(protocol: _A2SProtocol, timeout: float) -> bytes:
    """Получить целый A2S-пакет (включая сборку split-пакетов GoldSrc / Source)."""
    first = await asyncio.wait_for(protocol.queue.get(), timeout=timeout)
    if len(first) < 5:
        raise ValueError("Слишком короткий UDP-ответ от сервера")

    if first[:4] == A2S_HEADER_SINGLE:
        return first[4:]

    if first[:4] != A2S_HEADER_SPLIT:
        raise ValueError("Неизвестный заголовок UDP-пакета")

    # Сборка фрагментированного пакета (GoldSrc / Source)
    fragments: dict[int, bytes] = {}
    total_packets: int | None = None

    def _add_fragment(pkt: bytes) -> None:
        nonlocal total_packets
        if len(pkt) < 10 or pkt[:4] != A2S_HEADER_SPLIT:
            return
        # Определяем GoldSrc vs Source формат заголовка
        # GoldSrc: [4:8]=request_id, [8]=(packet_num << 4) | total_packets, [9:]=payload
        # В GoldSrc в 0-м пакете payload начинается с FF FF FF FF
        b8 = pkt[8]
        gs_num = (b8 >> 4) & 0x0F
        gs_total = b8 & 0x0F
        is_goldsrc = (
            gs_total >= 2
            and gs_num < gs_total
            and (pkt[9:13] == A2S_HEADER_SINGLE or (gs_num > 0 and total_packets == gs_total))
        )
        if is_goldsrc:
            total_packets = gs_total
            fragments[gs_num] = pkt[9:]
        else:
            # Source split: [4:8]=id, [8]=total, [9]=num, [10:12]=size (optional)
            if len(pkt) < 12:
                return
            src_total = pkt[8]
            src_num = pkt[9]
            total_packets = src_total
            # Проверяем наличие 2-байтного поля split_size
            payload_start = 12 if (src_num == 0 and pkt[12:16] == A2S_HEADER_SINGLE) else 10
            if payload_start == 10 and src_num > 0 and len(pkt) > 12:
                payload_start = 12
            fragments[src_num] = pkt[payload_start:]

    _add_fragment(first)
    deadline = asyncio.get_running_loop().time() + timeout
    while total_packets is None or len(fragments) < total_packets:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        nxt = await asyncio.wait_for(protocol.queue.get(), timeout=remaining)
        _add_fragment(nxt)

    assembled = b"".join(fragments[i] for i in sorted(fragments))
    if assembled.startswith(A2S_HEADER_SINGLE):
        return assembled[4:]
    return assembled


async def _query_a2s_info(
    loop: asyncio.AbstractEventLoop, resolved_ip: str, port: int, timeout: float
) -> tuple[ServerInfo, int]:
    """Отдельный UDP-запрос A2S_INFO (изолирован от A2S_PLAYER для совместимости с Reunion Hybrid)."""
    transport = None
    try:
        transport, protocol = await loop.create_datagram_endpoint(
            _A2SProtocol,
            remote_addr=(resolved_ip, port),
        )
        t_start = loop.time()
        transport.sendto(A2S_INFO_REQUEST)
        info_payload = await _recv_packet(protocol, timeout)
        ping_ms = max(1, int((loop.time() - t_start) * 1000))

        if info_payload and info_payload[0] == S2C_CHALLENGE and len(info_payload) >= 5:
            challenge = info_payload[1:5]
            transport.sendto(A2S_INFO_REQUEST + challenge)
            info_payload = await _recv_packet(protocol, timeout)

        return parse_a2s_info(info_payload), ping_ms
    finally:
        if transport is not None:
            transport.close()


async def _query_a2s_players(
    loop: asyncio.AbstractEventLoop, resolved_ip: str, port: int, timeout: float
) -> list[PlayerInfo]:
    """Отдельный UDP-запрос A2S_PLAYER (challenge 0x41 -> список игроков 0x44)."""
    transport = None
    try:
        transport, protocol = await loop.create_datagram_endpoint(
            _A2SProtocol,
            remote_addr=(resolved_ip, port),
        )
        transport.sendto(A2S_PLAYER_REQUEST_PREFIX + A2S_CHALLENGE_DUMMY)
        p_payload = await _recv_packet(protocol, timeout)

        if p_payload and p_payload[0] == S2C_CHALLENGE and len(p_payload) >= 5:
            challenge = p_payload[1:5]
            transport.sendto(A2S_PLAYER_REQUEST_PREFIX + challenge)
            p_payload = await _recv_packet(protocol, timeout)

        if p_payload and p_payload[0] == S2A_PLAYER:
            return parse_a2s_players(p_payload)
        return []
    except (asyncio.TimeoutError, ValueError):
        return []
    finally:
        if transport is not None:
            transport.close()


async def query_cs16_server(host: str, port: int = 27015, timeout: float = 3.0) -> ServerStatus:
    """
    Опросить CS 1.6 сервер по протоколу Valve A2S (A2S_INFO + A2S_PLAYER).
    Использует отдельные UDP-сокеты для INFO и PLAYER, чтобы гибридные ответы
    Reunion (0x6D + 0x49) не мешали получению списка игроков (0x44).
    """
    loop = asyncio.get_running_loop()
    try:
        addr_info = await asyncio.wait_for(
            loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM),
            timeout=timeout,
        )
        resolved_ip = addr_info[0][4][0]
    except Exception:
        return ServerStatus(
            host=host,
            port=port,
            online=False,
            error="Не удалось определить IP-адрес хоста.",
        )

    try:
        (server_info, ping_ms), players = await asyncio.gather(
            _query_a2s_info(loop, resolved_ip, port, timeout),
            _query_a2s_players(loop, resolved_ip, port, timeout),
        )
        return ServerStatus(
            host=host,
            port=port,
            online=True,
            info=server_info,
            players=players,
            ping_ms=ping_ms,
        )
    except asyncio.TimeoutError:
        return ServerStatus(
            host=host,
            port=port,
            online=False,
            error="Сервер не ответил вовремя (офлайн или перезагружается).",
        )
    except Exception as exc:
        return ServerStatus(
            host=host,
            port=port,
            online=False,
            error=f"Ошибка опроса сервера: {exc}",
        )
