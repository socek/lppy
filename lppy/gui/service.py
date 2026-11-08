"""State and control of the lppy systemd user service, through systemd's D-Bus API."""

from datetime import datetime

from gi.repository import Gio
from gi.repository import GLib
from gi.repository import GObject

SYSTEMD = "org.freedesktop.systemd1"
MANAGER_PATH = "/org/freedesktop/systemd1"
MANAGER = "org.freedesktop.systemd1.Manager"
UNIT = "org.freedesktop.systemd1.Unit"
PROPERTIES = "org.freedesktop.DBus.Properties"
POLL_SECONDS = 3


class ServiceMonitor(GObject.Object):
    """Follows the state of one user unit and starts, stops or restarts it.

    Emits "changed" whenever the state may have changed. `state` is systemd's ActiveState
    ("active", "inactive", "failed", "activating", "deactivating", "reloading"), or
    "not-found" / "unknown" when the unit or systemd cannot be reached.
    """

    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, unit_name: str):
        super().__init__()
        self.unit_name = unit_name
        self.state = "unknown"
        self.sub_state = ""
        self.active_since: datetime | None = None
        self.loaded = False  # the first state is known
        self._bus = None
        self._unit_path = None
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as error:
            self.state = "unknown"
            self.sub_state = str(error)
            return
        self._call(MANAGER_PATH, MANAGER, "Subscribe", None, None)
        self._call(
            MANAGER_PATH,
            MANAGER,
            "LoadUnit",
            GLib.Variant("(s)", (unit_name,)),
            self._on_unit_loaded,
        )
        self._bus.signal_subscribe(
            SYSTEMD, PROPERTIES, "PropertiesChanged", None, UNIT,
            Gio.DBusSignalFlags.NONE, self._on_properties_changed,
        )
        GLib.timeout_add_seconds(POLL_SECONDS, self._poll)

    # state

    @property
    def running(self) -> bool:
        return self.state in ("active", "activating", "reloading")

    @property
    def available(self) -> bool:
        return self._unit_path is not None and self.state not in ("not-found", "unknown")

    def describe(self) -> str:
        if self.state == "active":
            since = f" since {self.active_since:%H:%M}" if self.active_since else ""
            return f"Running{since}"
        return {
            "inactive": "Stopped",
            "failed": "Failed",
            "activating": "Starting…",
            "deactivating": "Stopping…",
            "reloading": "Reloading…",
            "not-found": f"{self.unit_name} not installed",
        }.get(self.state, "Status unknown")

    # control

    def start(self):
        self._job("StartUnit")

    def stop(self):
        self._job("StopUnit")

    def restart(self):
        self._job("RestartUnit")

    def _job(self, method: str):
        if self._bus is None:
            self.emit("error", "the session bus is not available")
            return
        self._call(
            MANAGER_PATH,
            MANAGER,
            method,
            GLib.Variant("(ss)", (self.unit_name, "replace")),
            lambda _result: self.refresh(),
        )

    # D-Bus plumbing

    def _call(self, path, interface, method, parameters, on_result):
        def done(bus, result):
            try:
                value = bus.call_finish(result)
            except GLib.Error as error:
                message = error.message
                if method == "LoadUnit" or "not found" in message.lower():
                    self.state = "not-found"
                    self.loaded = True
                    self.emit("changed")
                if method != "Subscribe":  # already subscribed is fine
                    self.emit("error", f"{method}: {message}")
                return
            if on_result:
                on_result(value)

        self._bus.call(
            SYSTEMD, path, interface, method, parameters, None,
            Gio.DBusCallFlags.NONE, -1, None, done,
        )

    def _on_unit_loaded(self, result):
        self._unit_path = result.unpack()[0]
        self.refresh()

    def _on_properties_changed(self, _bus, _sender, path, *_):
        if path == self._unit_path:
            self.refresh()

    def _poll(self):
        self.refresh()
        return True

    def refresh(self):
        if self._unit_path is None:
            return
        self._call(
            self._unit_path, PROPERTIES, "GetAll", GLib.Variant("(s)", (UNIT,)), self._on_properties
        )

    def _on_properties(self, result):
        properties = result.unpack()[0]
        if properties.get("LoadState") == "not-found":
            state = "not-found"
        else:
            state = properties.get("ActiveState", "unknown")
        sub_state = properties.get("SubState", "")
        since_usec = properties.get("ActiveEnterTimestamp", 0)
        since = datetime.fromtimestamp(since_usec / 1_000_000) if since_usec else None
        changed = (state, sub_state, since) != (self.state, self.sub_state, self.active_since)
        first = not self.loaded
        self.state, self.sub_state, self.active_since = state, sub_state, since
        self.loaded = True
        if changed or first:
            self.emit("changed")
