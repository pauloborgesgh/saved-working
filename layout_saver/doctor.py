"""Diagnóstico do ambiente: extensão, monitores, layouts e autostart."""

from __future__ import annotations

import shutil
import subprocess
import sys
from typing import Any

from . import autostart, bridge, store
from .bridge import BridgeError

LEVELS = ("ok", "warn", "err", "info")


def _gnome_shell_version() -> str | None:
    exe = shutil.which("gnome-shell")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return out.stdout.strip() or out.stderr.strip() or "desconhecida"
    except Exception:
        return "desconhecida"


def run_checks() -> list[tuple[str, str]]:
    """Executa todas as verificações e retorna [(nível, mensagem)]."""
    checks: list[tuple[str, str]] = []

    # Python
    ver = sys.version.split()[0]
    checks.append(("ok" if sys.version_info >= (3, 10) else "err", f"Python {ver} (mínimo 3.10)"))

    linux = sys.platform.startswith("linux")
    supported = linux or sys.platform == "win32"
    checks.append((
        "ok" if supported else "warn",
        f"Plataforma: {sys.platform}" + ("" if supported else " — janelas só no GNOME/Wayland (Linux) ou Windows"),
    ))

    if not linux and sys.platform == "win32":
        checks.append(("info", "Backend Windows: user32 via ctypes (sem extensão)"))
        try:
            info = bridge.ping()
            checks.append(("ok", f"Backend Windows ativo (v{info.get('version', '?')})"))
        except BridgeError as exc:
            checks.append(("err", f"Backend Windows: {exc}"))
        try:
            monitors = bridge.list_monitors()
            names = ", ".join(m.connector for m in monitors) or "nenhum"
            checks.append(("ok" if monitors else "warn", f"Monitores ({len(monitors)}): {names}"))
        except BridgeError as exc:
            checks.append(("err", f"Monitores: {exc}"))
        checks.append(("info", "Notificações desktop não suportadas no Windows"))
    elif not linux:
        checks.append(("warn", "Gerenciamento de janelas indisponível: requer GNOME/Wayland ou Windows"))
        checks.append(("info", "notify-send não se aplica neste sistema"))
    else:
        # PyGObject
        try:
            import gi  # noqa: F401
            from gi.repository import Gio, GLib  # noqa: F401

            checks.append(("ok", "PyGObject (gi) disponível"))
        except Exception:
            checks.append(("err", "PyGObject não encontrado — instale: sudo apt install python3-gi gir1.2-glib-2.0"))

        # GNOME Shell
        gnome_ver = _gnome_shell_version()
        if gnome_ver is None:
            checks.append(("warn", "gnome-shell não encontrado no PATH (esperado apenas em GNOME)"))
        else:
            checks.append(("ok", f"GNOME Shell: {gnome_ver}"))

        # Extensão D-Bus
        try:
            info = bridge.ping()
            checks.append(("ok", f"Extensão layout-bridge@local ativa (v{info.get('version', '?')})"))
        except BridgeError as exc:
            checks.append(("err", f"Extensão inativa — {exc}"))

        # Monitores
        try:
            monitors = bridge.list_monitors()
            names = ", ".join(m.connector for m in monitors) or "nenhum"
            checks.append(("ok" if monitors else "warn", f"Monitores ({len(monitors)}): {names}"))
        except BridgeError as exc:
            checks.append(("err", f"Monitores: {exc}"))

        # notify-send (opcional)
        checks.append(
            ("ok" if shutil.which("notify-send") else "warn",
             "notify-send disponível" if shutil.which("notify-send") else "notify-send ausente — notificações desativadas")
        )

    # Layouts salvos e janelas sem comando
    try:
        layouts: dict[str, Any] = store.list_layouts()
        total = sum(len(l.get("windows", [])) for l in layouts.values())
        sem_cmd = sum(
            1
            for l in layouts.values()
            for w in l.get("windows", [])
            if not w.get("command")
        )
        level = "ok" if layouts else "info"
        msg = f"{len(layouts)} layout(s), {total} janela(s) salvas"
        if sem_cmd:
            msg += f" — {sem_cmd} sem comando (não poderão ser abertas)"
            level = "warn" if level == "ok" else level
        checks.append((level, msg))
    except Exception as exc:
        checks.append(("err", f"Loja de layouts: {exc}"))

    # Autostart
    current = autostart.installed_layout()
    if current == "auto":
        checks.append(("info", "Autostart ativo: modo auto (detecta monitores)"))
    elif current:
        checks.append(("info", f"Autostart ativo: layout '{current}' no login"))
    else:
        checks.append(("info", "Autostart não configurado (use: layouts autostart <nome>)"))

    return checks
