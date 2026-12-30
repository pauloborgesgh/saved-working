"""Ponto de entrada CLI e TUI do layout-saver."""

from __future__ import annotations

import argparse
import json
import shutil
import shlex
import sys
import time
from pathlib import Path

from . import autostart, bridge, doctor, mapview, notify, restore, store
from .apps import DesktopIndex, format_command, get_ancestor_pids, is_self_terminal_window
from .bridge import BridgeError


def _cmd_status(_args: argparse.Namespace) -> int:
    ok = True
    try:
        info = bridge.ping()
        print(f"Extensão GNOME ({bridge.EXTENSION_UUID}): ATIVA (v{info.get('version', '?')})")
    except BridgeError as exc:
        ok = False
        print(f"Extensão GNOME ({bridge.EXTENSION_UUID}): INATIVA")
        print(f"  → {exc}")

    try:
        monitors = bridge.list_monitors()
        print(f"Monitores detectados ({len(monitors)}):")
        for m in monitors:
            prim = " [primário]" if m.primary else ""
            print(f"  • {m.connector} ({m.name}): {m.width}x{m.height} em +{m.x},+{m.y} (escala {m.scale}){prim}")
    except BridgeError as exc:
        ok = False
        print(f"Monitores: erro — {exc}")

    layouts = store.list_layouts()
    print(f"Layouts salvos: {len(layouts)} ({store.DEFAULT_STORE_PATH})")
    return 0 if ok else 1


def _cmd_list(_args: argparse.Namespace) -> int:
    layouts = store.list_layouts()
    if not layouts:
        print("Nenhum layout salvo ainda. Use 'layouts' ou 'layouts save <nome>'.")
        return 0
    for name, data in layouts.items():
        windows = data.get("windows", [])
        print(f"• {name} ({len(windows)} janela(s))")
        for w in windows:
            mon = w.get("monitor_connector") or w.get("monitor_name") or "?"
            state = "MAX" if w.get("maximized") else ("FULL" if w.get("fullscreen") else ("MIN" if w.get("minimized") else "normal"))
            print(f"    - {w.get('app_name', '?')} [{mon}] {w.get('width', 0)}x{w.get('height', 0)} ({state})")
    return 0


def _cmd_current(args: argparse.Namespace) -> int:
    try:
        monitors = bridge.list_monitors()
        raw_windows = bridge.list_windows()
    except BridgeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    idx = DesktopIndex()
    ancestors = set() if args.include_self else get_ancestor_pids()
    shown = 0
    for raw in raw_windows:
        if not args.include_self and is_self_terminal_window(raw, ancestors):
            continue
        rec = store.build_window_record(raw, monitors, idx)
        shown += 1
        print(
            f"• {rec['app_name']} [{rec['monitor_connector']}] "
            f"{rec['width']}x{rec['height']} +{rec['rel_x']},+{rec['rel_y']} "
            f"WS{rec['workspace'] + 1} | cmd: {format_command(rec['command'])}"
        )
    if shown == 0:
        print("Nenhuma janela encontrada.")
    return 0


def _cmd_save(args: argparse.Namespace) -> int:
    try:
        monitors = bridge.list_monitors()
        raw_windows = bridge.list_windows()
    except BridgeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    idx = DesktopIndex()
    ancestors = set() if args.include_self else get_ancestor_pids()
    records = [
        store.build_window_record(raw, monitors, idx)
        for raw in raw_windows
        if args.include_self or not is_self_terminal_window(raw, ancestors)
    ]
    if not records:
        print("Nenhuma janela encontrada para salvar.", file=sys.stderr)
        return 1
    store.save_layout(args.name, records, monitors)
    print(f"Layout '{args.name}' salvo com {len(records)} janela(s).")
    return 0


def _cmd_add(args: argparse.Namespace) -> int:
    try:
        monitors = bridge.list_monitors()
        raw_windows = bridge.list_windows()
    except BridgeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    idx = DesktopIndex()
    ancestors = set() if args.include_self else get_ancestor_pids()
    records = [
        store.build_window_record(raw, monitors, idx)
        for raw in raw_windows
        if args.include_self or not is_self_terminal_window(raw, ancestors)
    ]
    if args.app:
        needle = args.app.lower()
        records = [
            r
            for r in records
            if needle in (r.get("app_name") or "").lower()
            or needle in (r.get("wm_class") or "").lower()
            or needle in (r.get("title") or "").lower()
        ]
    if not records:
        print("Nenhuma janela correspondente encontrada para adicionar.", file=sys.stderr)
        return 1
    store.add_windows_to_layout(args.name, records, monitors)
    print(f"{len(records)} janela(s) adicionada(s) ao grupo '{args.name}'.")
    return 0


def _cmd_add_cmd(args: argparse.Namespace) -> int:
    try:
        monitors = bridge.list_monitors()
    except BridgeError:
        monitors = []

    try:
        if sys.platform == "win32":
            argv = [p.strip('"') for p in shlex.split(args.cmd, posix=False)]
        else:
            argv = shlex.split(args.cmd)
    except ValueError as exc:
        print(f"Erro no comando: {exc}", file=sys.stderr)
        return 1
    if not argv:
        print("Comando vazio.", file=sys.stderr)
        return 1

    target_mon = None
    if monitors:
        if args.monitor:
            for m in monitors:
                if m.connector.lower() == args.monitor.lower():
                    target_mon = m
                    break
        if target_mon is None:
            target_mon = next((m for m in monitors if m.primary), monitors[0])

    mon_w = target_mon.width if target_mon and target_mon.width > 0 else 1280
    mon_h = target_mon.height if target_mon and target_mon.height > 0 else 720
    rec = {
        "app_name": args.app_name,
        "app_id": "",
        "gtk_app_id": "",
        "wm_class": argv[0].split("/")[-1],
        "title": args.app_name,
        "command": argv,
        "command_source": "manual",
        "monitor_connector": target_mon.connector if target_mon else (args.monitor or ""),
        "monitor_name": target_mon.name if target_mon else (args.monitor or "Monitor 0"),
        "monitor_index": target_mon.index if target_mon else 0,
        "workspace": 0,
        "x": target_mon.x if target_mon else 0,
        "y": target_mon.y if target_mon else 0,
        "width": mon_w if args.maximized else min(1000, mon_w),
        "height": mon_h if args.maximized else min(700, mon_h),
        "rel_x": 0,
        "rel_y": 0,
        "maximized": bool(args.maximized),
        "minimized": False,
        "fullscreen": False,
    }
    store.add_windows_to_layout(args.group, [rec], monitors)
    print(f"'{args.app_name}' adicionado ao grupo '{args.group}'.")
    return 0


def _run_restore(name: str, args: argparse.Namespace) -> int:
    layouts = store.list_layouts()
    layout = layouts.get(name)
    if not layout:
        print(f"Layout '{name}' não encontrado.", file=sys.stderr)
        return 1
    if args.delay > 0:
        time.sleep(args.delay)
    try:
        report = restore.restore_layout(
            layout,
            always_launch=args.always_launch,
            wait_timeout=args.timeout,
            close_others=args.close_others,
            on_progress=lambda msg: print(f"  {msg}"),
        )
    except BridgeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    summary = restore.report_summary(report)
    print(f"Concluído: {summary}.")
    for fail in report.failed:
        print(f"  ! {fail}")
    notify.send_notification(
        f"Layout '{name}'",
        summary,
        urgency="critical" if report.failed else "normal",
    )
    return 0 if not report.failed else 2


def _cmd_restore(args: argparse.Namespace) -> int:
    return _run_restore(args.name, args)


def _cmd_auto(args: argparse.Namespace) -> int:
    try:
        monitors = bridge.list_monitors()
    except BridgeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    connectors = {m.connector for m in monitors}
    name = store.best_layout_match(store.list_layouts(), connectors)
    if not name:
        print(
            "Nenhum layout corresponde ao setup de monitores atual "
            f"({', '.join(sorted(connectors)) or 'nenhum'}).",
            file=sys.stderr,
        )
        return 1
    print(f"Setup '{', '.join(sorted(connectors))}' → layout '{name}'")
    return _run_restore(name, args)


def _cmd_doctor(_args: argparse.Namespace) -> int:
    symbols = {"ok": "✓", "warn": "⚠", "err": "✗", "info": "ℹ"}
    has_err = False
    for level, msg in doctor.run_checks():
        if level == "err":
            has_err = True
        print(f"  {symbols.get(level, '?')} {msg}")
    return 1 if has_err else 0


def _cmd_autostart(args: argparse.Namespace) -> int:
    if sys.platform not in ("linux", "win32"):
        print("Aviso: autostart só é suportado em Linux (GNOME) e Windows.", file=sys.stderr)
    if args.remove:
        if autostart.remove_autostart():
            print("Restauração automática no login removida.")
        else:
            print("Nenhuma entrada de autostart encontrada.")
        return 0
    if not args.name:
        current = autostart.installed_layout()
        if current == "auto":
            print("Autostart ativo: modo 'auto' (escolhe o layout pelo setup de monitores).")
            print(f"  Arquivo: {autostart.desktop_path()}")
        elif current:
            print(f"Autostart ativo: layout '{current}' será restaurado no login.")
            print(f"  Arquivo: {autostart.desktop_path()}")
        else:
            print("Autostart não configurado. Use: layouts autostart <nome>")
        return 0
    is_auto = args.name == "auto"
    if not is_auto and args.name not in store.list_layouts():
        print(f"Layout '{args.name}' não encontrado.", file=sys.stderr)
        return 1
    path = autostart.install_autostart(
        args.name,
        delay=args.delay,
        always_launch=args.always_launch,
        close_others=args.close_others,
        auto=is_auto,
    )
    alvo = "auto (detecta monitores)" if is_auto else f"'{args.name}'"
    print(f"Autostart configurado: {alvo} será restaurado no login.")
    print(f"  Arquivo: {path}")
    print("  Para remover: layouts autostart --remove")
    return 0


def _cmd_map(args: argparse.Namespace) -> int:
    layout = store.list_layouts().get(args.name)
    if not layout:
        print(f"Layout '{args.name}' não encontrado.", file=sys.stderr)
        return 1
    monitors = mapview.monitors_from_layout(layout)
    if not monitors:
        try:
            monitors = bridge.list_monitors()
        except BridgeError:
            monitors = []
    size = shutil.get_terminal_size((100, 30))
    lines = mapview.render_map(monitors, layout.get("windows", []), size.columns - 2, min(24, size.lines - 4))
    print(f"Mapa do layout '{args.name}':")
    for line in lines:
        print(line.rstrip())
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    try:
        payload = store.export_payload(name=args.name, include_all=args.all)
    except KeyError:
        print(f"Layout '{args.name}' não encontrado.", file=sys.stderr)
        return 1
    if args.output:
        out = Path(args.output)
    elif args.all:
        out = Path("layouts-backup.layout.json")
    else:
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in args.name)
        out = Path(f"{safe.strip()}.layout.json")
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    what = "Todos os layouts" if args.all else f"Layout '{args.name}'"
    print(f"{what} exportado(s) para {out}")
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Erro ao ler '{args.file}': {exc}", file=sys.stderr)
        return 1
    existing = set(store.list_layouts())
    try:
        imported = store.import_payload(data)
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    for name in imported:
        suffix = " (substituído)" if name in existing else ""
        print(f"  • {name}{suffix}")
    print(f"{len(imported)} layout(s) importado(s).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="layouts",
        description="Grava e restaura aplicativos e posições em múltiplos monitores (GNOME Wayland).",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Verifica extensão GNOME, monitores e layouts salvos.")
    sub.add_parser("list", help="Lista os layouts salvos e seus aplicativos.")

    p_cur = sub.add_parser("current", help="Mostra as janelas abertas agora.")
    p_cur.add_argument("--include-self", action="store_true", help="Inclui a janela do próprio terminal.")

    p_save = sub.add_parser("save", help="Salva as janelas atuais com um nome.")
    p_save.add_argument("name", help="Nome do layout.")
    p_save.add_argument("--include-self", action="store_true", help="Inclui a janela do próprio terminal.")

    p_add = sub.add_parser("add", help="Adiciona janelas abertas a um grupo/layout existente.")
    p_add.add_argument("name", help="Nome do grupo/layout.")
    p_add.add_argument("--app", help="Filtra por nome do app, classe ou título.")
    p_add.add_argument("--include-self", action="store_true", help="Inclui a janela do próprio terminal.")

    p_add_cmd = sub.add_parser("add-cmd", help="Adiciona manualmente um app/comando a um grupo.")
    p_add_cmd.add_argument("group", help="Nome do grupo/layout.")
    p_add_cmd.add_argument("--name", dest="app_name", required=True, help="Nome exibido do aplicativo.")
    p_add_cmd.add_argument("--cmd", required=True, help="Comando para abrir o aplicativo.")
    p_add_cmd.add_argument("--monitor", help="Conector da tela (ex: eDP-1, HDMI-1).")
    p_add_cmd.add_argument("--maximized", action="store_true", help="Abrir maximizado.")

    p_res = sub.add_parser("restore", help="Restaura um layout salvo.")
    p_res.add_argument("name", help="Nome do layout.")
    p_res.add_argument("--always-launch", action="store_true", help="Abre novas instâncias em vez de reaproveitar.")
    p_res.add_argument("--timeout", type=float, default=20.0, help="Tempo máximo (s) aguardando apps abrirem.")
    p_res.add_argument("--delay", type=float, default=0.0, help="Aguarda N segundos antes de restaurar.")
    p_res.add_argument("--close-others", action="store_true", help="Fecha janelas abertas que não estão no layout.")

    p_auto = sub.add_parser("autostart", help="Restaura um layout automaticamente no login.")
    p_auto.add_argument("name", nargs="?", help="Nome do layout, 'auto' ou omita para ver o status.")
    p_auto.add_argument("--remove", action="store_true", help="Remove a restauração automática.")
    p_auto.add_argument("--always-launch", action="store_true", help="Sempre abrir novas instâncias no login.")
    p_auto.add_argument("--close-others", action="store_true", help="Fechar janelas fora do layout no login.")
    p_auto.add_argument("--delay", type=float, default=8.0, help="Segundos de espera antes de restaurar (padrão: 8).")

    p_auto_cmd = sub.add_parser(
        "auto",
        help="Detecta o setup de monitores e restaura o layout correspondente.",
    )
    p_auto_cmd.add_argument("--always-launch", action="store_true")
    p_auto_cmd.add_argument("--timeout", type=float, default=20.0)
    p_auto_cmd.add_argument("--delay", type=float, default=0.0)
    p_auto_cmd.add_argument("--close-others", action="store_true")

    sub.add_parser("doctor", help="Diagnostica extensão, monitores, layouts e autostart.")

    p_map = sub.add_parser("map", help="Desenha um mapa ASCII dos monitores e janelas do layout.")
    p_map.add_argument("name", help="Nome do layout.")

    p_exp = sub.add_parser("export", help="Exporta layout(s) para um arquivo JSON.")
    p_exp.add_argument("name", nargs="?", help="Nome do layout (omita com --all).")
    p_exp.add_argument("-o", "--output", help="Arquivo de destino (padrão: <nome>.layout.json).")
    p_exp.add_argument("--all", action="store_true", help="Exporta todos os layouts.")

    p_imp = sub.add_parser("import", help="Importa layout(s) de um arquivo JSON.")
    p_imp.add_argument("file", help="Arquivo .json gerado por 'layouts export'.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            parser.print_help()
            return 0
        try:
            from .tui import run_tui
        except ImportError as exc:
            print(f"Interface interativa indisponível: {exc}", file=sys.stderr)
            if sys.platform == "win32":
                print("No Windows instale o suporte a terminal: pip install windows-curses", file=sys.stderr)
            return 1
        return run_tui()

    handlers = {
        "status": _cmd_status,
        "list": _cmd_list,
        "current": _cmd_current,
        "save": _cmd_save,
        "add": _cmd_add,
        "add-cmd": _cmd_add_cmd,
        "restore": _cmd_restore,
        "autostart": _cmd_autostart,
        "auto": _cmd_auto,
        "doctor": _cmd_doctor,
        "map": _cmd_map,
        "export": _cmd_export,
        "import": _cmd_import,
    }
    return handlers[args.command](args)
