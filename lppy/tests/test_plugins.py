import asyncio

from PIL import Image

from lppy.driver.graphics import draw_label
from lppy.driver.graphics import draw_sparkline
from lppy.driver.graphics import find_icon
from lppy.driver.graphics import parse_color
from lppy.driver.graphics import to_float
from lppy.plugins.discord.keys import state_name
from lppy.plugins.homeassistant.api import connection_settings
from lppy.plugins.hyprland.plugin import HyprlandPlugin
from lppy.plugins.hyprland.plugin import HyprlandState
from lppy.plugins.hyprland.plugin import workspace_name
from lppy.plugins.runscript.keys import check_state
from lppy.plugins.spotify.now_playing import format_time
from lppy.plugins.sysmon import sensors
from lppy.tests.helpers import FakeApplication


class TestGraphics:
    def test_parse_color(self):
        assert parse_color("#ff0000") == (255, 0, 0)
        assert parse_color("green") == (0, 128, 0)
        assert parse_color([1, 2, 3]) == (1, 2, 3)
        assert parse_color("not a color", default="white") == (255, 255, 255)

    def test_to_float(self):
        assert to_float("2.5", 1) == 2.5
        assert to_float("", 1) == 1
        assert to_float(None, 3) == 3

    def test_label_with_missing_icon_still_draws_text(self):
        image = Image.new("RGB", (84, 84), "black")
        draw_label(image, "Hi", icon="no-such-icon-anywhere")
        assert image.getbbox() is not None

    def test_icon_from_file_path(self, tmp_path):
        path = tmp_path / "dot.png"
        Image.new("RGBA", (8, 8), "red").save(path)
        assert find_icon(str(path)) == str(path)
        image = Image.new("RGB", (84, 84), "black")
        draw_label(image, "", icon=str(path))
        assert image.getpixel((42, 42)) == (255, 0, 0)

    def test_sparkline_draws_inside_its_box(self):
        image = Image.new("RGB", (40, 40), "black")
        draw_sparkline(image, [0, 50, 100], (0, 20, 39, 39))
        assert image.getbbox()[1] >= 20


class TestHyprland:
    def setup_method(self):
        HyprlandState.window_class = None

    def make(self, rules):
        class Device:
            current_page = "1"
            pages = {"1": None, "2": None}

            async def refresh_button_color(self):
                pass

        app = FakeApplication()
        app.devices = {"deck": Device()}
        plugin = HyprlandPlugin()
        plugin.setUp(app, {"plugins": {"hyprland": {"auto_pages": rules}}})
        return plugin, app.devices["deck"]

    def focus(self, plugin, window_class):
        HyprlandState.window_class = window_class
        asyncio.run(plugin.follow_focus())

    def test_switches_to_the_page_and_back(self):
        plugin, device = self.make({r"com\.obsproject\..*": "2"})
        self.focus(plugin, "com.obsproject.Studio")
        assert device.current_page == "2"
        self.focus(plugin, "kitty")
        assert device.current_page == "1"

    def test_page_changed_by_hand_is_left_alone(self):
        plugin, device = self.make({"obs": "2"})
        self.focus(plugin, "obs")
        device.current_page = "1"  # pressed a page button
        self.focus(plugin, "kitty")
        assert device.current_page == "1"
        self.focus(plugin, "obs")
        assert device.current_page == "2"

    def test_missing_page_is_ignored(self):
        plugin, device = self.make({"steam": "9"})
        self.focus(plugin, "steam")
        assert device.current_page == "1"

    def test_events(self):
        assert HyprlandState.apply("workspacev2", "3,web") is False
        assert HyprlandState.workspace == "web"
        assert HyprlandState.apply("activewindow", "firefox,Some, title") is True
        assert HyprlandState.window_class == "firefox"
        assert HyprlandState.apply("activewindow", "firefox,Other") is False

    def test_workspace_name(self):
        assert workspace_name("name:web") == "web"
        assert workspace_name("3") == "3"


class TestRunscript:
    def test_state_from_exit_code_and_output(self):
        assert asyncio.run(check_state("echo hello; echo more")) == (True, "hello")
        assert asyncio.run(check_state("exit 1")) == (False, "")


class TestSysmon:
    def test_cpu_load_from_two_samples(self, monkeypatch):
        samples = iter(["cpu 100 0 0 900 0 0 0 0 0 0", "cpu 150 0 0 950 0 0 0 0 0 0"])
        monkeypatch.setattr(sensors, "read", lambda path: next(samples))
        cpu = sensors.Cpu()
        assert asyncio.run(cpu.read_value()) is None  # needs a previous sample
        assert asyncio.run(cpu.read_value()) == 50.0

    def test_memory(self, monkeypatch):
        monkeypatch.setattr(sensors, "read", lambda path: "MemTotal: 1000 kB\nMemAvailable: 250 kB")
        assert asyncio.run(sensors.Memory().read_value()) == 75.0


class TestSmallHelpers:
    def test_discord_state_name(self):
        assert state_name(None) == "offline"
        assert state_name({"mute": True, "deaf": True}) == "deafened"
        assert state_name({"mute": True, "deaf": False}) == "muted"
        assert state_name({"mute": False, "deaf": False}) == "live"

    def test_home_assistant_settings_and_legacy_token(self):
        config = {"plugins": {"homeassistant": {"url": "http://ha/"}, "rest": {"homeassistant": {"auth_token": "t"}}}}
        assert connection_settings(config) == ("http://ha", "t")
        assert connection_settings({}) == (None, None)

    def test_format_time(self):
        assert format_time(61_000_000) == "1:01"


def test_disabled_plugins_are_not_loaded(monkeypatch):
    from lppy.daemon import app as app_module
    from lppy.driver.plugin import plugin_enabled

    assert plugin_enabled({}, "obs")
    assert not plugin_enabled({"plugins": {"obs": {"enabled": False}}}, "obs")
    application = app_module.Application()
    monkeypatch.setattr(application.configuration, "read", lambda path: {"plugins": {"obs": {"enabled": False}}})
    application.refresh()
    assert "obs" not in application.plugins and "discord" in application.plugins


def test_connection_checks_report_the_reason():
    import pytest

    from lppy.plugins.homeassistant.plugin import HomeAssistantPlugin
    from lppy.plugins.obs.plugin import ObsPlugin
    from lppy.plugins.pages.plugin import PagePlugin

    assert ObsPlugin.can_check_connection() and not PagePlugin.can_check_connection()
    with pytest.raises(Exception, match="set url and token"):
        HomeAssistantPlugin.check_connection({})
    with pytest.raises(Exception, match="does not answer on localhost:1"):
        ObsPlugin.check_connection({"plugins": {"obs": {"port": 1}}})
