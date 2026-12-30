"""Persistência atômica dos layouts salvos em ~/.config/layout-saver/layouts.json."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .apps import DesktopIndex, resolve_app_info
from .bridge import MonitorInfo, match_monitor_for_rect

if sys.platform == "win32":
    _config_base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    DEFAULT_STORE_PATH = _config_base / "layout-saver" / "layouts.json"
else:
    DEFAULT_STORE_PATH = Path.home() / ".config/layout-saver/layouts.json"
SCHEMA_VERSION = 1


def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def load_store(path: Path = DEFAULT_STORE_PATH) -> dict[str, Any]:
    if not path.exists():
        return {"version": SCHEMA_VERSION, "layouts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": SCHEMA_VERSION, "layouts": {}}
    if not isinstance(data, dict):
        return {"version": SCHEMA_VERSION, "layouts": {}}
    data.setdefault("version", SCHEMA_VERSION)
    if not isinstance(data.get("layouts"), dict):
        data["layouts"] = {}
    return data


def save_store(data: dict[str, Any], path: Path = DEFAULT_STORE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data["version"] = SCHEMA_VERSION
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".layouts.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def build_window_record(
    raw_window: dict[str, Any],
    monitors: list[MonitorInfo],
    desktop_index: DesktopIndex,
) -> dict[str, Any]:
    app_name, cmd, cmd_source = resolve_app_info(raw_window, desktop_index)
    x = int(raw_window.get("x", 0))
    y = int(raw_window.get("y", 0))
    w = int(raw_window.get("width", 0))
    h = int(raw_window.get("height", 0))
    mon_idx = int(raw_window.get("monitor", 0))
    mon = match_monitor_for_rect(x, y, w, h, monitors, fallback_index=mon_idx)

    rel_x = x - mon.x if mon else x
    rel_y = y - mon.y if mon else y
    return {
        "app_name": app_name,
        "app_id": raw_window.get("app_id") or "",
        "gtk_app_id": raw_window.get("gtk_app_id") or "",
        "wm_class": raw_window.get("wm_class") or "",
        "title": raw_window.get("title") or "",
        "command": cmd,
        "command_source": cmd_source,
        "monitor_connector": mon.connector if mon else "",
        "monitor_name": mon.name if mon else f"Monitor {mon_idx}",
        "monitor_index": mon.index if mon else mon_idx,
        "workspace": int(raw_window.get("workspace", 0)),
        "x": x,
        "y": y,
        "width": w,
        "height": h,
        "rel_x": rel_x,
        "rel_y": rel_y,
        "maximized": bool(raw_window.get("maximized", False)),
        "minimized": bool(raw_window.get("minimized", False)),
        "fullscreen": bool(raw_window.get("fullscreen", False)),
    }


def list_layouts(path: Path = DEFAULT_STORE_PATH) -> dict[str, dict[str, Any]]:
    return load_store(path).get("layouts", {})


def save_layout(
    name: str,
    windows: list[dict[str, Any]],
    monitors: list[MonitorInfo],
    path: Path = DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("O nome do layout não pode ser vazio.")
    store = load_store(path)
    existing = store["layouts"].get(clean_name)
    now = _now_iso()
    record = {
        "created_at": existing["created_at"] if existing and existing.get("created_at") else now,
        "updated_at": now,
        "monitors": {m.connector: m.to_dict() for m in monitors},
        "windows": windows,
    }
    store["layouts"][clean_name] = record
    save_store(store, path)
    return record


def add_windows_to_layout(
    name: str,
    new_windows: list[dict[str, Any]],
    monitors: list[MonitorInfo],
    path: Path = DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    """Adiciona novas janelas a um layout existente (ou cria se não existir)."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("O nome do layout não pode ser vazio.")
    store = load_store(path)
    existing = store["layouts"].get(clean_name)
    now = _now_iso()
    if existing:
        merged_monitors = dict(existing.get("monitors") or {})
        for m in monitors:
            merged_monitors[m.connector] = m.to_dict()
        merged_windows = list(existing.get("windows") or []) + list(new_windows)
        record = {
            "created_at": existing.get("created_at") or now,
            "updated_at": now,
            "monitors": merged_monitors,
            "windows": merged_windows,
        }
    else:
        record = {
            "created_at": now,
            "updated_at": now,
            "monitors": {m.connector: m.to_dict() for m in monitors},
            "windows": list(new_windows),
        }
    store["layouts"][clean_name] = record
    save_store(store, path)
    return record


def delete_layout(name: str, path: Path = DEFAULT_STORE_PATH) -> bool:
    store = load_store(path)
    if name not in store["layouts"]:
        return False
    del store["layouts"][name]
    save_store(store, path)
    return True


def rename_layout(old_name: str, new_name: str, path: Path = DEFAULT_STORE_PATH) -> bool:
    clean_new = new_name.strip()
    if not clean_new:
        raise ValueError("O novo nome não pode ser vazio.")
    store = load_store(path)
    if old_name not in store["layouts"]:
        return False
    if clean_new != old_name and clean_new in store["layouts"]:
        raise ValueError(f"Já existe um layout chamado '{clean_new}'.")
    entry = store["layouts"].pop(old_name)
    entry["updated_at"] = _now_iso()
    store["layouts"][clean_new] = entry
    save_store(store, path)
    return True


def best_layout_match(layouts: dict[str, dict[str, Any]], connectors: set[str]) -> str | None:
    """Escolhe o layout salvo cujo conjunto de monitores melhor corresponde aos conectores atuais.

    Critérios: maior interseção de conectores, depois menos conectores salvos
    ausentes, depois menos conectores atuais ausentes no layout, e por fim o
    layout atualizado mais recentemente.
    """
    if not connectors:
        return None
    best: tuple[tuple[int, int, int, str], str] | None = None
    for name, data in layouts.items():
        saved = {str(c) for c in (data.get("monitors") or {})}
        inter = len(saved & connectors)
        if inter == 0:
            continue
        extra = len(saved - connectors)
        missing = len(connectors - saved)
        key = (inter, -extra, -missing, str(data.get("updated_at") or ""))
        if best is None or key > best[0]:
            best = (key, name)
    return best[1] if best else None


EXPORT_FORMAT = "layout-saver"
EXPORT_VERSION = 1


def export_payload(name: str | None = None, include_all: bool = False, path: Path = DEFAULT_STORE_PATH) -> dict[str, Any]:
    """Monta o payload JSON para exportar um layout (name) ou todos (include_all)."""
    layouts = list_layouts(path)
    payload: dict[str, Any] = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION}
    if include_all:
        payload["layouts"] = layouts
        return payload
    if not name or name not in layouts:
        raise KeyError(name or "")
    payload["name"] = name
    payload.update(layouts[name])
    return payload


def import_payload(data: dict[str, Any], path: Path = DEFAULT_STORE_PATH) -> list[str]:
    """Importa payload(s) de export_payload. Retorna os nomes importados/substituídos."""
    if not isinstance(data, dict):
        raise ValueError("Arquivo de importação inválido.")

    entries: list[tuple[str, dict[str, Any]]] = []
    bulk = data.get("layouts")
    if isinstance(bulk, dict):
        entries = [(str(k), v) for k, v in bulk.items() if isinstance(v, dict)]
    elif data.get("name") and isinstance(data.get("windows"), list):
        record = {k: v for k, v in data.items() if k not in ("format", "version", "name")}
        entries = [(str(data["name"]), record)]
    if not entries:
        raise ValueError("Nenhum layout encontrado no arquivo.")

    store = load_store(path)
    imported: list[str] = []
    now = _now_iso()
    for layout_name, record in entries:
        clean = layout_name.strip()
        if not clean or not isinstance(record.get("windows"), list):
            continue
        record = dict(record)
        record.setdefault("created_at", now)
        record["updated_at"] = now
        record.setdefault("monitors", {})
        store["layouts"][clean] = record
        imported.append(clean)
    if imported:
        save_store(store, path)
    return imported


def update_window_field(
    layout_name: str,
    window_index: int,
    updates: dict[str, Any],
    path: Path = DEFAULT_STORE_PATH,
) -> bool:
    store = load_store(path)
    layout = store["layouts"].get(layout_name)
    if not layout:
        return False
    windows = layout.get("windows", [])
    if not (0 <= window_index < len(windows)):
        return False
    windows[window_index].update(updates)
    layout["updated_at"] = _now_iso()
    save_store(store, path)
    return True
