"""Cliente D-Bus para a extensão GNOME Shell (layout-bridge@local) e Mutter."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any

DBUS_NAME = "org.local.LayoutBridge"
DBUS_PATH = "/org/local/LayoutBridge"
DBUS_IFACE = "org.local.LayoutBridge"
MUTTER_NAME = "org.gnome.Mutter.DisplayConfig"
MUTTER_PATH = "/org/gnome/Mutter/DisplayConfig"
EXTENSION_UUID = "layout-bridge@local"
DBUS_TIMEOUT_MS = 3000


class BridgeError(RuntimeError):
    """Erro ao se comunicar com a extensão Layout Bridge no GNOME Shell."""


@dataclass(frozen=True)
class MonitorInfo:
    index: int
    connector: str
    name: str
    x: int
    y: int
    width: int
    height: int
    scale: float
    primary: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "connector": self.connector,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "scale": self.scale,
            "primary": self.primary,
        }

    def contains_point(self, px: float, py: float) -> bool:
        return self.x <= px < self.x + self.width and self.y <= py < self.y + self.height


def _get_session_bus():
    try:
        from gi.repository import Gio
    except ImportError as exc:
        raise BridgeError("Biblioteca PyGObject (gi.repository.Gio) não encontrada.") from exc
    return Gio.bus_get_sync(Gio.BusType.SESSION, None), Gio


def try_enable_extension() -> bool:
    """Tenta habilitar a extensão se ela já tiver sido descoberta pelo GNOME Shell."""
    if not shutil.which("gnome-extensions"):
        return False
    try:
        info = subprocess.run(
            ["gnome-extensions", "info", EXTENSION_UUID],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if info.returncode != 0:
            return False
        en = subprocess.run(
            ["gnome-extensions", "enable", EXTENSION_UUID],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if en.returncode == 0:
            time.sleep(0.35)
            return True
    except Exception:
        return False
    return False


def ping(*, auto_enable: bool = True) -> dict[str, Any]:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.ping()
    bus, Gio = _get_session_bus()
    from gi.repository import GLib

    def _call() -> dict[str, Any]:
        res = bus.call_sync(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_IFACE,
            "Ping",
            None,
            GLib.VariantType("(s)"),
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
        return json.loads(res.unpack()[0])

    try:
        return _call()
    except Exception as exc:
        if auto_enable and try_enable_extension():
            try:
                return _call()
            except Exception as retry_exc:
                exc = retry_exc
        raise BridgeError(
            "Extensão 'layout-bridge@local' não está respondendo no D-Bus. "
            "Execute ./install.sh; no Wayland, pode ser necessário encerrar a sessão e entrar "
            "novamente uma vez, depois rodar: gnome-extensions enable layout-bridge@local"
        ) from exc


def list_monitors() -> list[MonitorInfo]:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.list_monitors()
    bus, Gio = _get_session_bus()
    try:
        res = bus.call_sync(
            MUTTER_NAME,
            MUTTER_PATH,
            MUTTER_NAME,
            "GetCurrentState",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
    except Exception as exc:
        raise BridgeError(f"Não foi possível consultar monitores via Mutter: {exc}") from exc

    _serial, physical_monitors, logical_monitors, _props = res.unpack()

    display_names: dict[str, str] = {}
    current_sizes: dict[str, tuple[int, int]] = {}
    for (connector, vendor, product, _serial_m), modes, mprops in physical_monitors:
        display_names[connector] = mprops.get("display-name") or f"{vendor} {product}".strip() or connector
        for mode in modes:
            mode_props = mode[6]
            if mode_props.get("is-current"):
                current_sizes[connector] = (int(mode[1]), int(mode[2]))
                break

    monitors: list[MonitorInfo] = []
    for idx, (x, y, scale, _transform, primary, mon_list, _lprops) in enumerate(logical_monitors):
        if not mon_list:
            continue
        connector = mon_list[0][0]
        raw_w, raw_h = current_sizes.get(connector, (0, 0))
        eff_scale = float(scale) if scale else 1.0
        log_w = int(round(raw_w / eff_scale)) if raw_w else 0
        log_h = int(round(raw_h / eff_scale)) if raw_h else 0
        monitors.append(
            MonitorInfo(
                index=idx,
                connector=connector,
                name=display_names.get(connector, connector),
                x=int(x),
                y=int(y),
                width=log_w,
                height=log_h,
                scale=eff_scale,
                primary=bool(primary),
            )
        )

    # Ordena primário primeiro e depois da esquerda para a direita para exibição estável.
    monitors.sort(key=lambda m: (not m.primary, m.x, m.y))
    return monitors


def match_monitor_for_rect(
    x: int,
    y: int,
    width: int,
    height: int,
    monitors: list[MonitorInfo],
    fallback_index: int = 0,
) -> MonitorInfo | None:
    if not monitors:
        return None
    cx = x + width / 2.0
    cy = y + height / 2.0
    for mon in monitors:
        if mon.contains_point(cx, cy):
            return mon
    # Se o centro caiu fora (ex.: janela parcialmente fora), usa maior interseção.
    best: MonitorInfo | None = None
    best_area = -1
    for mon in monitors:
        ix = max(0, min(x + width, mon.x + mon.width) - max(x, mon.x))
        iy = max(0, min(y + height, mon.y + mon.height) - max(y, mon.y))
        area = ix * iy
        if area > best_area:
            best_area = area
            best = mon
    if best and best_area > 0:
        return best
    if 0 <= fallback_index < len(monitors):
        return monitors[fallback_index]
    return monitors[0]


def list_windows(*, auto_enable: bool = True) -> list[dict[str, Any]]:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.list_windows()
    bus, Gio = _get_session_bus()
    from gi.repository import GLib

    def _call() -> list[dict[str, Any]]:
        res = bus.call_sync(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_IFACE,
            "ListWindows",
            None,
            GLib.VariantType("(s)"),
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
        return json.loads(res.unpack()[0])

    try:
        return _call()
    except Exception as exc:
        if auto_enable and try_enable_extension():
            try:
                return _call()
            except Exception as retry_exc:
                exc = retry_exc
        raise BridgeError(
            "Falha ao listar janelas via D-Bus. Verifique se a extensão "
            "'layout-bridge@local' está habilitada (gnome-extensions enable layout-bridge@local)."
        ) from exc


def place_window(
    window_id: int,
    x: int,
    y: int,
    width: int,
    height: int,
    maximized: bool = False,
    minimized: bool = False,
    fullscreen: bool = False,
    workspace: int = 0,
    monitor: int = -1,
) -> bool:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.place_window(
            window_id=window_id, x=x, y=y, width=width, height=height,
            maximized=maximized, minimized=minimized, fullscreen=fullscreen,
            workspace=workspace, monitor=monitor,
        )
    bus, Gio = _get_session_bus()
    from gi.repository import GLib

    params = GLib.Variant(
        "(uiiiibbbii)",
        (
            int(window_id),
            int(x),
            int(y),
            int(width),
            int(height),
            bool(maximized),
            bool(minimized),
            bool(fullscreen),
            int(workspace),
            int(monitor),
        ),
    )
    try:
        res = bus.call_sync(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_IFACE,
            "PlaceWindow",
            params,
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
        return bool(res.unpack()[0])
    except Exception as exc:
        raise BridgeError(f"Falha ao posicionar janela {window_id}: {exc}") from exc


def close_window(window_id: int) -> bool:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.close_window(window_id)
    bus, Gio = _get_session_bus()
    from gi.repository import GLib

    try:
        res = bus.call_sync(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_IFACE,
            "CloseWindow",
            GLib.Variant("(u)", (int(window_id),)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
        return bool(res.unpack()[0])
    except Exception:
        return False


def activate_window(window_id: int) -> bool:
    if sys.platform == "win32":
        from . import winbackend
        return winbackend.activate_window(window_id)
    bus, Gio = _get_session_bus()
    from gi.repository import GLib

    try:
        res = bus.call_sync(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_IFACE,
            "ActivateWindow",
            GLib.Variant("(u)", (int(window_id),)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            DBUS_TIMEOUT_MS,
            None,
        )
        return bool(res.unpack()[0])
    except Exception:
        return False
