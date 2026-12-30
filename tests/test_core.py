"""Testes unitários do núcleo do layout-saver (stdlib unittest)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from layout_saver.apps import DesktopIndex, clean_exec_line, parse_desktop_file, resolve_app_info
from layout_saver.autostart import (
    desktop_path,
    install_autostart,
    installed_layout,
    remove_autostart,
)
from layout_saver.bridge import BridgeError, MonitorInfo, match_monitor_for_rect, try_enable_extension
from layout_saver.doctor import run_checks
from layout_saver.mapview import monitors_from_layout, render_map, render_map_cells
from layout_saver.notify import send_notification
from layout_saver.restore import (
    RestoreReport,
    compute_target_rect,
    match_existing_windows,
    report_summary,
    resolve_target_monitor,
)
from layout_saver.store import (
    add_windows_to_layout,
    best_layout_match,
    build_window_record,
    delete_layout,
    export_payload,
    import_payload,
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


class TestAutostart(unittest.TestCase):
    def test_install_status_remove_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = install_autostart("Trabalho", delay=8, directory=directory)
            self.assertEqual(path, desktop_path(directory))
            content = path.read_text(encoding="utf-8")
            self.assertIn("Exec=layouts restore \"Trabalho\" --delay 8", content)
            self.assertIn("X-LayoutSaver-Layout=Trabalho", content)
            self.assertEqual(installed_layout(directory), "Trabalho")

            install_autostart("Dev", always_launch=True, directory=directory)
            self.assertEqual(installed_layout(directory), "Dev")
            self.assertIn("--always-launch", path.read_text(encoding="utf-8"))

            self.assertTrue(remove_autostart(directory))
            self.assertIsNone(installed_layout(directory))
            self.assertFalse(remove_autostart(directory))

    def test_autostart_close_others_and_auto(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = install_autostart(
                "Trabalho",
                close_others=True,
                directory=directory,
            )
            content = path.read_text(encoding="utf-8")
            self.assertIn("--close-others", content)

            install_autostart("auto", auto=True, directory=directory)
            content = path.read_text(encoding="utf-8")
            self.assertIn("Exec=layouts auto --delay 8", content)
            self.assertEqual(installed_layout(directory), "auto")

    def test_install_rejects_empty_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                install_autostart("   ", directory=Path(tmp))


class TestNotify(unittest.TestCase):
    @patch("layout_saver.notify.shutil.which", return_value=None)
    def test_returns_false_without_notify_send(self, _which) -> None:
        self.assertFalse(send_notification("t", "b"))

    @patch("layout_saver.notify.subprocess.run")
    @patch("layout_saver.notify.shutil.which", return_value="/usr/bin/notify-send")
    def test_sends_desktop_notification(self, _which, mock_run) -> None:
        mock_run.return_value = MagicMock(returncode=0)
        self.assertTrue(send_notification("Layout 'X'", "1 aberta(s)"))
        args = mock_run.call_args[0][0]
        self.assertIn("notify-send", args[0])
        self.assertIn("Layout 'X'", args)
        self.assertIn("1 aberta(s)", args)


class TestReportSummary(unittest.TestCase):
    def test_report_summary_counts(self) -> None:
        report = RestoreReport(
            repositioned=["a", "b"],
            launched=["c"],
            failed=["d"],
        )
        self.assertEqual(
            report_summary(report),
            "2 reposicionada(s), 1 aberta(s), 0 fechada(s), 1 falha(s)",
        )


class TestMapView(unittest.TestCase):
    def setUp(self) -> None:
        self.edp = MonitorInfo(0, "eDP-1", "Tela embutida", 0, 0, 1920, 1080, 1.0, True)
        self.hdmi = MonitorInfo(1, "HDMI-1", 'LG 19"', 1920, 0, 1366, 768, 1.0, False)
        self.monitors = [self.edp, self.hdmi]

    def test_monitors_from_layout_roundtrip(self) -> None:
        layout = {"monitors": {m.connector: m.to_dict() for m in self.monitors}}
        restored = monitors_from_layout(layout)
        self.assertEqual([m.connector for m in restored], ["eDP-1", "HDMI-1"])
        self.assertEqual(restored[0].width, 1920)
        self.assertTrue(restored[0].primary)

    def test_render_map_draws_monitors_and_windows(self) -> None:
        windows = [
            {"app_name": "Firefox", "x": 100, "y": 100, "width": 800, "height": 600},
            {"app_name": "Terminal", "x": 2000, "y": 100, "width": 800, "height": 600},
        ]
        lines = render_map(self.monitors, windows, cols=80, rows=24)
        self.assertEqual(len(lines), 24)
        self.assertTrue(all(len(line) == 80 for line in lines))
        joined = "\n".join(lines)
        self.assertIn("eDP-1", joined)
        self.assertIn("HDMI-1", joined)
        self.assertIn("Firefox", joined)
        self.assertIn("Terminal", joined)

    def test_render_map_without_monitors(self) -> None:
        lines = render_map([], [{"app_name": "X"}], cols=40, rows=10)
        self.assertIn("nenhum monitor", "\n".join(lines))

    def test_render_map_cells_tags_match_render_map(self) -> None:
        windows = [
            {"app_name": "Firefox", "x": 100, "y": 100, "width": 800, "height": 600,
             "monitor_connector": "eDP-1"},
        ]
        cells = render_map_cells(self.monitors, windows, cols=80, rows=24)
        plain = ["".join(ch for ch, _ in row) for row in cells]
        self.assertEqual(plain, render_map(self.monitors, windows, cols=80, rows=24))
        tags = {tag for row in cells for _, tag in row if tag}
        self.assertTrue(any(t.startswith("mon:") for t in tags))
        self.assertTrue(any(t.startswith("win:") for t in tags))
        self.assertTrue(any(t.startswith("mlbl:") or t.startswith("wlbl:") for t in tags))

    def test_window_connector_falls_back_to_geometry(self) -> None:
        # Janela sem monitor_connector: centro dentro do HDMI-1 (x>=1920).
        cells = render_map_cells(
            self.monitors,
            [{"app_name": "Ext", "x": 2000, "y": 50, "width": 400, "height": 300}],
            cols=80, rows=24,
        )
        win_tags = {tag for row in cells for _, tag in row if tag.startswith("win:")}
        self.assertIn("win:HDMI-1", win_tags)


class TestExportImport(unittest.TestCase):
    def _seed(self, path: Path) -> None:
        mon = MonitorInfo(0, "eDP-1", "Tela", 0, 0, 1920, 1080, 1.0, True)
        rec = build_window_record(
            {
                "app_id": "demo.desktop",
                "app_name": "Demo",
                "wm_class": "demo",
                "title": "Demo",
                "pid": 0,
                "x": 0, "y": 0, "width": 800, "height": 600,
                "monitor": 0, "workspace": 0,
            },
            [mon],
            DesktopIndex(dirs=()),
        )
        save_layout("Trabalho", [rec], [mon], path=path)

    def test_single_layout_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.json"
            dst = Path(tmp) / "dst.json"
            self._seed(src)
            payload = export_payload("Trabalho", path=src)
            self.assertEqual(payload["name"], "Trabalho")
            self.assertEqual(payload["format"], "layout-saver")

            names = import_payload(payload, path=dst)
            self.assertEqual(names, ["Trabalho"])
            imported = list_layouts(path=dst)["Trabalho"]
            self.assertEqual(len(imported["windows"]), 1)
            self.assertEqual(imported["windows"][0]["app_name"], "Demo")

    def test_bulk_export_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.json"
            dst = Path(tmp) / "dst.json"
            self._seed(src)
            payload = export_payload(include_all=True, path=src)
            self.assertIn("layouts", payload)
            names = import_payload(payload, path=dst)
            self.assertEqual(names, ["Trabalho"])

    def test_import_invalid_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                import_payload({"foo": "bar"}, path=Path(tmp) / "x.json")


class TestCloseOthers(unittest.TestCase):
    def test_close_others_skips_matched_and_self_terminal(self) -> None:
        from layout_saver import restore as restore_mod

        mon = MonitorInfo(0, "eDP-1", "Tela", 0, 0, 1920, 1080, 1.0, True)
        layout = {
            "windows": [
                {
                    "app_name": "AppA", "app_id": "a.desktop", "wm_class": "a",
                    "title": "", "command": ["a"], "workspace": 0,
                    "width": 100, "height": 100, "rel_x": 0, "rel_y": 0,
                }
            ]
        }
        live = [
            {"id": 1, "app_id": "a.desktop", "app_name": "AppA", "pid": 100,
             "x": 0, "y": 0, "width": 100, "height": 100, "workspace": 0},
            {"id": 2, "app_id": "b.desktop", "app_name": "Extra", "pid": 200,
             "x": 0, "y": 0, "width": 100, "height": 100, "workspace": 0},
            {"id": 3, "app_id": "t.desktop", "app_name": "Terminal", "pid": 999,
             "x": 0, "y": 0, "width": 100, "height": 100, "workspace": 0},
        ]
        with patch("layout_saver.bridge.list_monitors", return_value=[mon]), \
             patch("layout_saver.bridge.list_windows", return_value=live), \
             patch("layout_saver.bridge.place_window", return_value=True), \
             patch("layout_saver.bridge.close_window", return_value=True) as mock_close, \
             patch.object(restore_mod, "get_ancestor_pids", return_value={999}):
            report = restore_mod.restore_layout(layout, close_others=True, wait_timeout=0.1)

        mock_close.assert_called_once_with(2)
        self.assertEqual(report.closed, ["Extra"])
        self.assertEqual(report.repositioned, ["AppA"])
        self.assertEqual(report.failed, [])

    def test_on_step_reports_monotonic_progress(self) -> None:
        from layout_saver import restore as restore_mod

        mon = MonitorInfo(0, "eDP-1", "Tela", 0, 0, 1920, 1080, 1.0, True)
        layout = {
            "windows": [
                {"app_name": "A", "app_id": "a.d", "wm_class": "a", "title": "",
                 "command": ["a"], "workspace": 0, "width": 100, "height": 100,
                 "rel_x": 0, "rel_y": 0},
                {"app_name": "B", "app_id": "b.d", "wm_class": "b", "title": "",
                 "command": [], "workspace": 0, "width": 100, "height": 100,
                 "rel_x": 0, "rel_y": 0},
            ]
        }
        live = [
            {"id": 1, "app_id": "a.d", "app_name": "A", "pid": 1,
             "x": 0, "y": 0, "width": 100, "height": 100, "workspace": 0},
        ]
        steps: list[tuple[int, int]] = []
        with patch("layout_saver.bridge.list_monitors", return_value=[mon]), \
             patch("layout_saver.bridge.list_windows", return_value=live), \
             patch("layout_saver.bridge.place_window", return_value=True):
            restore_mod.restore_layout(
                layout, wait_timeout=0.1, on_step=lambda d, t: steps.append((d, t))
            )
        self.assertTrue(steps)
        self.assertEqual(steps[-1], (2, 2))
        self.assertEqual([d for d, _ in steps], sorted(d for d, _ in steps))


class TestBestLayoutMatch(unittest.TestCase):
    def _layouts(self) -> dict:
        return {
            "SóNote": {"monitors": {"eDP-1": {}}, "updated_at": "2026-01-01T00:00:00"},
            "Dock": {"monitors": {"eDP-1": {}, "HDMI-1": {}}, "updated_at": "2026-01-02T00:00:00"},
            "Outro": {"monitors": {"DP-1": {}}, "updated_at": "2026-01-03T00:00:00"},
        }

    def test_exact_match_wins(self) -> None:
        layouts = self._layouts()
        self.assertEqual(best_layout_match(layouts, {"eDP-1", "HDMI-1"}), "Dock")

    def test_subset_match_prefers_fewer_extra_monitors(self) -> None:
        layouts = self._layouts()
        # Com só eDP-1: 'SóNote' (0 extras) vence 'Dock' (1 extra).
        self.assertEqual(best_layout_match(layouts, {"eDP-1"}), "SóNote")

    def test_no_overlap_returns_none(self) -> None:
        layouts = self._layouts()
        self.assertIsNone(best_layout_match(layouts, {"DP-2"}))
        self.assertIsNone(best_layout_match(layouts, set()))


class TestDoctor(unittest.TestCase):
    def test_run_checks_returns_valid_levels(self) -> None:
        checks = run_checks()
        self.assertTrue(checks)
        for level, msg in checks:
            self.assertIn(level, ("ok", "warn", "err", "info"))
            self.assertTrue(msg)

    @patch("layout_saver.doctor.bridge.ping", side_effect=BridgeError("fora"))
    @patch("layout_saver.doctor.bridge.list_monitors", side_effect=BridgeError("fora"))
    def test_extension_error_is_reported(self, _mon, _ping) -> None:
        errs = [m for lvl, m in run_checks() if lvl == "err"]
        self.assertTrue(any("Extensão" in m for m in errs))


class TestWindowsBackend(unittest.TestCase):
    def test_winbackend_importable_off_windows(self) -> None:
        from layout_saver import winbackend
        with self.assertRaises(BridgeError):
            winbackend.ping()

    def test_autostart_win32_writes_bat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with patch("sys.platform", "win32"):
                path = install_autostart("Trabalho", delay=5, directory=directory)
                self.assertTrue(path.name.endswith(".bat"))
                content = path.read_text(encoding="utf-8")
                self.assertIn('-m layout_saver restore "Trabalho" --delay 5', content)
                self.assertIn("X-LayoutSaver-Layout=Trabalho", content)
                self.assertEqual(installed_layout(directory), "Trabalho")
                self.assertTrue(remove_autostart(directory))
                self.assertIsNone(installed_layout(directory))

    def test_desktop_path_win32_uses_startup_folder(self) -> None:
        with patch("sys.platform", "win32"), patch.dict(
            "os.environ", {"APPDATA": r"C:\Users\x\AppData\Roaming"}
        ):
            p = desktop_path()
            self.assertIn("Startup", str(p))
            self.assertTrue(p.name.endswith(".bat"))

    def test_resolve_app_info_win32_uses_exe(self) -> None:
        from layout_saver import winbackend
        window = {
            "app_id": "notepad.exe",
            "gtk_app_id": "",
            "wm_class": "Notepad",
            "app_name": "Notepad",
            "title": "Sem título",
            "pid": 1234,
        }
        with patch("sys.platform", "win32"), patch.object(
            winbackend, "exe_path_from_pid", return_value=r"C:\Windows\notepad.exe"
        ):
            name, cmd, src = resolve_app_info(window, DesktopIndex(dirs=()))
        self.assertEqual(src, "win32")
        self.assertEqual(name, "Notepad")
        self.assertEqual(cmd, [r"C:\Windows\notepad.exe"])


if __name__ == "__main__":
    unittest.main()
