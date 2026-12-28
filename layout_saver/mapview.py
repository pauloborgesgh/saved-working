"""Renderização ASCII do layout salvo (monitores + janelas) para o terminal."""

from __future__ import annotations

from typing import Any

from .bridge import MonitorInfo

# Tag de cada célula: "<tipo>:<conector>" — o TUI usa para colorir por monitor.
Cell = tuple[str, str]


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


def _put(grid: list[list[Cell]], x: int, y: int, ch: str, tag: str = "") -> None:
    if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
        grid[y][x] = (ch, tag)


def _hline(grid: list[list[Cell]], x: int, y: int, w: int, ch: str = "─", tag: str = "") -> None:
    for i in range(x, x + w):
        _put(grid, i, y, ch, tag)


def _vline(grid: list[list[Cell]], x: int, y: int, h: int, ch: str = "│", tag: str = "") -> None:
    for j in range(y, y + h):
        _put(grid, x, j, ch, tag)


def _draw_rect(grid: list[list[Cell]], x: int, y: int, w: int, h: int, tag: str = "") -> None:
    if w <= 0 or h <= 0:
        return
    _hline(grid, x, y, w, tag=tag)
    _hline(grid, x, y + h - 1, w, tag=tag)
    _vline(grid, x, y, h, tag=tag)
    _vline(grid, x + w - 1, y, h, tag=tag)
    if w > 1 and h > 1:
        _put(grid, x, y, "┌", tag)
        _put(grid, x + w - 1, y, "┐", tag)
        _put(grid, x, y + h - 1, "└", tag)
        _put(grid, x + w - 1, y + h - 1, "┘", tag)


def _write(grid: list[list[Cell]], x: int, y: int, text: str, tag: str = "") -> None:
    for i, ch in enumerate(text):
        _put(grid, x + i, y, ch, tag)


def _trunc(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def _window_connector(win: dict[str, Any], monitors: list[MonitorInfo]) -> str:
    """Conector do monitor da janela: campo salvo, ou contenção do centro."""
    conn = (win.get("monitor_connector") or "").strip()
    if conn:
        return conn
    try:
        cx = float(win.get("x", 0)) + float(win.get("width", 0)) / 2.0
        cy = float(win.get("y", 0)) + float(win.get("height", 0)) / 2.0
    except (TypeError, ValueError):
        return ""
    for m in monitors:
        if m.x <= cx < m.x + m.width and m.y <= cy < m.y + m.height:
            return m.connector
    return ""


def render_map_cells(
    monitors: list[MonitorInfo],
    windows: list[dict[str, Any]],
    cols: int,
    rows: int,
    dim_indices: set[int] | None = None,
    overlays: list[tuple[dict[str, Any], str]] | None = None,
) -> list[list[Cell]]:
    """Desenha monitores e janelas em um grid de células (char, tag de cor).

    ``dim_indices`` esmaece janelas salvas por índice (ex.: ainda não abertas).
    ``overlays`` são janelas extras desenhadas por cima, cada uma com um tipo
    de tag (ex.: "open" para abertas do layout, "extra" para fora dele).
    """
    cols = max(10, int(cols))
    rows = max(4, int(rows))
    grid: list[list[Cell]] = [[(" ", "") for _ in range(cols)] for _ in range(rows)]

    valid = [m for m in monitors if m.width > 0 and m.height > 0]
    if not valid:
        _write(grid, 0, 0, "(nenhum monitor com geometria válida)")
        return grid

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

    monitor_cells: list[tuple[int, int, int, str, str]] = []
    # (cx, cy, cw, ch, nome, tag_borda, tag_label)
    draw_items: list[tuple[int, int, int, int, str, str, str]] = []

    def window_tag(conn: str, dim: bool) -> tuple[str, str]:
        return (f"wind:{conn}" if dim else f"win:{conn}",
                f"wlbd:{conn}" if dim else f"wlbl:{conn}")

    def add_window(w: dict[str, Any], border_tag: str, label_tag: str) -> None:
        try:
            wx = float(w.get("x", 0))
            wy = float(w.get("y", 0))
            ww = float(w.get("width", 0))
            wh = float(w.get("height", 0))
        except (TypeError, ValueError):
            return
        if ww <= 0 or wh <= 0:
            return
        cx, cy = to_cell(wx, wy)
        cw = max(2, int(round(ww * scale)))
        ch = max(1, int(round(wh * scale / 2.0)))
        _draw_rect(grid, cx, cy, cw, ch, tag=border_tag)
        name = w.get("app_name") or w.get("wm_class") or w.get("title") or "App"
        draw_items.append((cx, cy, cw, ch, str(name), border_tag, label_tag))

    # 1. Monitores (fundo)
    for m in valid:
        conn = m.connector or m.name
        cx, cy = to_cell(m.x, m.y)
        cw = max(2, int(round(m.width * scale)))
        ch = max(1, int(round(m.height * scale / 2.0)))
        _draw_rect(grid, cx, cy, cw, ch, tag=f"mon:{conn}")
        if conn:
            monitor_cells.append((cx, cy, cw, str(conn), conn))

    # 2. Janelas salvas + overlays vivos (por cima, nesta ordem)
    for wi, w in enumerate(windows):
        conn = _window_connector(w, valid)
        dim = dim_indices is not None and wi in dim_indices
        border_tag, label_tag = window_tag(conn, dim)
        add_window(w, border_tag, label_tag)
    for w, kind in overlays or []:
        conn = _window_connector(w, valid)
        add_window(w, f"{kind}:{conn}", f"{kind}l:{conn}")

    # 3. Labels por último: monitores na borda superior, janelas no interior
    #    com stagger vertical para evitar sobreposição de textos.
    occupied: set[tuple[int, int]] = set()

    for cx, cy, cw, label, conn in monitor_cells:
        if cw < 6:
            continue
        text = _trunc(label, cw - 2)
        for i, ch_ in enumerate(text):
            cell = (cx + 1 + i, cy)
            if cell not in occupied:
                _put(grid, *cell, ch_, f"mlbl:{conn}")
                occupied.add(cell)

    for cx, cy, cw, ch, name, _bt, lt in draw_items:
        if cw < 6 or ch < 3:
            continue
        text = _trunc(name, cw - 2)
        for row in range(cy + 1, cy + ch - 1):
            cells = [(cx + 1 + i, row) for i in range(len(text))]
            if all(cell not in occupied for cell in cells):
                for cell, ch_ in zip(cells, text):
                    _put(grid, *cell, ch_, lt)
                    occupied.add(cell)
                break

    return grid


def render_map(
    monitors: list[MonitorInfo],
    windows: list[dict[str, Any]],
    cols: int,
    rows: int,
) -> list[str]:
    """Desenha monitores e janelas salvas em um grid ASCII de `cols`x`rows`."""
    return [
        "".join(ch for ch, _tag in row)
        for row in render_map_cells(monitors, windows, cols, rows)
    ]
