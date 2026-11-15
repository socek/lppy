from asyncio import create_subprocess_shell
from asyncio import create_task
from asyncio import subprocess
from asyncio import wait_for

from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.graphics import parse_color
from lppy.driver.graphics import to_float

STATE_TIMEOUT = 2


async def run(cmd):
    proc = await create_subprocess_shell(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    stdout, stderr = await proc.communicate()

    if proc.returncode != 0:
        # TODO: make better logging
        print(f"[{cmd!r} exited with {proc.returncode}]")
        if stdout:
            print(f"[stdout]\n{stdout.decode()}")
        if stderr:
            print(f"[stderr]\n{stderr.decode()}")


async def check_state(cmd: str) -> tuple[bool | None, str]:
    """Run a state command: (exit code was 0, first line of its output).

    (None, "") means the command could not run or took longer than `STATE_TIMEOUT`.
    """
    try:
        proc = await create_subprocess_shell(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except OSError as error:
        print(f"[{cmd!r} could not start: {error}]")
        return None, ""
    try:
        stdout, _ = await wait_for(proc.communicate(), timeout=STATE_TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        print(f"[{cmd!r} timeouted]")
        return None, ""
    lines = stdout.decode(errors="replace").strip().splitlines()
    return proc.returncode == 0, lines[0] if lines else ""


STATE_FIELDS = (
    ConfigField(
        "state_cmd",
        "State command",
        optional=True,
        help="Run by the shell to show state: exit code 0 means on; the first line of the "
        "output is shown on keys. E.g. discord-mute is-muted",
    ),
    ConfigField("interval", "State interval", optional=True, help="Seconds between state checks (default 1)"),
    ConfigField("on_color", "Color when on", optional=True, help="Name or #rrggbb (default green)"),
    ConfigField("off_color", "Color when off", optional=True, help="Name or #rrggbb (default black for keys, orange for buttons)"),
)


class StateCommand:
    """Runs the action's `cmd` and shows the result of its optional `state_cmd`."""

    configuration: dict
    default_off_color = "black"

    def setup_state(self):
        self.on: bool | None = None
        self.output = ""
        self._task = None
        if self.configuration.get("state_cmd"):
            self.state_interval = to_float(self.configuration.get("interval"), 1.0)

    async def update_state(self):
        self.on, self.output = await check_state(self.configuration["state_cmd"])

    def state_color(self) -> tuple[int, int, int]:
        if self.on is None and self.configuration.get("state_cmd"):
            return parse_color("#444444")
        if self.on:
            return parse_color(self.configuration.get("on_color") or "green")
        return parse_color(self.configuration.get("off_color") or self.default_off_color)

    def start_command(self):
        """Start `cmd` without waiting for it (it may run for long, e.g. start an application).

        The state is checked again once the command ends, to show what it changed.
        """
        if self._task and not self._task.done():
            return
        self._task = create_task(run(self.configuration["cmd"]))
        self._task.add_done_callback(lambda _: self.invalidate_state())


class ExecSK(StateCommand, ScreenKey):
    config_fields = (ConfigField("cmd", "Command", help="Run by the shell when the key is touched"),) + STATE_FIELDS

    def setUp(self, page, name, configuration):
        super().setUp(page, name, configuration)
        self.setup_state()

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if config["background"] == "black":  # not highlighted by a touch
            config["background"] = self.state_color()
        if self.output:
            config["text"] = self.output[:12]
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        self.start_command()


class ExecButton(StateCommand, Button):
    config_fields = (ConfigField("cmd", "Command", help="Run by the shell when the button is pressed"),) + STATE_FIELDS
    default_off_color = "#ff6600"

    def setUp(self, page, name, configuration):
        super().setUp(page, name, configuration)
        self.setup_state()

    def get_color(self):
        return list(self.state_color())

    async def press(self):
        self.start_command()

    async def unpress(self):
        pass
