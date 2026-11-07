from asyncio import create_subprocess_exec
from asyncio import subprocess
from asyncio import wait_for
from time import monotonic

from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey

PLAYERCTL = "/usr/bin/playerctl"
TIMEOUT = 1
# All keys of one player share its status, so it is fetched once per this many seconds.
STATUS_TTL = 0.4

_status_cache: dict[str | None, tuple[float, str | None]] = {}


async def run(cmd: list[str], report_errors: bool = True) -> str | None:
    try:
        proc = await create_subprocess_exec(
            *cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
    except OSError as error:
        print(f"[{cmd!r} could not start: {error}]")
        return None
    try:
        output, _ = await wait_for(proc.communicate(), timeout=TIMEOUT)
    except TimeoutError:
        # TODO: make better logging
        proc.kill()
        await proc.wait()
        print(f"[{cmd!r} timeouted]")
        return None
    if proc.returncode != 0:
        if report_errors:
            print(f"[{cmd!r} failed]")
        return None
    return output.decode().strip()


async def command(command: str, player: str | None = None, report_errors: bool = True):
    cmd = [PLAYERCTL]
    if player:
        cmd += ["-p", player]
    cmd.append(command)
    return await run(cmd, report_errors)


async def get_status(player: str | None) -> str | None:
    now = monotonic()
    cached = _status_cache.get(player)
    if cached and cached[0] > now:
        return cached[1]
    # "status" fails while no player is running, which is not worth a log line every frame.
    status = await command("status", player, report_errors=False)
    _status_cache[player] = (now + STATUS_TTL, status)
    return status


class PlayerctlSK(ScreenKey):
    state_interval = 0.5
    config_fields = (
        ConfigField(
            "player", "Player", optional=True, help="Name for playerctl -p; empty means any player"
        ),
    )
    playerctl_command: str

    def __init__(self):
        super().__init__()
        self.status: str | None = None

    @property
    def player(self) -> str | None:
        assert self.configuration
        return self.configuration.get("player")

    async def update_state(self):
        self.status = await get_status(self.player)

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        known = self.status in ["Playing", "Stopped", "Paused"]
        config["background"] = "black" if known else "grey"
        return config

    async def touch(self, x_axis: int, y_axis: int):
        await super().touch(x_axis, y_axis)
        await command(self.playerctl_command, self.player)
        _status_cache.pop(self.player, None)


class PlayPauseSK(PlayerctlSK):
    playerctl_command = "play-pause"

    def get_paint_configuration(self):
        config = super().get_paint_configuration()
        if self.status == "Playing":
            config["background"] = "green"
        return config


class PreviousSK(PlayerctlSK):
    playerctl_command = "previous"


class NextSK(PlayerctlSK):
    playerctl_command = "next"
