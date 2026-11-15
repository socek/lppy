"""Hyprland IPC: commands on `.socket.sock`, events on `.socket2.sock`."""

import json
from asyncio import open_unix_connection
from asyncio import wait_for
from glob import glob
from os import environ
from os import getuid
from os.path import exists
from os.path import getmtime
from os.path import join

TIMEOUT = 1


def instance_dir() -> str | None:
    """The directory of the running Hyprland instance.

    lppy may run as a systemd user service without HYPRLAND_INSTANCE_SIGNATURE, so the newest
    instance is taken then.
    """
    runtime = environ.get("XDG_RUNTIME_DIR", f"/run/user/{getuid()}")
    signature = environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if signature and exists(join(runtime, "hypr", signature, ".socket.sock")):
        return join(runtime, "hypr", signature)
    candidates = [path[: -len("/.socket.sock")] for path in glob(join(runtime, "hypr", "*", ".socket.sock"))]
    return max(candidates, key=getmtime) if candidates else None


async def request(command: str) -> str | None:
    """Send a command (as for hyprctl, e.g. "j/activeworkspace") and return the answer."""
    directory = instance_dir()
    if directory is None:
        return None
    try:
        reader, writer = await wait_for(open_unix_connection(join(directory, ".socket.sock")), TIMEOUT)
    except (OSError, TimeoutError):
        return None
    try:
        writer.write(command.encode())
        await writer.drain()
        return (await wait_for(reader.read(), TIMEOUT)).decode(errors="replace")
    except (OSError, TimeoutError):
        return None
    finally:
        writer.close()


async def request_json(command: str):
    answer = await request(f"j/{command}")
    if not answer:
        return None
    try:
        return json.loads(answer)
    except json.JSONDecodeError:
        return None


def lua_string(value: str) -> str:
    return json.dumps(value)  # a JSON string is also a valid Lua string literal


async def focus_workspace(workspace: str) -> bool:
    """Switch to `workspace` ("3", "name:web", ...).

    Hyprland with the Lua configuration takes Lua in `dispatch`; older versions take the
    dispatcher syntax, which is tried when the Lua form is not understood.
    """
    answer = await request(f"dispatch hl.dsp.focus({{ workspace = {lua_string(workspace)} }})")
    if answer is not None and answer.strip() == "ok":
        return True
    answer = await request(f"dispatch workspace {workspace}")
    return answer is not None and answer.strip() == "ok"


async def open_events():
    """(reader, writer) of the event socket; each line is "event>>data". OSError if not running."""
    directory = instance_dir()
    if directory is None:
        raise OSError("Hyprland is not running")
    return await wait_for(open_unix_connection(join(directory, ".socket2.sock")), TIMEOUT)


def parse_event(line: bytes) -> tuple[str, str]:
    event, _, data = line.decode(errors="replace").rstrip("\n").partition(">>")
    return event, data
