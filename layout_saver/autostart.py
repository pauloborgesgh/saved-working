"""Restaura um layout automaticamente no login (autostart do SO)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

AUTOSTART_DIR = Path.home() / ".config/autostart"
FILENAME = "layout-saver-restore.desktop"
BAT_FILENAME = "layout-saver-restore.bat"
LAYOUT_KEY = "X-LayoutSaver-Layout"


def _win_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def desktop_path(directory: Path | None = None) -> Path:
    if sys.platform == "win32":
        return (directory or _win_startup_dir()) / BAT_FILENAME
    return (directory or AUTOSTART_DIR) / FILENAME


def _escape_desktop_arg(value: str) -> str:
    """Escapa caracteres reservados do campo Exec= de arquivos .desktop."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )


def installed_layout(directory: Path | None = None) -> str | None:
    """Retorna o nome do layout configurado no autostart, ou None."""
    path = desktop_path(directory)
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if LAYOUT_KEY in line and "=" in line:
                name = line.split("=", 1)[1].strip()
                return name or None
    except OSError:
        return None
    return None


def _win_launcher() -> str:
    """pythonw.exe (sem console) quando disponível; senão python.exe."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def _install_autostart_win(
    name: str,
    delay: float,
    always_launch: bool,
    close_others: bool,
    auto: bool,
    target_dir: Path,
) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    path = desktop_path(target_dir)
    delay_str = f"{delay:g}"
    extra = ""
    if always_launch:
        extra += " --always-launch"
    if close_others:
        extra += " --close-others"

    if auto:
        cmd = f'"{_win_launcher()}" -m layout_saver auto --delay {delay_str}{extra}'
        layout_key = "auto"
    else:
        cmd = f'"{_win_launcher()}" -m layout_saver restore "{name}" --delay {delay_str}{extra}'
        layout_key = name

    content = (
        "@echo off\n"
        "rem Layout Saver — restaurar layout no login\n"
        f"rem {LAYOUT_KEY}={layout_key}\n"
        f"{cmd}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path


def install_autostart(
    name: str,
    delay: float = 8.0,
    always_launch: bool = False,
    close_others: bool = False,
    auto: bool = False,
    directory: Path | None = None,
) -> Path:
    """Cria/atualiza a entrada de autostart que restaura `name` no login.

    Com auto=True, o Exec chama `layouts auto` (escolhe o layout pelo setup
    de monitores detectado) em vez de um layout fixo.
    """
    clean = name.strip()
    if not clean:
        raise ValueError("O nome do layout não pode ser vazio.")
    target_dir = directory or (Path.home() / ".config/autostart")
    if sys.platform == "win32":
        return _install_autostart_win(clean, delay, always_launch, close_others, auto, target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = desktop_path(target_dir)

    delay_str = f"{delay:g}"
    extra = ""
    if always_launch:
        extra += " --always-launch"
    if close_others:
        extra += " --close-others"

    if auto:
        exec_line = f"layouts auto --delay {delay_str}{extra}"
        display_name = "auto (detecta monitores)"
        layout_key = "auto"
    else:
        exec_line = f"layouts restore \"{_escape_desktop_arg(clean)}\" --delay {delay_str}{extra}"
        display_name = clean
        layout_key = clean

    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name=Layout Saver — Restaurar '{display_name}'\n"
        f"Comment=Restaura automaticamente o layout '{display_name}' ao entrar no sistema\n"
        f"Exec={exec_line}\n"
        "Icon=preferences-desktop-display\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        f"{LAYOUT_KEY}={layout_key}\n"
    )
    path.write_text(content, encoding="utf-8")
    return path


def remove_autostart(directory: Path | None = None) -> bool:
    """Remove a entrada de autostart. Retorna True se existia."""
    path = desktop_path(directory)
    try:
        path.unlink()
        return True
    except OSError:
        return False
