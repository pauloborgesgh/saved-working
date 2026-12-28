"""Notificações desktop via notify-send (opcional; nunca lança exceção)."""

from __future__ import annotations

import shutil
import subprocess


def send_notification(title: str, body: str = "", urgency: str = "normal") -> bool:
    """Envia notificação pelo notify-send. Retorna False se indisponível/falhou."""
    if not shutil.which("notify-send"):
        return False
    try:
        subprocess.run(
            ["notify-send", "-a", "Layout Saver", "-u", urgency, title, body],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return True
    except Exception:
        return False
