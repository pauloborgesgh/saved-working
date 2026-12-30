"""Motor de restauração de layouts com posicionamento relativo e clamp por monitor."""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import bridge
from .apps import get_ancestor_pids, is_self_terminal_window
from .bridge import MonitorInfo


@dataclass
class RestoreReport:
    repositioned: list[str] = field(default_factory=list)
    launched: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def resolve_target_monitor(saved: dict[str, Any], monitors: list[MonitorInfo]) -> MonitorInfo | None:
    if not monitors:
        return None
    connector = (saved.get("monitor_connector") or "").strip()
    if connector:
        for mon in monitors:
            if mon.connector == connector:
                return mon
    saved_idx = saved.get("monitor_index")
    if isinstance(saved_idx, int):
        for mon in monitors:
            if mon.index == saved_idx:
                return mon
    for mon in monitors:
        if mon.primary:
            return mon
    return monitors[0]


def compute_target_rect(
    saved: dict[str, Any],
    monitor: MonitorInfo | None,
) -> tuple[int, int, int, int]:
    """Calcula (x, y, width, height) respeitando a tela de destino e evitando janelas fora."""
    width = max(160, int(saved.get("width", 800)))
    height = max(120, int(saved.get("height", 600)))
    if not monitor:
        return int(saved.get("x", 0)), int(saved.get("y", 0)), width, height

    rel_x = int(saved.get("rel_x", int(saved.get("x", monitor.x)) - monitor.x))
    rel_y = int(saved.get("rel_y", int(saved.get("y", monitor.y)) - monitor.y))

    if monitor.width > 0:
        width = min(width, monitor.width)
    if monitor.height > 0:
        height = min(height, monitor.height)

    target_x = monitor.x + rel_x
    target_y = monitor.y + rel_y

    if monitor.width > 0:
        min_x = monitor.x
        max_x = monitor.x + max(0, monitor.width - width)
        target_x = max(min_x, min(target_x, max_x))
    if monitor.height > 0:
        min_y = monitor.y
        max_y = monitor.y + max(0, monitor.height - height)
        target_y = max(min_y, min(target_y, max_y))

    return target_x, target_y, width, height


def _app_match_score(saved: dict[str, Any], live: dict[str, Any]) -> int:
    """Pontua quão bem uma janela aberta corresponde a uma janela salva (0 = sem match)."""
    s_app = (saved.get("app_id") or "").lower()
    l_app = (live.get("app_id") or "").lower()
    s_gtk = (saved.get("gtk_app_id") or "").lower()
    l_gtk = (live.get("gtk_app_id") or "").lower()
    s_cls = (saved.get("wm_class") or "").lower()
    l_cls = (live.get("wm_class") or "").lower()

    base = 0
    if s_app and l_app and s_app == l_app:
        base = 100
    elif s_gtk and l_gtk and s_gtk == l_gtk:
        base = 90
    elif s_cls and l_cls and s_cls == l_cls:
        base = 70
    else:
        return 0

    s_title = (saved.get("title") or "").strip().lower()
    l_title = (live.get("title") or "").strip().lower()
    if s_title and l_title:
        if s_title == l_title:
            base += 30
        elif s_title in l_title or l_title in s_title:
            base += 15
    return base


def match_existing_windows(
    saved_windows: list[dict[str, Any]],
    live_windows: list[dict[str, Any]],
) -> tuple[dict[int, dict[str, Any]], list[int]]:
    """Casa índices de saved_windows com janelas abertas; retorna (matches, missing_indices)."""
    candidates: list[tuple[int, int, int]] = []
    for s_idx, saved in enumerate(saved_windows):
        for l_idx, live in enumerate(live_windows):
            score = _app_match_score(saved, live)
            if score > 0:
                candidates.append((score, s_idx, l_idx))

    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    used_saved: set[int] = set()
    used_live: set[int] = set()
    matches: dict[int, dict[str, Any]] = {}

    for _score, s_idx, l_idx in candidates:
        if s_idx in used_saved or l_idx in used_live:
            continue
        used_saved.add(s_idx)
        used_live.add(l_idx)
        matches[s_idx] = live_windows[l_idx]

    missing = [i for i in range(len(saved_windows)) if i not in used_saved]
    return matches, missing


def _apply_placement(
    window_id: int,
    saved: dict[str, Any],
    monitors: list[MonitorInfo],
) -> bool:
    mon = resolve_target_monitor(saved, monitors)
    x, y, w, h = compute_target_rect(saved, mon)
    return bridge.place_window(
        window_id=window_id,
        x=x,
        y=y,
        width=w,
        height=h,
        maximized=bool(saved.get("maximized", False)),
        minimized=bool(saved.get("minimized", False)),
        fullscreen=bool(saved.get("fullscreen", False)),
        workspace=int(saved.get("workspace", 0)),
        monitor=-1,
    )


def report_summary(report: RestoreReport) -> str:
    """Resumo textual do resultado da restauração, ex.: '3 reposicionada(s), 2 aberta(s), 1 falha(s)'."""
    return (
        f"{len(report.repositioned)} reposicionada(s), "
        f"{len(report.launched)} aberta(s), "
        f"{len(report.closed)} fechada(s), "
        f"{len(report.failed)} falha(s)"
    )


def restore_layout(
    layout: dict[str, Any],
    always_launch: bool = False,
    wait_timeout: float = 20.0,
    close_others: bool = False,
    on_progress: Callable[[str], None] | None = None,
    on_step: Callable[[int, int], None] | None = None,
) -> RestoreReport:
    report = RestoreReport()
    notify = on_progress or (lambda _msg: None)

    saved_windows: list[dict[str, Any]] = list(layout.get("windows", []))
    if not saved_windows:
        return report

    monitors = bridge.list_monitors()
    live_windows = bridge.list_windows()

    if always_launch:
        matches: dict[int, dict[str, Any]] = {}
        missing_indices = list(range(len(saved_windows)))
    else:
        matches, missing_indices = match_existing_windows(saved_windows, live_windows)

    # Progresso: cada janela salva + cada fechamento extra conta como uma etapa.
    total_steps = len(saved_windows)
    if close_others:
        matched_live_ids = {int(w["id"]) for w in matches.values()}
        ancestors = get_ancestor_pids()
        total_steps += sum(
            1
            for live in live_windows
            if int(live["id"]) not in matched_live_ids
            and not is_self_terminal_window(live, ancestors)
        )
    done_steps = 0

    def step() -> None:
        nonlocal done_steps
        done_steps += 1
        if on_step is not None:
            on_step(done_steps, total_steps)

    # 0. Opcional: fecha janelas abertas que não fazem parte do layout
    #    (nunca fecha o terminal que está executando o comando).
    if close_others:
        matched_live_ids = {int(w["id"]) for w in matches.values()}
        ancestors = get_ancestor_pids()
        for live in live_windows:
            lid = int(live["id"])
            if lid in matched_live_ids or is_self_terminal_window(live, ancestors):
                continue
            label = live.get("app_name") or live.get("wm_class") or live.get("title") or f"Janela {lid}"
            notify(f"Fechando {label}...")
            if bridge.close_window(lid):
                report.closed.append(str(label))
            else:
                report.failed.append(f"{label} (erro ao fechar)")
            step()

    placed_ids: list[tuple[int, dict[str, Any]]] = []

    # 1. Reposiciona janelas já abertas
    for s_idx, live in matches.items():
        saved = saved_windows[s_idx]
        label = saved.get("app_name") or saved.get("wm_class") or "App"
        notify(f"Reposicionando {label}...")
        ok = _apply_placement(int(live["id"]), saved, monitors)
        if ok:
            report.repositioned.append(label)
            placed_ids.append((int(live["id"]), saved))
        else:
            report.failed.append(f"{label} (erro ao posicionar)")
        step()

    # 2. Abre janelas que ainda não estão abertas
    known_ids: set[int] = {int(w["id"]) for w in live_windows}
    pending: list[dict[str, Any]] = []
    for s_idx in missing_indices:
        saved = saved_windows[s_idx]
        label = saved.get("app_name") or saved.get("wm_class") or "App"
        cmd = saved.get("command") or []
        if not cmd:
            report.failed.append(f"{label} (sem comando para abrir)")
            step()
            continue
        notify(f"Abrindo {label}...")
        try:
            popen_kwargs: dict[str, Any] = {}
            if sys.platform != "win32":
                popen_kwargs["start_new_session"] = True
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **popen_kwargs,
            )
            pending.append(saved)
        except Exception as exc:
            report.failed.append(f"{label} ({exc})")
            step()

    # 3. Aguarda novas janelas surgirem e posiciona cada uma
    if pending:
        deadline = time.monotonic() + max(2.0, wait_timeout)
        remaining = list(pending)
        while remaining and time.monotonic() < deadline:
            time.sleep(0.4)
            current = bridge.list_windows()
            new_windows = [w for w in current if int(w["id"]) not in known_ids]
            if not new_windows:
                continue

            new_matches, _ = match_existing_windows(remaining, new_windows)
            if not new_matches:
                continue

            matched_indices = sorted(new_matches.keys(), reverse=True)
            for idx in matched_indices:
                saved = remaining.pop(idx)
                live = new_matches[idx]
                win_id = int(live["id"])
                known_ids.add(win_id)
                label = saved.get("app_name") or saved.get("wm_class") or "App"
                notify(f"Posicionando {label}...")
                if _apply_placement(win_id, saved, monitors):
                    report.launched.append(label)
                    placed_ids.append((win_id, saved))
                else:
                    report.failed.append(f"{label} (abriu, mas falhou ao posicionar)")
                step()

        for saved in remaining:
            label = saved.get("app_name") or saved.get("wm_class") or "App"
            report.failed.append(f"{label} (timeout aguardando janela)")
            step()

    # Garante que o total bata mesmo se alguma janela pendente não concluiu etapa.
    while done_steps < total_steps:
        step()

    # 4. Segunda passagem rápida para apps que ajustam geometria após o primeiro render (ex.: Electron)
    if placed_ids:
        notify("Ajustando posições finais...")
        time.sleep(0.8)
        for win_id, saved in placed_ids:
            try:
                _apply_placement(win_id, saved, monitors)
            except bridge.BridgeError:
                pass

    return report
