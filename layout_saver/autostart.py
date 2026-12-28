"""Restaura um layout automaticamente no login via ~/.config/autostart."""

from __future__ import annotations

from pathlib import Path

AUTOSTART_DIR = Path.home() / ".config/autostart"
FILENAME = "layout-saver-restore.desktop"
LAYOUT_KEY = "X-LayoutSaver-Layout"


def desktop_path(directory: Path | None = None) -> Path:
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
            if line.startswith(f"{LAYOUT_KEY}="):
                name = line.split("=", 1)[1].strip()
                return name or None
    except OSError:
        return None
    return None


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
    target_dir = directory or AUTOSTART_DIR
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
