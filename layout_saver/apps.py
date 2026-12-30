"""Resolução de nomes amigáveis e comandos de lançamento via .desktop e /proc."""

from __future__ import annotations

import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DESKTOP_DIRS = (
    Path.home() / ".local/share/applications",
    Path.home() / ".local/share/flatpak/exports/share/applications",
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
    Path("/var/lib/snapd/desktop/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
)

_FIELD_CODE_RE = re.compile(r"%[fFuUdDnNickvm]")


@dataclass(frozen=True)
class DesktopEntry:
    desktop_id: str
    name: str
    exec_cmd: list[str]
    startup_wm_class: str
    path: Path


def clean_exec_line(raw_exec: str) -> list[str]:
    """Converte a linha Exec= de um .desktop em argv sem placeholders %u/%f."""
    if not raw_exec:
        return []
    # Preserva %% como literal % usando marcador temporário.
    sentinel = "\x00PCT\x00"
    prepared = raw_exec.replace("%%", sentinel)
    try:
        tokens = shlex.split(prepared)
    except ValueError:
        tokens = prepared.split()

    cleaned: list[str] = []
    skip_flatpak_markers = {"@@u", "@@f", "@@"}
    for tok in tokens:
        if tok in ("%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"):
            continue
        if tok in skip_flatpak_markers:
            continue
        tok = _FIELD_CODE_RE.sub("", tok).replace(sentinel, "%").strip()
        if tok:
            cleaned.append(tok)
    if "--file-forwarding" in cleaned:
        cleaned = [t for t in cleaned if t != "--file-forwarding"]
    return cleaned


def parse_desktop_file(path: Path) -> DesktopEntry | None:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    in_entry = False
    values: dict[str, str] = {}
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_entry = stripped == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        values.setdefault(key.strip(), val.strip())

    if values.get("Type", "Application") != "Application":
        return None

    exec_cmd = clean_exec_line(values.get("Exec", ""))
    if not exec_cmd:
        return None

    name = (
        values.get("Name[pt_BR]")
        or values.get("Name[pt]")
        or values.get("Name")
        or path.stem
    )
    return DesktopEntry(
        desktop_id=path.name,
        name=name,
        exec_cmd=exec_cmd,
        startup_wm_class=values.get("StartupWMClass", ""),
        path=path,
    )


class DesktopIndex:
    """Índice leve dos arquivos .desktop disponíveis no sistema."""

    def __init__(self, dirs: tuple[Path, ...] = DESKTOP_DIRS) -> None:
        self._by_id: dict[str, DesktopEntry] = {}
        self._by_wm_class: dict[str, DesktopEntry] = {}
        self._loaded = False
        self._dirs = dirs

    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for base in self._dirs:
            if not base.is_dir():
                continue
            try:
                candidates = sorted(base.glob("*.desktop"))
            except OSError:
                continue
            for path in candidates:
                if path.name in self._by_id:
                    continue
                entry = parse_desktop_file(path)
                if not entry:
                    continue
                self._by_id[entry.desktop_id] = entry
                if entry.startup_wm_class:
                    self._by_wm_class.setdefault(entry.startup_wm_class.lower(), entry)
                self._by_wm_class.setdefault(path.stem.lower(), entry)

    def lookup(
        self,
        app_id: str = "",
        gtk_app_id: str = "",
        wm_class: str = "",
    ) -> DesktopEntry | None:
        self.load()
        candidates = []
        if app_id:
            candidates.append(app_id)
            if not app_id.endswith(".desktop"):
                candidates.append(f"{app_id}.desktop")
        if gtk_app_id:
            candidates.append(gtk_app_id)
            if not gtk_app_id.endswith(".desktop"):
                candidates.append(f"{gtk_app_id}.desktop")
        for cid in candidates:
            if cid in self._by_id:
                return self._by_id[cid]
            lower = cid.lower()
            for key, entry in self._by_id.items():
                if key.lower() == lower:
                    return entry
        if wm_class:
            lw = wm_class.lower()
            if lw in self._by_wm_class:
                return self._by_wm_class[lw]
            # Ex.: 'gnome-terminal-server' ou 'org.gnome.Nautilus'
            tail = lw.split(".")[-1]
            if tail in self._by_wm_class:
                return self._by_wm_class[tail]
        return None


def cmdline_from_pid(pid: int) -> list[str]:
    """Lê /proc/<pid>/cmdline como fallback seguro quando não há .desktop."""
    if not pid or pid <= 0:
        return []
    cmdline_path = Path(f"/proc/{pid}/cmdline")
    try:
        raw = cmdline_path.read_bytes()
    except OSError:
        return []
    parts = [p.decode("utf-8", errors="replace") for p in raw.split(b"\x00") if p]
    if not parts:
        return []
    # Ignora flags internas de subprocessos Electron/Chromium se vazarem.
    if any(p.startswith("--type=") for p in parts[1:]):
        return []
    return parts


def resolve_app_info(window: dict[str, Any], index: DesktopIndex | None = None) -> tuple[str, list[str], str]:
    """Retorna (app_name, command_argv, source) para uma janela serializada."""
    idx = index or DesktopIndex()
    app_id = (window.get("app_id") or "").strip()
    gtk_app_id = (window.get("gtk_app_id") or "").strip()
    wm_class = (window.get("wm_class") or "").strip()
    raw_app_name = (window.get("app_name") or "").strip()
    title = (window.get("title") or "").strip()
    pid = int(window.get("pid") or 0)

    entry = idx.lookup(app_id=app_id, gtk_app_id=gtk_app_id, wm_class=wm_class)
    if entry:
        name = raw_app_name or entry.name
        return name, list(entry.exec_cmd), "desktop"

    if sys.platform == "win32":
        from . import winbackend
        exe = winbackend.exe_path_from_pid(pid)
        name = raw_app_name or wm_class or title or (Path(exe).stem if exe else "Aplicativo desconhecido")
        if exe:
            return name, [exe], "win32"
        return name, [], "none"

    cmd = cmdline_from_pid(pid)
    name = raw_app_name or wm_class or title or (Path(cmd[0]).name if cmd else "Aplicativo desconhecido")
    if cmd:
        return name, cmd, "proc"
    return name, [], "none"


def get_ancestor_pids() -> set[int]:
    """Retorna PIDs do processo atual e seus ancestrais (para identificar o próprio terminal)."""
    if sys.platform == "win32":
        try:
            from . import winbackend
            return winbackend.ancestor_pids()
        except Exception:
            return {os.getpid()}
    pids: set[int] = {os.getpid()}
    try:
        import psutil

        proc = psutil.Process(os.getpid())
        for parent in proc.parents():
            pids.add(parent.pid)
        return pids
    except Exception:
        pass

    # Fallback sem psutil lendo PPid de /proc/<pid>/status
    cur = os.getpid()
    for _ in range(32):
        try:
            status = Path(f"/proc/{cur}/status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        ppid = 0
        for line in status.splitlines():
            if line.startswith("PPid:"):
                try:
                    ppid = int(line.split(":", 1)[1].strip())
                except ValueError:
                    ppid = 0
                break
        if ppid <= 1 or ppid in pids:
            break
        pids.add(ppid)
        cur = ppid
    return pids


def is_self_terminal_window(window: dict[str, Any], ancestor_pids: set[int]) -> bool:
    """Identifica se a janela pertence ao terminal que está executando o script."""
    pid = int(window.get("pid") or 0)
    if pid and pid in ancestor_pids:
        return True
    # Heurística extra: janela com foco se nenhum ancestral casar diretamente (ex.: gnome-terminal-server)
    return False


def format_command(cmd: list[str]) -> str:
    if not cmd:
        return "(sem comando)"
    return " ".join(shlex.quote(c) for c in cmd)
