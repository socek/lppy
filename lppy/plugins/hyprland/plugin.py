import re
from asyncio import sleep
from asyncio import wait_for

from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.driver.plugin import LDPlugin
from lppy.plugins.hyprland import ipc


class HyprlandState:
    """What Hyprland shows now, kept up to date by the plugin task from Hyprland events."""

    workspace: str | None = None
    window_class: str | None = None
    connected = False

    @classmethod
    async def fetch(cls):
        workspace = await ipc.request_json("activeworkspace")
        window = await ipc.request_json("activewindow")
        cls.connected = workspace is not None
        cls.workspace = workspace.get("name") if isinstance(workspace, dict) else None
        cls.window_class = window.get("class") if isinstance(window, dict) else None

    @classmethod
    def apply(cls, event: str, data: str) -> bool:
        """Update from an event; True when the focused window class changed."""
        if event == "workspace":
            cls.workspace = data
        elif event == "workspacev2":
            cls.workspace = data.partition(",")[2]
        elif event == "focusedmon":
            cls.workspace = data.partition(",")[2]
        elif event == "activewindow":
            window_class = data.partition(",")[0] or None
            changed = window_class != cls.window_class
            cls.window_class = window_class
            return changed
        return False


def workspace_name(selector: str) -> str:
    """The name Hyprland reports for a workspace selector ("name:web" -> "web")."""
    return selector[len("name:"):] if selector.startswith("name:") else selector


def suggest_workspaces(values) -> list[Suggestion]:
    import json
    import socket

    directory = ipc.instance_dir()
    if directory is None:
        raise RuntimeError("Hyprland is not running")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        sock.connect(f"{directory}/.socket.sock")
        sock.sendall(b"j/workspaces")
        data = b"".join(iter(lambda: sock.recv(65536), b""))
    suggestions = []
    for workspace in json.loads(data):
        name = workspace.get("name", "")
        if not name or name.startswith("special:"):
            continue
        selector = name if name.isdigit() else f"name:{name}"
        suggestions.append(Suggestion(selector, f"{workspace.get('windows', 0)} windows"))
    return suggestions


class WorkspaceSK(ScreenKey):
    """Switches to a workspace; shows it highlighted while it is the active one."""

    state_interval = 0.5
    config_fields = (
        ConfigField(
            "workspace",
            "Workspace",
            help='Number or name:<name>, as in Hyprland, e.g. 3 or name:web',
            suggestions=suggest_workspaces,
        ),
    )

    async def update_state(self):
        if not HyprlandState.connected:
            await HyprlandState.fetch()  # the plugin task is not running (yet)

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        assert self.configuration
        if config["background"] != "black":
            return config
        if not HyprlandState.connected:
            config["background"] = "#444444"
        elif HyprlandState.workspace == workspace_name(str(self.configuration.get("workspace", ""))):
            config["background"] = "#1e5aa8"
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        assert self.configuration
        workspace = str(self.configuration.get("workspace", ""))
        if workspace and await ipc.focus_workspace(workspace):
            HyprlandState.workspace = workspace_name(workspace)


class HyprlandPlugin(LDPlugin):
    """Workspace keys, and pages that follow the focused application.

    `[plugins.hyprland.auto_pages]` maps a window class (a regular expression matching the
    whole class) to a page, e.g. `"com.obsproject.Studio" = "2"`. When a window of such class
    gets focus, every device shows that page; when focus moves to a window that has no page,
    the device goes back to the page it showed before, unless the page was changed by hand
    in between.
    """

    name = "hyprland"

    def __init__(self):
        super().__init__()
        self._previous_pages: dict[str, str] = {}  # device name -> page before an automatic switch
        self._auto_pages: dict[str, str] = {}  # device name -> page switched to automatically

    def get_action_resolvers(self):
        return {"workspace": WorkspaceSK}

    @property
    def rules(self) -> list[tuple[re.Pattern, str]]:
        rules = []
        for pattern, page in (self.settings.get("auto_pages") or {}).items():
            try:
                rules.append((re.compile(pattern), str(page)))
            except re.error as error:
                print(f"[hyprland: bad auto_pages pattern {pattern!r}: {error}]")
        return rules

    def page_for(self, window_class: str | None) -> str | None:
        if not window_class:
            return None
        for pattern, page in self.rules:
            if pattern.fullmatch(window_class):
                return page
        return None

    async def follow_focus(self):
        page = self.page_for(HyprlandState.window_class)
        for name, device in list(self.app.devices.items()):
            auto_page = self._auto_pages.get(name)
            if auto_page is not None and device.current_page != auto_page:
                # The page was changed by hand: stop managing it.
                self._auto_pages.pop(name, None)
                self._previous_pages.pop(name, None)
                auto_page = None
            if page is not None and page in device.pages:
                if device.current_page == page:
                    continue
                if auto_page is None:
                    self._previous_pages[name] = device.current_page
                self._auto_pages[name] = page
                await self.show_page(device, page)
            elif auto_page is not None:
                previous = self._previous_pages.pop(name, None)
                self._auto_pages.pop(name, None)
                if previous in device.pages:
                    await self.show_page(device, previous)

    async def show_page(self, device, page: str):
        device.current_page = page
        try:
            await device.refresh_button_color()
        except Exception as error:
            print(f"[hyprland: could not show page {page}: {error!r}]")

    async def run(self):
        while self.app.running:
            try:
                reader, writer = await ipc.open_events()
            except (OSError, TimeoutError):
                HyprlandState.connected = False
                await sleep(2)
                continue
            await HyprlandState.fetch()
            if self.rules:
                await self.follow_focus()
            try:
                while self.app.running:
                    try:
                        line = await wait_for(reader.readline(), timeout=1)
                    except TimeoutError:
                        continue
                    if not line:
                        break
                    event, data = ipc.parse_event(line)
                    if HyprlandState.apply(event, data) and self.rules:
                        await self.follow_focus()
            finally:
                writer.close()
                HyprlandState.connected = False
