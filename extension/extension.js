import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const DBUS_NAME = 'org.local.LayoutBridge';
const DBUS_PATH = '/org/local/LayoutBridge';
const VERSION = '1.1.0';

const DBUS_IFACE = `
<node>
  <interface name="org.local.LayoutBridge">
    <method name="Ping">
      <arg type="s" direction="out" name="status"/>
    </method>
    <method name="ListWindows">
      <arg type="s" direction="out" name="windows_json"/>
    </method>
    <method name="PlaceWindow">
      <arg type="u" direction="in" name="id"/>
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
      <arg type="i" direction="in" name="width"/>
      <arg type="i" direction="in" name="height"/>
      <arg type="b" direction="in" name="maximized"/>
      <arg type="b" direction="in" name="minimized"/>
      <arg type="b" direction="in" name="fullscreen"/>
      <arg type="i" direction="in" name="workspace"/>
      <arg type="i" direction="in" name="monitor"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="ActivateWindow">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="CloseWindow">
      <arg type="u" direction="in" name="id"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
  </interface>
</node>
`;

class LayoutBridgeService {
    constructor() {
        this._tracker = Shell.WindowTracker.get_default();
    }

    _getNormalWindows() {
        return global.get_window_actors()
            .map(actor => actor.meta_window)
            .filter(w => {
                if (!w)
                    return false;
                if (w.get_window_type() !== Meta.WindowType.NORMAL)
                    return false;
                if (w.is_skip_taskbar())
                    return false;
                return true;
            });
    }

    _findWindowById(id) {
        return this._getNormalWindows().find(w => w.get_id() === id) ?? null;
    }

    _serializeWindow(w) {
        const rect = w.get_frame_rect();
        const app = this._tracker.get_window_app(w);
        const ws = w.get_workspace();
        let appId = '';
        let appName = '';
        if (app) {
            try {
                appId = app.get_id() || '';
            } catch (_e) {
                appId = '';
            }
            try {
                appName = app.get_name() || '';
            } catch (_e) {
                appName = '';
            }
        }
        let gtkAppId = '';
        try {
            gtkAppId = w.get_gtk_application_id() || '';
        } catch (_e) {
            gtkAppId = '';
        }
        let pid = 0;
        try {
            pid = w.get_pid() || 0;
        } catch (_e) {
            pid = 0;
        }

        return {
            id: w.get_id(),
            title: w.get_title() || '',
            wm_class: w.get_wm_class() || '',
            gtk_app_id: gtkAppId,
            app_id: appId,
            app_name: appName,
            pid,
            monitor: w.get_monitor(),
            workspace: ws ? ws.index() : 0,
            x: rect.x,
            y: rect.y,
            width: rect.width,
            height: rect.height,
            maximized: typeof w.is_maximized === 'function'
                ? w.is_maximized()
                : Boolean(w.get_maximized?.()),
            minimized: Boolean(w.minimized),
            fullscreen: Boolean(w.fullscreen),
            has_focus: Boolean(w.has_focus()),
        };
    }

    Ping() {
        return JSON.stringify({ok: true, version: VERSION});
    }

    ListWindows() {
        const windows = this._getNormalWindows().map(w => this._serializeWindow(w));
        return JSON.stringify(windows);
    }

    _setMaximized(w, want) {
        const isMax = typeof w.is_maximized === 'function'
            ? w.is_maximized()
            : Boolean(w.get_maximized?.());
        if (want && !isMax) {
            if (typeof w.maximize === 'function')
                w.maximize();
            else
                w.maximize(Meta.MaximizeFlags.BOTH);
        } else if (!want && isMax) {
            if (typeof w.unmaximize === 'function')
                w.unmaximize();
            else
                w.unmaximize(Meta.MaximizeFlags.BOTH);
        }
    }

    PlaceWindow(id, x, y, width, height, maximized, minimized, fullscreen, workspace, monitor) {
        const w = this._findWindowById(id);
        if (!w)
            return false;

        try {
            if (minimized === false && w.minimized)
                w.unminimize();

            if (workspace >= 0) {
                const wsManager = global.workspace_manager;
                if (workspace < wsManager.get_n_workspaces()) {
                    const currentWs = w.get_workspace();
                    if (!currentWs || currentWs.index() !== workspace)
                        w.change_workspace_by_index(workspace, true);
                }
            }

            if (w.fullscreen && !fullscreen)
                w.unmake_fullscreen();

            this._setMaximized(w, false);

            const targetW = Math.max(100, width);
            const targetH = Math.max(80, height);
            const nMonitors = global.display.get_n_monitors();
            let targetMonitor = (monitor >= 0 && monitor < nMonitors) ? monitor : -1;
            if (targetMonitor < 0) {
                const cx = x + targetW / 2;
                const cy = y + targetH / 2;
                for (let i = 0; i < nMonitors; i++) {
                    const g = global.display.get_monitor_geometry(i);
                    if (cx >= g.x && cx < g.x + g.width && cy >= g.y && cy < g.y + g.height) {
                        targetMonitor = i;
                        break;
                    }
                }
            }
            if (targetMonitor >= 0 && w.get_monitor() !== targetMonitor)
                w.move_to_monitor(targetMonitor);

            w.move_resize_frame(true, x, y, targetW, targetH);

            if (fullscreen)
                w.make_fullscreen();
            else if (maximized)
                this._setMaximized(w, true);

            if (minimized)
                w.minimize();

            return true;
        } catch (e) {
            console.error(`[LayoutBridge] PlaceWindow failed for ${id}: ${e}`);
            return false;
        }
    }

    CloseWindow(id) {
        const w = this._findWindowById(id);
        if (!w)
            return false;
        try {
            w.delete(global.get_current_time());
            return true;
        } catch (e) {
            console.error(`[LayoutBridge] CloseWindow failed for ${id}: ${e}`);
            return false;
        }
    }

    ActivateWindow(id) {
        const w = this._findWindowById(id);
        if (!w)
            return false;
        try {
            if (w.minimized)
                w.unminimize();
            w.activate(global.get_current_time());
            return true;
        } catch (e) {
            console.error(`[LayoutBridge] ActivateWindow failed for ${id}: ${e}`);
            return false;
        }
    }
}

export default class LayoutBridgeExtension extends Extension {
    enable() {
        this._service = new LayoutBridgeService();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(DBUS_IFACE, this._service);
        this._dbus.export(Gio.DBus.session, DBUS_PATH);
        this._ownerId = Gio.bus_own_name_on_connection(
            Gio.DBus.session,
            DBUS_NAME,
            Gio.BusNameOwnerFlags.REPLACE,
            null,
            null,
        );
    }

    disable() {
        if (this._ownerId) {
            Gio.bus_unown_name(this._ownerId);
            this._ownerId = null;
        }
        if (this._dbus) {
            this._dbus.unexport();
            this._dbus = null;
        }
        this._service = null;
    }
}
