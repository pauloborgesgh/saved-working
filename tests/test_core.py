"""Testes unitários do núcleo do layout-saver (stdlib unittest)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from layout_saver.apps import DesktopIndex, clean_exec_line, parse_desktop_file
from layout_saver.bridge import MonitorInfo, match_monitor_for_rect, try_enable_extension
from layout_saver.restore import (
    compute_target_rect,
    match_existing_windows,
    resolve_target_monitor,
)
from layout_saver.store import (
    add_windows_to_layout,
    build_window_record,
    delete_layout,
    list_layouts,
    rename_layout,
    save_layout,
    update_window_field,
)


class TestApps(unittest.TestCase):
    def test_clean_exec_line_strips_field_codes_and_preserves_quotes(self) -> None:
        cmd = clean_exec_line('"/opt/My App/app" --profile="Default" %U --percent=100%%')
        self.assertEqual(cmd, ["/opt/My App/app", "--profile=Default", "--percent=100%"])

    def test_clean_exec_line_strips_flatpak_file_forwarding(self) -> None:
        cmd = clean_exec_line(
            "/usr/bin/flatpak run --branch=stable --file-forwarding com.discordapp.Discord @@u %U @@"
        )
        self.assertEqual(cmd, ["/usr/bin/flatpak", "run", "--branch=stable", "com.discordapp.Discord"])

    def test_parse_desktop_file_prefers_pt_br(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.desktop"
            p.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Files\n"
                "Name[pt_BR]=Arquivos\n"
                "Exec=nautilus --new-window %U\n"
                "StartupWMClass=org.gnome.Nautilus\n",
                encoding="utf-8",
            )
            entry = parse_desktop_file(p)
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(entry.name, "Arquivos")
            self.assertEqual(entry.exec_cmd, ["nautilus", "--new-window"])
            self.assertEqual(entry.startup_wm_class, "org.gnome.Nautilus")

    def test_desktop_index_lookup_by_wm_class(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "custom-editor.desktop"
            p.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Custom Editor\n"
                "Exec=/usr/bin/custom-editor %F\n"
                "StartupWMClass=CustomEd\n",
                encoding="utf-8",
            )
            idx = DesktopIndex(dirs=(Path(tmp),))
            found = idx.lookup(wm_class="customed")
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.name, "Custom Editor")


class TestMonitorsAndGeometry(unittest.TestCase):
    def setUp(self) -> None:
        self.edp = MonitorInfo(0, "eDP-1", "Tela embutida", 0, 0, 1920, 1080, 1.0, True)
        self.hdmi = MonitorInfo(1, "HDMI-1", 'LG Electronics 19"', 1920, 127, 1366, 768, 1.0, False)
        self.monitors = [self.edp, self.hdmi]

    def test_match_monitor_for_rect_picks_hdmi(self) -> None:
        mon = match_monitor_for_rect(2000, 200, 800, 600, self.monitors)
        self.assertEqual(mon, self.hdmi)

    def test_compute_target_rect_relative_and_clamp(self) -> None:
        saved = {"width": 1000, "height": 600, "rel_x": 100, "rel_y": 50, "x": 2020, "y": 177}
        self.assertEqual(compute_target_rect(saved, self.hdmi), (2020, 177, 1000, 600))

        # Se o HDMI-1 for desconectado, faz fallback para o primário e clampa a posição.
        fallback_mon = resolve_target_monitor({"monitor_connector": "HDMI-1", "monitor_index": 9}, [self.edp])
        self.assertEqual(fallback_mon, self.edp)
        oversized = {"width": 2500, "height": 1400, "rel_x": 500, "rel_y": 400}
        self.assertEqual(compute_target_rect(oversized, self.edp), (0, 0, 1920, 1080))


class TestStoreAndMatching(unittest.TestCase):
    def test_store_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layouts.json"
            mon = MonitorInfo(0, "eDP-1", "Tela embutida", 0, 0, 1920, 1080, 1.0, True)
            rec = build_window_record(
                {
                    "app_id": "nonexistent.desktop",
                    "app_name": "Demo App",
                    "wm_class": "demo",
                    "title": "Demo",
                    "pid": 0,
                    "x": 10,
                    "y": 20,
                    "width": 800,
                    "height": 600,
                    "monitor": 0,
                    "workspace": 0,
                },
                [mon],
                DesktopIndex(dirs=()),
            )
            save_layout("Trabalho", [rec], [mon], path=path)
            self.assertIn("Trabalho", list_layouts(path=path))

            update_window_field("Trabalho", 0, {"command": ["echo", "hi"]}, path=path)
            self.assertEqual(list_layouts(path=path)["Trabalho"]["windows"][0]["command"], ["echo", "hi"])

            rename_layout("Trabalho", "Dev", path=path)
            self.assertNotIn("Trabalho", list_layouts(path=path))
            self.assertIn("Dev", list_layouts(path=path))

            add_windows_to_layout("Dev", [dict(rec, app_name="Extra App")], [mon], path=path)
            self.assertEqual(len(list_layouts(path=path)["Dev"]["windows"]), 2)

            self.assertTrue(delete_layout("Dev", path=path))
            self.assertEqual(list_layouts(path=path), {})

    def test_match_existing_windows_prefers_title_for_same_app(self) -> None:
        saved = [
            {"app_id": "code.desktop", "wm_class": "Code", "title": "api — VS Code"},
            {"app_id": "code.desktop", "wm_class": "Code", "title": "web — VS Code"},
            {"app_id": "firefox.desktop", "wm_class": "firefox", "title": "Docs"},
        ]
        live = [
            {"id": 10, "app_id": "code.desktop", "wm_class": "Code", "title": "web — VS Code"},
            {"id": 20, "app_id": "code.desktop", "wm_class": "Code", "title": "api — VS Code"},
        ]
        matches, missing = match_existing_windows(saved, live)
        self.assertEqual(matches[0]["id"], 20)
        self.assertEqual(matches[1]["id"], 10)
        self.assertEqual(missing, [2])


class TestBridgeAutoEnable(unittest.TestCase):
    @patch("layout_saver.bridge.time.sleep")
    @patch("layout_saver.bridge.subprocess.run")
    @patch("layout_saver.bridge.shutil.which", return_value="/usr/bin/gnome-extensions")
    def test_try_enable_extension_succeeds_when_known(self, _which, mock_run, _sleep) -> None:
        mock_run.side_effect = [MagicMock(returncode=0), MagicMock(returncode=0)]
        self.assertTrue(try_enable_extension())
        self.assertEqual(mock_run.call_count, 2)

    @patch("layout_saver.bridge.subprocess.run")
    @patch("layout_saver.bridge.shutil.which", return_value="/usr/bin/gnome-extensions")
    def test_try_enable_extension_returns_false_when_unknown(self, _which, mock_run) -> None:
        mock_run.return_value = MagicMock(returncode=1)
        self.assertFalse(try_enable_extension())
        self.assertEqual(mock_run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
