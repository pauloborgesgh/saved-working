"""Renderização ASCII do layout salvo (monitores + janelas) para o terminal."""

from __future__ import annotations

from typing import Any

from .bridge import MonitorInfo


def monitors_from_layout(layout: dict[str, Any]) -> list[MonitorInfo]:
    """Reconstrói MonitorInfo a partir do snapshot de monitores salvo no layout."""
    saved = layout.get("monitors") or {}
    monitors: list[MonitorInfo] = []
    for data in saved.values():
        if not isinstance(data, dict):
            continue
        try:
            monitors.append(
                MonitorInfo(
                    index=int(data.get("index", 0)),
                    connector=str(data.get("connector", "")),
                    name=str(data.get("name", "")),
                    x=int(data.get("x", 0)),
                    y=int(data.get("y", 0)),
                    width=int(data.get("width", 0)),
                    height=int(data.get("height", 0)),
                    scale=float(data.get("scale", 1.0)),
                    primary=bool(data.get("primary", False)),
                )
            )
        except (TypeError, ValueError):
            continue
    monitors.sort(key=lambda m: (m.x, m.y))
    return monitors


def _put(grid: list[list[str]], x: int, y: int, ch: str) -> None:
    if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
        grid[y][x] = ch


def _hline(grid: list[list[str]], x: int, y: int, w: int, ch: str = "─") -> None:
    for i in range(x, x + w):
        _put(grid, i, y, ch)


def _vline(grid: list[list[str]], x: int, y: int, h: int, ch: str = "│") -> None:
    for j in range(y, y + h):
        _put(grid, x, j, ch)


def _draw_rect(grid: list[list[str]], x: int, y: int, w: int, h: int) -> None:
    if w <= 0 or h <= 0:
        return
    _hline(grid, x, y, w)
    _hline(grid, x, y + h - 1, w)
    _vline(grid, x, y, h)
    _vline(grid, x + w - 1, y, h)
    if w > 1 and h > 1:
        _put(grid, x, y, "┌")
        _put(grid, x + w - 1, y, "┐")
        _put(grid, x, y + h - 1, "└")
        _put(grid, x + w - 1, y + h - 1, "┘")


def _write(grid: list[list[str]], x: int, y: int, text: str) -> None:
    for i, ch in enumerate(text):
        _put(grid, x + i, y, ch)


def _trunc(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def render_map(
    monitors: list[MonitorInfo],
    windows: list[dict[str, Any]],
    cols: int,
    rows: int,
) -> list[str]:
    """Desenha monitores e janelas salvas em um grid ASCII de `cols`x`rows`."""
    cols = max(10, int(cols))
    rows = max(4, int(rows))
    grid = [[" "] * cols for _ in range(rows)]

    valid = [m for m in monitors if m.width > 0 and m.height > 0]
    if not valid:
        _write(grid, 0, 0, "(nenhum monitor com geometria válida)")
        return ["".join(r) for r in grid]

    min_x = min(m.x for m in valid)
    min_y = min(m.y for m in valid)
    max_x = max(m.x + m.width for m in valid)
    max_y = max(m.y + m.height for m in valid)
    span_w = max(1, max_x - min_x)
    span_h = max(1, max_y - min_y)

    # Uma linha de caractere ≈ 2x mais alta que larga: compensa no eixo Y.
    scale = min(cols / span_w, (rows * 2.0) / span_h)

    def to_cell(px: float, py: float) -> tuple[int, int]:
        return (
            int(round((px - min_x) * scale)),
            int(round((py - min_y) * scale / 2.0)),
        )

    monitor_cells: list[tuple[int, int, int, str]] = []
    window_cells: list[tuple[int, int, int, int, str]] = []

    # 1. Monitores (fundo)
    for m in valid:
        cx, cy = to_cell(m.x, m.y)
        cw = max(2, int(round(m.width * scale)))
        ch = max(1, int(round(m.height * scale / 2.0)))
        _draw_rect(grid, cx, cy, cw, ch)
        label = m.connector or m.name
        if label:
            monitor_cells.append((cx, cy, cw, str(label)))

    # 2. Janelas salvas (por cima)
    for w in windows:
        try:
            wx = float(w.get("x", 0))
            wy = float(w.get("y", 0))
            ww = float(w.get("width", 0))
            wh = float(w.get("height", 0))
        except (TypeError, ValueError):
            continue
        if ww <= 0 or wh <= 0:
            continue
        cx, cy = to_cell(wx, wy)
        cw = max(2, int(round(ww * scale)))
        ch = max(1, int(round(wh * scale / 2.0)))
        _draw_rect(grid, cx, cy, cw, ch)
        name = w.get("app_name") or w.get("wm_class") or w.get("title") or "App"
        window_cells.append((cx, cy, cw, ch, str(name)))

    # 3. Labels por último: monitores na borda superior, janelas no interior
    #    com stagger vertical para evitar sobreposição de textos.
    occupied: set[tuple[int, int]] = set()

    for cx, cy, cw, label in monitor_cells:
        if cw < 6:
            continue
        text = _trunc(label, cw - 2)
        for i, ch_ in enumerate(text):
            cell = (cx + 1 + i, cy)
            if cell not in occupied:
                _put(grid, *cell, ch_)
                occupied.add(cell)

    for cx, cy, cw, ch, name in window_cells:
        if cw < 6 or ch < 3:
            continue
        text = _trunc(name, cw - 2)
        for row in range(cy + 1, cy + ch - 1):
            cells = [(cx + 1 + i, row) for i in range(len(text))]
            if all(cell not in occupied for cell in cells):
                for cell, ch_ in zip(cells, text):
                    _put(grid, *cell, ch_)
                    occupied.add(cell)
                break

    return ["".join(row) for row in grid]
