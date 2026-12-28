"""Interface interativa no terminal (curses) para gerenciar layouts de tela."""

from __future__ import annotations

import curses
import queue
import shlex
import threading
import time
from typing import Any

from . import bridge, mapview, notify, restore, store
from .apps import DesktopIndex, format_command, get_ancestor_pids, is_self_terminal_window
from .bridge import BridgeError, MonitorInfo


def _trunc(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def _safe_addstr(win: curses.window, y: int, x: int, text: str, max_w: int, attr: int = 0) -> None:
    if max_w <= 0 or y < 0 or x < 0:
        return
    h, w = win.getmaxyx()
    if y >= h or x >= w:
        return
    limit = min(max_w, w - x)
    if limit <= 0:
        return
    try:
        win.addnstr(y, x, text, limit, attr)
    except curses.error:
        pass


def _state_badges(w: dict[str, Any]) -> str:
    badges: list[str] = []
    if w.get("fullscreen"):
        badges.append("FULL")
    elif w.get("maximized"):
        badges.append("MAX")
    if w.get("minimized"):
        badges.append("MIN")
    ws = int(w.get("workspace", 0))
    if ws > 0:
        badges.append(f"WS{ws + 1}")
    return " ".join(f"[{b}]" for b in badges)


def _group_by_monitor(windows: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]], str]]:
    """Agrupa janelas por monitor. Retorna (rótulo, janelas, conector)."""
    groups: dict[str, tuple[list[dict[str, Any]], str]] = {}
    order: list[str] = []
    for w in windows:
        conn = (w.get("monitor_connector") or "").strip()
        mname = (w.get("monitor_name") or "").strip()
        if conn and mname and mname != conn:
            label = f"{mname} ({conn})"
        else:
            label = conn or mname or f"Monitor {w.get('monitor_index', 0)}"
        if label not in groups:
            groups[label] = ([], conn)
            order.append(label)
        groups[label][0].append(w)
    return [(label, items, conn) for label, (items, conn) in ((l, groups[l]) for l in order)]


class LayoutTUI:
    _MONITOR_PALETTE = (1, 6, 4, 2, 7, 8, 3)

    def __init__(self, stdscr: curses.window) -> None:
        self.stdscr = stdscr
        self.desktop_index = DesktopIndex()
        self.monitors: list[MonitorInfo] = []
        self.bridge_ok = False
        self.bridge_msg = ""
        self.layouts: dict[str, dict[str, Any]] = {}
        self.layout_names: list[str] = []
        self.selected = 0
        self.status_msg = "Pronto. Use as setas e os atalhos abaixo."
        self.status_kind = "info"  # info | ok | warn | err
        self._init_colors()
        self.refresh_all()

    def _monitor_pair(self, connector: str, label: str = "") -> int:
        """Cor estável por monitor: posição na lista atual ou hash do nome."""
        conns = [m.connector for m in self.monitors]
        idx = conns.index(connector) if connector in conns else -1
        if idx < 0:
            for i, m in enumerate(self.monitors):
                if m.name and m.name in label:
                    idx = i
                    break
        if idx >= 0:
            return self._MONITOR_PALETTE[idx % len(self._MONITOR_PALETTE)]
        seed = connector or label or "?"
        return self._MONITOR_PALETTE[sum(ord(c) for c in seed) % len(self._MONITOR_PALETTE)]

    def _badge_tokens(self, w: dict[str, Any]) -> list[tuple[str, int]]:
        """Badges de estado com cor própria: FULL verde, MAX amarelo, MIN vermelho, WS cyan."""
        tokens: list[tuple[str, int]] = []
        if w.get("fullscreen"):
            tokens.append(("[FULL]", self._c(2)))
        elif w.get("maximized"):
            tokens.append(("[MAX]", self._c(4)))
        if w.get("minimized"):
            tokens.append(("[MIN]", self._c(3)))
        ws = int(w.get("workspace", 0))
        if ws > 0:
            tokens.append((f"[WS{ws + 1}]", self._c(1)))
        return tokens

    def _draw_right_tokens(self, y: int, right_edge: int, tokens: list[tuple[str, int]]) -> None:
        """Desenha tokens de texto alinhados à direita, cada um com seu atributo."""
        if not tokens:
            return
        total = sum(len(t) for t, _ in tokens) + 2 * (len(tokens) - 1)
        x = right_edge - total
        for text, attr in tokens:
            _safe_addstr(self.stdscr, y, x, text, len(text), attr)
            x += len(text) + 2

    def _init_colors(self) -> None:
        curses.curs_set(0)
        curses.use_default_colors()
        if curses.has_colors():
            curses.start_color()
            curses.init_pair(1, curses.COLOR_CYAN, -1)     # título / destaque
            curses.init_pair(2, curses.COLOR_GREEN, -1)    # ativo / ok
            curses.init_pair(3, curses.COLOR_RED, -1)      # erro / inativo
            curses.init_pair(4, curses.COLOR_YELLOW, -1)   # aviso / badges
            curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_CYAN)  # seleção
            curses.init_pair(6, curses.COLOR_MAGENTA, -1)  # monitor header
            curses.init_pair(7, curses.COLOR_BLUE, -1)     # monitor extra
            curses.init_pair(8, curses.COLOR_WHITE, -1)    # monitor extra

    def _c(self, pair: int, extra: int = 0) -> int:
        if curses.has_colors():
            return curses.color_pair(pair) | extra
        return extra

    def set_status(self, msg: str, kind: str = "info") -> None:
        self.status_msg = msg
        self.status_kind = kind

    def refresh_all(self) -> None:
        self.layouts = store.list_layouts()
        self.layout_names = list(self.layouts.keys())
        if self.selected >= len(self.layout_names):
            self.selected = max(0, len(self.layout_names) - 1)
        try:
            info = bridge.ping()
            self.bridge_ok = bool(info.get("ok"))
            self.bridge_msg = f"v{info.get('version', '?')}"
        except BridgeError as exc:
            self.bridge_ok = False
            self.bridge_msg = str(exc)
        try:
            self.monitors = bridge.list_monitors()
        except BridgeError:
            self.monitors = []

    def _draw_chrome(self) -> tuple[int, int, int, int]:
        self.stdscr.erase()
        h, w = self.stdscr.getmaxyx()

        # Cabeçalho
        _safe_addstr(self.stdscr, 0, 1, "LAYOUT SAVER", w - 2, self._c(1, curses.A_BOLD))
        dot = "● Extensão Ativa" if self.bridge_ok else "● Extensão Inativa"
        dot_color = self._c(2, curses.A_BOLD) if self.bridge_ok else self._c(3, curses.A_BOLD)
        if w > 35:
            _safe_addstr(self.stdscr, 0, max(16, w - len(dot) - 2), dot, len(dot), dot_color)

        if self.monitors:
            mon_summary = "  |  ".join(
                f"{m.connector}: {m.name} ({m.width}x{m.height})" + (" *" if m.primary else "")
                for m in self.monitors
            )
        else:
            mon_summary = "Nenhum monitor detectado via Mutter"
        _safe_addstr(self.stdscr, 1, 1, _trunc(mon_summary, w - 2), w - 2, curses.A_DIM)
        _safe_addstr(self.stdscr, 2, 0, "─" * w, w, curses.A_DIM)

        # Rodapé
        footer_y = h - 2
        _safe_addstr(self.stdscr, footer_y - 1, 0, "─" * w, w, curses.A_DIM)
        status_attr = {
            "ok": self._c(2),
            "warn": self._c(4),
            "err": self._c(3),
        }.get(self.status_kind, 0)
        _safe_addstr(self.stdscr, footer_y, 1, _trunc(self.status_msg, w - 2), w - 2, status_attr)
        keys = "[↑↓] Nav  [Enter/r] Restaurar  [R] +Novas  [X] +Fechar  [c] Novo  [s] Salvar  [a] Add  [v] Abertas  [m] Mapa  [e] Editar  [n] Renom.  [d] Excl.  [q] Sair"
        _safe_addstr(self.stdscr, h - 1, 1, _trunc(keys, w - 2), w - 2, self._c(1))

        body_top = 3
        body_bottom = footer_y - 2
        return body_top, body_bottom, h, w

    def _draw_main(self) -> None:
        body_top, body_bottom, _h, w = self._draw_chrome()
        body_h = max(1, body_bottom - body_top + 1)

        if w < 52 or body_h < 5:
            _safe_addstr(
                self.stdscr,
                body_top,
                1,
                "Terminal muito pequeno. Aumente a janela para visualizar os layouts.",
                w - 2,
                self._c(4),
            )
            self.stdscr.refresh()
            return

        left_w = max(24, min(36, w // 3))
        sep_x = left_w
        right_x = sep_x + 2
        right_w = max(10, w - right_x - 1)

        # Separador vertical
        for y in range(body_top, body_bottom + 1):
            _safe_addstr(self.stdscr, y, sep_x, "│", 1, curses.A_DIM)

        # Painel esquerdo: lista de layouts
        _safe_addstr(self.stdscr, body_top, 1, f"LAYOUTS SALVOS ({len(self.layout_names)})", left_w - 2, curses.A_BOLD)
        if not self.layout_names:
            _safe_addstr(self.stdscr, body_top + 2, 1, "Nenhum layout salvo.", left_w - 2, curses.A_DIM)
            _safe_addstr(self.stdscr, body_top + 3, 1, "Pressione [s] para gravar", left_w - 2, self._c(4))
            _safe_addstr(self.stdscr, body_top + 4, 1, "as telas atuais.", left_w - 2, self._c(4))
        else:
            list_h = max(1, body_h - 2)
            scroll = 0
            if self.selected >= list_h:
                scroll = self.selected - list_h + 1
            for row in range(list_h):
                idx = scroll + row
                if idx >= len(self.layout_names):
                    break
                name = self.layout_names[idx]
                count = len(self.layouts[name].get("windows", []))
                suffix = f" ({count})"
                label = _trunc(name, left_w - 3 - len(suffix)) + suffix
                line = f" {label}".ljust(left_w - 1)
                attr = self._c(5, curses.A_BOLD) if idx == self.selected else 0
                _safe_addstr(self.stdscr, body_top + 2 + row, 0, line, left_w, attr)

        # Painel direito: preview dos apps agrupados por monitor
        if not self.layout_names:
            _safe_addstr(self.stdscr, body_top, right_x, "DETALHES", right_w, curses.A_BOLD)
            if not self.bridge_ok:
                _safe_addstr(self.stdscr, body_top + 2, right_x, "Extensão GNOME não está ativa ainda:", right_w, self._c(3, curses.A_BOLD))
                _safe_addstr(self.stdscr, body_top + 3, right_x, "1. Rode ./install.sh (se ainda não rodou)", right_w, 0)
                _safe_addstr(self.stdscr, body_top + 4, right_x, "2. No Wayland, faça logout/login uma vez", right_w, 0)
                _safe_addstr(self.stdscr, body_top + 5, right_x, "3. gnome-extensions enable layout-bridge@local", right_w, 0)
            else:
                _safe_addstr(self.stdscr, body_top + 2, right_x, "Dica: pressione [v] para inspecionar os", right_w, curses.A_DIM)
                _safe_addstr(self.stdscr, body_top + 3, right_x, "aplicativos abertos nos dois monitores.", right_w, curses.A_DIM)
        else:
            sel_name = self.layout_names[self.selected]
            layout = self.layouts[sel_name]
            updated = layout.get("updated_at", "").replace("T", " ")
            header = f"{sel_name}  •  atualizado em {updated}" if updated else sel_name
            _safe_addstr(self.stdscr, body_top, right_x, _trunc(header, right_w), right_w, self._c(1, curses.A_BOLD))

            windows = layout.get("windows", [])
            y = body_top + 2
            if not windows:
                _safe_addstr(self.stdscr, y, right_x, "(layout sem janelas)", right_w, curses.A_DIM)
            else:
                for mon_label, items, conn in _group_by_monitor(windows):
                    if y > body_bottom:
                        break
                    _safe_addstr(
                        self.stdscr,
                        y,
                        right_x,
                        _trunc(f"▸ {mon_label}  ({len(items)} app{'s' if len(items) != 1 else ''})", right_w),
                        right_w,
                        self._c(self._monitor_pair(conn, mon_label), curses.A_BOLD),
                    )
                    y += 1
                    for item in items:
                        if y > body_bottom:
                            break
                        app_name = item.get("app_name") or item.get("wm_class") or "App"
                        title = (item.get("title") or "").strip()
                        geom = f"{item.get('width', 0)}x{item.get('height', 0)} +{item.get('rel_x', item.get('x', 0))},+{item.get('rel_y', item.get('y', 0))}"
                        cmd_miss = " [sem cmd]" if not item.get("command") else ""

                        name_part = f"  • {app_name}"
                        if title and title.lower() != app_name.lower() and right_w > 50:
                            avail_title = max(0, right_w - len(name_part) - 24)
                            if avail_title > 8:
                                name_part += f" — {_trunc(title, avail_title)}"
                        _safe_addstr(self.stdscr, y, right_x, _trunc(name_part, right_w), right_w, curses.A_BOLD)

                        tokens: list[tuple[str, int]] = [(geom, self._c(4))]
                        tokens += self._badge_tokens(item)
                        if cmd_miss:
                            tokens.append(("[sem cmd]", self._c(3)))
                        meta_w = sum(len(t) for t, _ in tokens) + 2 * (len(tokens) - 1)
                        meta_x = right_x + right_w - meta_w
                        if meta_w <= right_w and meta_x > right_x + len(name_part) + 1:
                            self._draw_right_tokens(y, right_x + right_w, tokens)
                        y += 1
                    y += 1

        self.stdscr.refresh()

    def _prompt_text(self, prompt: str, initial: str = "") -> str | None:
        h, w = self.stdscr.getmaxyx()
        y = h - 2
        buf = list(initial)
        curses.curs_set(1)
        try:
            while True:
                _safe_addstr(self.stdscr, y, 0, " " * w, w, 0)
                prefix = f" {prompt}: "
                _safe_addstr(self.stdscr, y, 0, prefix, w, self._c(1, curses.A_BOLD))
                text = "".join(buf)
                max_in = max(1, w - len(prefix) - 2)
                visible = text[-max_in:]
                _safe_addstr(self.stdscr, y, len(prefix), visible, max_in, curses.A_BOLD)
                self.stdscr.refresh()
                ch = self.stdscr.get_wch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    return "".join(buf).strip()
                if ch == "\x1b":  # Esc
                    return None
                if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    if buf:
                        buf.pop()
                elif isinstance(ch, str) and ch.isprintable():
                    buf.append(ch)
        finally:
            curses.curs_set(0)

    def _prompt_yes_no(self, prompt: str, default: bool = False) -> bool:
        h, w = self.stdscr.getmaxyx()
        y = h - 2
        hint = "[S/n]" if default else "[s/N]"
        _safe_addstr(self.stdscr, y, 0, " " * w, w, 0)
        _safe_addstr(self.stdscr, y, 1, f"{prompt} {hint}: ", w - 2, self._c(4, curses.A_BOLD))
        self.stdscr.refresh()
        ch = self.stdscr.get_wch()
        if isinstance(ch, str):
            low = ch.lower()
            if low == "s" or low == "y":
                return True
            if low == "n":
                return False
            if low in ("\n", "\r"):
                return default
        return False

    def _capture_current(self, include_self: bool) -> list[dict[str, Any]]:
        raw_windows = bridge.list_windows()
        monitors = bridge.list_monitors()
        self.monitors = monitors
        ancestors = get_ancestor_pids() if not include_self else set()
        records: list[dict[str, Any]] = []
        for raw in raw_windows:
            if not include_self and is_self_terminal_window(raw, ancestors):
                continue
            records.append(store.build_window_record(raw, monitors, self.desktop_index))
        return records

    def _action_create_group(self) -> None:
        name = self._prompt_text("Nome do novo grupo (Esc cancela)")
        if not name:
            self.set_status("Criação de grupo cancelada.", "info")
            return
        if name in self.layouts:
            self.selected = self.layout_names.index(name)
            self.set_status(f"O grupo '{name}' já existe (selecionado).", "warn")
            return
        try:
            store.save_layout(name, [], self.monitors)
            self.refresh_all()
            if name in self.layout_names:
                self.selected = self.layout_names.index(name)
            self.set_status(f"Grupo '{name}' criado.", "ok")
        except Exception as exc:
            self.set_status(f"Erro ao criar grupo: {exc}", "err")
            return
        if self.bridge_ok and self._prompt_yes_no(
            f"Adicionar apps abertos ao grupo '{name}' agora?",
            default=True,
        ):
            self._action_pick_and_add_open(target_layout=name)

    def _action_save(self) -> None:
        if not self.bridge_ok:
            self.set_status("Extensão GNOME inativa. Rode ./install.sh e reinicie a sessão.", "err")
            return
        name = self._prompt_text("Nome do layout (Esc cancela)")
        if not name:
            self.set_status("Salvamento cancelado.", "info")
            return
        if name in self.layouts:
            if not self._prompt_yes_no(f"Sobrescrever '{name}'?", default=False):
                self.set_status("Salvamento cancelado.", "info")
                return
        include_self = self._prompt_yes_no("Incluir a janela deste terminal?", default=False)
        try:
            records = self._capture_current(include_self=include_self)
            if not records:
                self.set_status("Nenhuma janela encontrada para salvar.", "warn")
                return
            store.save_layout(name, records, self.monitors)
            self.refresh_all()
            if name in self.layout_names:
                self.selected = self.layout_names.index(name)
            self.set_status(f"Layout '{name}' salvo com {len(records)} janela(s).", "ok")
        except Exception as exc:
            self.set_status(f"Erro ao salvar: {exc}", "err")

    def _action_restore(self, always_launch: bool = False, close_others: bool = False) -> None:
        if not self.layout_names:
            self.set_status("Nenhum layout salvo para restaurar.", "warn")
            return
        if not self.bridge_ok:
            self.set_status("Extensão GNOME inativa. Não é possível restaurar.", "err")
            return
        name = self.layout_names[self.selected]
        layout = self.layouts[name]

        # Restauração em thread: a UI continua animando (spinner + etapa atual).
        q: queue.Queue[tuple[str, Any]] = queue.Queue()
        box: dict[str, Any] = {}

        def worker() -> None:
            try:
                box["report"] = restore.restore_layout(
                    layout,
                    always_launch=always_launch,
                    close_others=close_others,
                    on_progress=lambda msg: q.put(("msg", msg)),
                )
            except Exception as exc:
                box["exc"] = exc
            finally:
                q.put(("done", None))

        threading.Thread(target=worker, daemon=True).start()

        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        fi = 0
        current = "iniciando..."
        started = time.monotonic()
        done = False
        self.stdscr.timeout(90)
        try:
            while not done:
                while True:
                    try:
                        kind, payload = q.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "msg":
                        current = str(payload)
                    elif kind == "done":
                        done = True
                if done:
                    break
                elapsed = int(time.monotonic() - started)
                self.set_status(f"[{frames[fi % len(frames)]}] {name}: {current} ({elapsed}s)", "info")
                fi += 1
                self._draw_main()
                try:
                    self.stdscr.get_wch()  # input descartado durante o restore
                except curses.error:
                    pass  # timeout do curses → próximo frame
        finally:
            self.stdscr.timeout(-1)

        if "exc" in box:
            self.set_status(f"Erro ao restaurar '{name}': {box['exc']}", "err")
            return
        report = box["report"]
        parts = []
        if report.repositioned:
            parts.append(f"{len(report.repositioned)} reposicionada(s)")
        if report.launched:
            parts.append(f"{len(report.launched)} aberta(s)")
        if report.failed:
            parts.append(f"{len(report.failed)} falha(s): {report.failed[0]}")
        summary = ", ".join(parts) if parts else "nenhuma janela processada"
        kind = "warn" if report.failed else "ok"
        self.set_status(f"'{name}': {summary}.", kind)
        notify.send_notification(
            f"Layout '{name}'",
            summary,
            urgency="critical" if report.failed else "normal",
        )

    def _action_rename(self) -> None:
        if not self.layout_names:
            return
        old = self.layout_names[self.selected]
        new = self._prompt_text(f"Novo nome para '{old}'", initial=old)
        if not new or new == old:
            self.set_status("Renomeação cancelada.", "info")
            return
        try:
            store.rename_layout(old, new)
            self.refresh_all()
            if new in self.layout_names:
                self.selected = self.layout_names.index(new)
            self.set_status(f"Layout renomeado para '{new}'.", "ok")
        except Exception as exc:
            self.set_status(f"Erro ao renomear: {exc}", "err")

    def _action_delete(self) -> None:
        if not self.layout_names:
            return
        name = self.layout_names[self.selected]
        if not self._prompt_yes_no(f"Excluir layout '{name}'?", default=False):
            self.set_status("Exclusão cancelada.", "info")
            return
        store.delete_layout(name)
        self.refresh_all()
        self.set_status(f"Layout '{name}' excluído.", "ok")

    def _action_view_current(self) -> None:
        if not self.bridge_ok:
            self.set_status("Extensão GNOME inativa. Rode ./install.sh e reinicie a sessão.", "err")
            return
        try:
            records = self._capture_current(include_self=True)
        except BridgeError as exc:
            self.set_status(str(exc), "err")
            return

        scroll = 0
        while True:
            body_top, body_bottom, h, w = self._draw_chrome()
            _safe_addstr(
                self.stdscr,
                body_top,
                1,
                f"JANELAS ABERTAS AGORA ({len(records)})  •  [↑↓] Rolar  [s] Salvar  [Esc/q] Voltar",
                w - 2,
                self._c(1, curses.A_BOLD),
            )
            lines: list[tuple[str, int]] = []
            for mon_label, items, conn in _group_by_monitor(records):
                lines.append((f"▸ {mon_label} ({len(items)})", self._c(self._monitor_pair(conn, mon_label), curses.A_BOLD)))
                for item in items:
                    app_name = item.get("app_name") or item.get("wm_class") or "App"
                    geom = f"{item.get('width', 0)}x{item.get('height', 0)} +{item.get('rel_x', 0)},+{item.get('rel_y', 0)}"
                    badges = _state_badges(item)
                    header = f"  • {app_name}   {geom} {badges}".rstrip()
                    lines.append((header, curses.A_BOLD))
                    cmd_str = format_command(item.get("command") or [])
                    title = (item.get("title") or "").strip()
                    if title:
                        lines.append((f"      Título : {title}", curses.A_DIM))
                    lines.append((f"      Comando: {cmd_str}", self._c(2) if item.get("command") else self._c(3)))
                lines.append(("", 0))

            view_h = max(1, body_bottom - (body_top + 2) + 1)
            max_scroll = max(0, len(lines) - view_h)
            scroll = max(0, min(scroll, max_scroll))
            for i in range(view_h):
                idx = scroll + i
                if idx >= len(lines):
                    break
                text, attr = lines[idx]
                _safe_addstr(self.stdscr, body_top + 2 + i, 1, _trunc(text, w - 2), w - 2, attr)
            _safe_addstr(self.stdscr, h - 1, 1, _trunc("[↑↓] Rolar  [s] Salvar layout atual  [Esc/q] Voltar", w - 2), w - 2, self._c(1))
            self.stdscr.refresh()

            ch = self.stdscr.get_wch()
            if ch in (curses.KEY_UP, "k"):
                scroll -= 1
            elif ch in (curses.KEY_DOWN, "j"):
                scroll += 1
            elif ch == "s":
                self._action_save()
                return
            elif ch in ("\x1b", "q", "v", "\n", "\r"):
                return

    def _action_view_map(self) -> None:
        if not self.layout_names:
            return
        name = self.layout_names[self.selected]
        layout = self.layouts.get(name) or store.list_layouts().get(name) or {}
        monitors = mapview.monitors_from_layout(layout) or self.monitors
        windows = layout.get("windows", [])

        while True:
            body_top, body_bottom, h, w = self._draw_chrome()
            cols = w - 2
            rows = max(4, body_bottom - body_top)
            lines = mapview.render_map(monitors, windows, cols, rows)
            _safe_addstr(
                self.stdscr,
                body_top,
                1,
                f"MAPA DO LAYOUT — {name}  ({len(windows)} janela(s))  [Esc/q/Enter] Voltar",
                w - 2,
                self._c(1, curses.A_BOLD),
            )
            for i, line in enumerate(lines):
                y = body_top + 2 + i
                if y > body_bottom:
                    break
                _safe_addstr(self.stdscr, y, 1, line, cols, 0)
            _safe_addstr(self.stdscr, h - 1, 1, _trunc("[Esc/q/Enter] Voltar", w - 2), w - 2, self._c(1))
            self.stdscr.refresh()
            ch = self.stdscr.get_wch()
            if ch in ("\x1b", "q", "\n", "\r", curses.KEY_ENTER):
                return

    def _action_edit_apps(self) -> None:
        if not self.layout_names:
            return
        name = self.layout_names[self.selected]
        idx = 0
        while True:
            layout = store.list_layouts().get(name)
            if not layout:
                self.refresh_all()
                return
            windows = list(layout.get("windows", []))
            if windows:
                idx = max(0, min(idx, len(windows) - 1))
            else:
                idx = 0

            body_top, body_bottom, h, w = self._draw_chrome()
            _safe_addstr(
                self.stdscr,
                body_top,
                1,
                f"EDITAR APPS — {name}",
                w - 2,
                self._c(1, curses.A_BOLD),
            )
            if not windows:
                _safe_addstr(
                    self.stdscr,
                    body_top + 2,
                    1,
                    "Grupo vazio. Pressione [a] para adicionar apps abertos ou [n] para manual.",
                    w - 2,
                    self._c(4),
                )
            else:
                view_h = max(1, body_bottom - (body_top + 2) + 1)
                scroll = 0
                if idx >= view_h // 2:
                    scroll = max(0, idx - view_h // 2 + 1)
                y = body_top + 2
                for wi in range(scroll, len(windows)):
                    if y + 1 > body_bottom:
                        break
                    item = windows[wi]
                    app_name = item.get("app_name") or item.get("wm_class") or "App"
                    mon = item.get("monitor_connector") or item.get("monitor_name") or "?"
                    badges = _state_badges(item)
                    top_line = f" {app_name}  [{mon}]  {item.get('width', 0)}x{item.get('height', 0)} {badges}".rstrip()
                    cmd_line = f"   cmd: {format_command(item.get('command') or [])}"
                    attr = self._c(5, curses.A_BOLD) if wi == idx else curses.A_BOLD
                    _safe_addstr(self.stdscr, y, 1, _trunc(top_line, w - 2).ljust(max(0, w - 2)), w - 2, attr)
                    _safe_addstr(self.stdscr, y + 1, 1, _trunc(cmd_line, w - 2), w - 2, self._c(2) if item.get("command") else self._c(3))
                    y += 2

            _safe_addstr(
                self.stdscr,
                h - 1,
                1,
                _trunc("[↑↓] Selecionar  [Enter] Editar cmd  [a] Add abertos  [n] Novo manual  [m] Monitor  [x] Remover  [Esc/q] Voltar", w - 2),
                w - 2,
                self._c(1),
            )
            self.stdscr.refresh()
            ch = self.stdscr.get_wch()
            if ch in (curses.KEY_UP, "k") and windows:
                idx -= 1
            elif ch in (curses.KEY_DOWN, "j") and windows:
                idx += 1
            elif ch == "a":
                self._action_pick_and_add_open(target_layout=name)
            elif ch == "n":
                self._action_add_manual(target_layout=name)
            elif ch in ("\n", "\r", curses.KEY_ENTER) and windows:
                cur_cmd = format_command(windows[idx].get("command") or [])
                if cur_cmd == "(sem comando)":
                    cur_cmd = ""
                new_cmd = self._prompt_text("Comando para abrir", initial=cur_cmd)
                if new_cmd is not None:
                    try:
                        argv = shlex.split(new_cmd) if new_cmd.strip() else []
                        store.update_window_field(name, idx, {"command": argv, "command_source": "manual"})
                        self.set_status("Comando atualizado.", "ok")
                    except ValueError as exc:
                        self.set_status(f"Comando inválido: {exc}", "err")
            elif ch == "m" and self.monitors and windows:
                cur_conn = windows[idx].get("monitor_connector") or ""
                conns = [m.connector for m in self.monitors]
                try:
                    next_pos = (conns.index(cur_conn) + 1) % len(self.monitors)
                except ValueError:
                    next_pos = 0
                target_mon = self.monitors[next_pos]
                store.update_window_field(
                    name,
                    idx,
                    {
                        "monitor_connector": target_mon.connector,
                        "monitor_name": target_mon.name,
                        "monitor_index": target_mon.index,
                    },
                )
                self.set_status(f"Monitor alterado para {target_mon.connector}.", "ok")
            elif ch == "x" and windows:
                app_label = windows[idx].get("app_name") or "App"
                if self._prompt_yes_no(f"Remover '{app_label}' deste layout?", default=False):
                    windows.pop(idx)
                    store.save_layout(name, windows, self.monitors)
                    self.set_status(f"'{app_label}' removido.", "ok")
            elif ch in ("\x1b", "q"):
                self.refresh_all()
                return

    def _choose_target_layout(self) -> str | None:
        """Permite escolher um grupo salvo existente ou criar um novo."""
        if not self.layout_names:
            return self._prompt_text("Nome do novo grupo (Esc cancela)")

        idx = self.selected
        options = list(self.layout_names) + ["+ Criar novo grupo..."]
        while True:
            body_top, body_bottom, h, w = self._draw_chrome()
            _safe_addstr(
                self.stdscr,
                body_top,
                1,
                "ESCOLHA O GRUPO DE DESTINO",
                w - 2,
                self._c(1, curses.A_BOLD),
            )
            view_h = max(1, body_bottom - (body_top + 2) + 1)
            scroll = max(0, idx - view_h + 1) if idx >= view_h else 0
            for row in range(view_h):
                oi = scroll + row
                if oi >= len(options):
                    break
                label = options[oi]
                if oi < len(self.layout_names):
                    cnt = len(self.layouts[label].get("windows", []))
                    line = f"  {label} ({cnt} app{'s' if cnt != 1 else ''})"
                else:
                    line = f"  {label}"
                attr = self._c(5, curses.A_BOLD) if oi == idx else (self._c(2, curses.A_BOLD) if oi == len(self.layout_names) else 0)
                _safe_addstr(self.stdscr, body_top + 2 + row, 1, _trunc(line, w - 2).ljust(max(0, w - 2)), w - 2, attr)

            _safe_addstr(
                self.stdscr,
                h - 1,
                1,
                _trunc("[↑↓] Escolher  [Enter] Confirmar  [Esc/q] Cancelar", w - 2),
                w - 2,
                self._c(1),
            )
            self.stdscr.refresh()
            ch = self.stdscr.get_wch()
            if ch in (curses.KEY_UP, "k"):
                idx = (idx - 1) % len(options)
            elif ch in (curses.KEY_DOWN, "j"):
                idx = (idx + 1) % len(options)
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                if idx == len(self.layout_names):
                    return self._prompt_text("Nome do novo grupo (Esc cancela)")
                return options[idx]
            elif ch in ("\x1b", "q"):
                return None

    def _choose_monitor(self) -> MonitorInfo | None:
        if not self.monitors:
            return None
        if len(self.monitors) == 1:
            return self.monitors[0]
        idx = 0
        while True:
            body_top, _body_bottom, h, w = self._draw_chrome()
            _safe_addstr(self.stdscr, body_top, 1, "ESCOLHA A TELA (MONITOR)", w - 2, self._c(1, curses.A_BOLD))
            for mi, mon in enumerate(self.monitors):
                prim = " [primário]" if mon.primary else ""
                line = f"  {mon.connector} — {mon.name} ({mon.width}x{mon.height}){prim}"
                attr = self._c(5, curses.A_BOLD) if mi == idx else 0
                _safe_addstr(self.stdscr, body_top + 2 + mi, 1, _trunc(line, w - 2).ljust(max(0, w - 2)), w - 2, attr)
            _safe_addstr(self.stdscr, h - 1, 1, _trunc("[↑↓] Escolher  [Enter] Confirmar  [Esc/q] Cancelar", w - 2), w - 2, self._c(1))
            self.stdscr.refresh()
            ch = self.stdscr.get_wch()
            if ch in (curses.KEY_UP, "k"):
                idx = (idx - 1) % len(self.monitors)
            elif ch in (curses.KEY_DOWN, "j"):
                idx = (idx + 1) % len(self.monitors)
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                return self.monitors[idx]
            elif ch in ("\x1b", "q"):
                return None

    def _action_add_manual(self, target_layout: str | None = None) -> None:
        dest = target_layout or self._choose_target_layout()
        if not dest:
            self.set_status("Adição cancelada.", "info")
            return
        app_name = self._prompt_text("Nome do aplicativo (ex: VS Code)")
        if not app_name:
            self.set_status("Adição cancelada.", "info")
            return
        cmd_raw = self._prompt_text("Comando para abrir (ex: code ~/projetos)")
        if not cmd_raw:
            self.set_status("Adição cancelada.", "info")
            return
        try:
            argv = shlex.split(cmd_raw)
        except ValueError as exc:
            self.set_status(f"Comando inválido: {exc}", "err")
            return
        if not argv:
            self.set_status("Comando vazio.", "warn")
            return

        mon = self._choose_monitor()
        maximized = self._prompt_yes_no("Abrir maximizado?", default=True)
        mon_w = mon.width if mon and mon.width > 0 else 1280
        mon_h = mon.height if mon and mon.height > 0 else 720
        mon_x = mon.x if mon else 0
        mon_y = mon.y if mon else 0
        rec = {
            "app_name": app_name,
            "app_id": "",
            "gtk_app_id": "",
            "wm_class": argv[0].split("/")[-1],
            "title": app_name,
            "command": argv,
            "command_source": "manual",
            "monitor_connector": mon.connector if mon else "",
            "monitor_name": mon.name if mon else "Monitor 0",
            "monitor_index": mon.index if mon else 0,
            "workspace": 0,
            "x": mon_x,
            "y": mon_y,
            "width": mon_w if maximized else min(1000, mon_w),
            "height": mon_h if maximized else min(700, mon_h),
            "rel_x": 0,
            "rel_y": 0,
            "maximized": maximized,
            "minimized": False,
            "fullscreen": False,
        }
        try:
            store.add_windows_to_layout(dest, [rec], self.monitors)
            self.refresh_all()
            if dest in self.layout_names:
                self.selected = self.layout_names.index(dest)
            self.set_status(f"'{app_name}' adicionado ao grupo '{dest}'.", "ok")
        except Exception as exc:
            self.set_status(f"Erro ao adicionar: {exc}", "err")

    def _action_pick_and_add_open(self, target_layout: str | None = None) -> None:
        if not self.bridge_ok:
            self.set_status("Extensão GNOME inativa. Rode ./install.sh e reinicie a sessão.", "err")
            return

        include_self = False
        selected_indices: set[int] = set()
        cursor = 0

        def _load_open() -> list[dict[str, Any]]:
            return self._capture_current(include_self=include_self)

        try:
            records = _load_open()
        except BridgeError as exc:
            self.set_status(str(exc), "err")
            return

        while True:
            if records:
                cursor = max(0, min(cursor, len(records) - 1))
            else:
                cursor = 0

            body_top, body_bottom, h, w = self._draw_chrome()
            target_desc = f" → grupo '{target_layout}'" if target_layout else ""
            header = f"SELECIONAR APPS ABERTOS PARA ADICIONAR{target_desc}  ({len(selected_indices)} marcado(s))"
            _safe_addstr(self.stdscr, body_top, 1, _trunc(header, w - 2), w - 2, self._c(1, curses.A_BOLD))

            if not records:
                _safe_addstr(self.stdscr, body_top + 2, 1, "Nenhuma janela aberta encontrada.", w - 2, self._c(4))
            else:
                view_h = max(1, (body_bottom - (body_top + 2) + 1) // 2)
                scroll = max(0, cursor - view_h + 1) if cursor >= view_h else 0
                y = body_top + 2
                for ri in range(scroll, len(records)):
                    if y + 1 > body_bottom:
                        break
                    item = records[ri]
                    mark = "[x]" if ri in selected_indices else "[ ]"
                    app_name = item.get("app_name") or item.get("wm_class") or "App"
                    mon = item.get("monitor_connector") or item.get("monitor_name") or "?"
                    geom = f"{item.get('width', 0)}x{item.get('height', 0)} +{item.get('rel_x', 0)},+{item.get('rel_y', 0)}"
                    badges = _state_badges(item)
                    title = (item.get("title") or "").strip()
                    top_line = f" {mark} {app_name}  [{mon}]  {geom} {badges}".rstrip()
                    sub_line = f"       {title}" if title else f"       cmd: {format_command(item.get('command') or [])}"

                    attr = self._c(5, curses.A_BOLD) if ri == cursor else (self._c(2, curses.A_BOLD) if ri in selected_indices else curses.A_BOLD)
                    _safe_addstr(self.stdscr, y, 1, _trunc(top_line, w - 2).ljust(max(0, w - 2)), w - 2, attr)
                    _safe_addstr(self.stdscr, y + 1, 1, _trunc(sub_line, w - 2), w - 2, curses.A_DIM)
                    y += 2

            term_label = "Ocultar terminal" if include_self else "Incluir terminal"
            footer_keys = f"[↑↓] Mover  [Espaço] Marcar  [t] Todos  [g] Grupo  [c] Manual  [i] {term_label}  [Enter] Adicionar  [Esc/q] Voltar"
            _safe_addstr(self.stdscr, h - 1, 1, _trunc(footer_keys, w - 2), w - 2, self._c(1))
            self.stdscr.refresh()

            ch = self.stdscr.get_wch()
            if ch in (curses.KEY_UP, "k") and records:
                cursor = (cursor - 1) % len(records)
            elif ch in (curses.KEY_DOWN, "j") and records:
                cursor = (cursor + 1) % len(records)
            elif ch == " " and records:
                if cursor in selected_indices:
                    selected_indices.remove(cursor)
                else:
                    selected_indices.add(cursor)
            elif ch == "t" and records:
                if len(selected_indices) == len(records):
                    selected_indices.clear()
                else:
                    selected_indices = set(range(len(records)))
            elif ch == "g":
                picked = self._choose_target_layout()
                if picked:
                    target_layout = picked
            elif ch == "c":
                self._action_add_manual(target_layout=target_layout)
                return
            elif ch == "i":
                include_self = not include_self
                selected_indices.clear()
                records = _load_open()
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                if not records:
                    continue
                chosen_idxs = sorted(selected_indices) if selected_indices else [cursor]
                chosen_records = [records[i] for i in chosen_idxs]
                dest = target_layout or self._choose_target_layout()
                if not dest:
                    self.set_status("Adição cancelada.", "info")
                    return
                try:
                    store.add_windows_to_layout(dest, chosen_records, self.monitors)
                    self.refresh_all()
                    if dest in self.layout_names:
                        self.selected = self.layout_names.index(dest)
                    self.set_status(
                        f"{len(chosen_records)} app(s) adicionado(s) ao grupo '{dest}'.",
                        "ok",
                    )
                    return
                except Exception as exc:
                    self.set_status(f"Erro ao adicionar: {exc}", "err")
                    return
            elif ch in ("\x1b", "q"):
                self.set_status("Adição cancelada.", "info")
                return

    def run(self) -> None:
        while True:
            self._draw_main()
            try:
                ch = self.stdscr.get_wch()
            except KeyboardInterrupt:
                break
            if ch in (curses.KEY_UP, "k"):
                if self.layout_names:
                    self.selected = (self.selected - 1) % len(self.layout_names)
            elif ch in (curses.KEY_DOWN, "j"):
                if self.layout_names:
                    self.selected = (self.selected + 1) % len(self.layout_names)
            elif ch in ("\n", "\r", curses.KEY_ENTER, "r"):
                self._action_restore()
            elif ch == "R":
                self._action_restore(always_launch=True)
            elif ch == "X":
                self._action_restore(close_others=True)
            elif ch == "c":
                self._action_create_group()
            elif ch == "s":
                self._action_save()
            elif ch == "a":
                dest = self.layout_names[self.selected] if self.layout_names else None
                self._action_pick_and_add_open(target_layout=dest)
            elif ch == "v":
                self._action_view_current()
            elif ch == "m":
                self._action_view_map()
            elif ch == "e":
                self._action_edit_apps()
            elif ch == "n":
                self._action_rename()
            elif ch == "d":
                self._action_delete()
            elif ch == "p":
                self.refresh_all()
                self.set_status("Status e lista atualizados.", "ok")
            elif ch in ("q", "\x1b"):
                break


def run_tui() -> int:
    def _entry(stdscr: curses.window) -> None:
        LayoutTUI(stdscr).run()

    curses.wrapper(_entry)
    return 0
