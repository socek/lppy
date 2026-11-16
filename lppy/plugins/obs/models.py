"""A client of obs-websocket 5 (built into OBS 28 and newer).

Requests: https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md

obs-websocket-py is synchronous, so the daemon sends requests from a thread (`query` and
`request`). Many keys show the same state (the program scene, the recording status, ...), so
`query` keeps each answer for `STATE_TTL` seconds and every key reads the same one; `request`
(an action) forgets them, so the keys show its effect on the next state update.
"""

import tomllib
from asyncio import to_thread
from contextlib import contextmanager
from os.path import expanduser
from threading import Lock
from time import monotonic
from typing import Any

from obswebsocket import obsws
from obswebsocket import requests
from obswebsocket.exceptions import MessageTimeout
from websocket import WebSocketException

from lppy.driver.consts import DEFAULT_CONFIGURATION_PATH

# How long to wait before trying to connect again after OBS did not answer.
RECONNECT_DELAY = 5.0
# How long to wait for the answer to a request; the library waits 60 seconds by default.
CALL_TIMEOUT = 2
STATE_TTL = 0.2


class ObsError(Exception):
    pass


class ObsClient:
    def __init__(self, settings: dict | None = None):
        self._lock = Lock()
        self._connection: obsws | None = None
        self._next_connect_attempt = 0.0
        self._cache: dict[tuple, tuple[float, dict | None]] = {}
        self._logged_failures: set[tuple] = set()
        self.address: tuple[str, int, str] | None = None
        self.last_error = ""
        self.configure(settings or {})

    def configure(self, settings: dict):
        """Use the `[plugins.obs]` settings: host, port and secret (the server password)."""
        try:
            port = int(settings.get("port") or 4455)
        except ValueError:
            print(f"[obs: port {settings.get('port')!r} is not a number, using 4455]")
            port = 4455
        address = (str(settings.get("host") or "localhost"), port, str(settings.get("secret") or ""))
        if address != self.address:
            self.disconnect()
            self.address = address
            self._next_connect_attempt = 0.0

    @property
    def is_connected(self) -> bool:
        return self._connection is not None

    def _connect(self) -> obsws | None:
        if self._connection is not None:
            return self._connection
        if monotonic() < self._next_connect_attempt:
            return None
        assert self.address
        host, port, secret = self.address
        connection = obsws(host, port, secret, timeout=CALL_TIMEOUT)
        try:
            connection.connect()
        except Exception as error:  # OBS not running, wrong password, ...
            self.last_error = str(error) or type(error).__name__
            self._next_connect_attempt = monotonic() + RECONNECT_DELAY
            return None
        self._connection = connection
        self._logged_failures.clear()
        return connection

    def disconnect(self):
        connection, self._connection = self._connection, None
        self._cache.clear()
        if connection is not None:
            try:
                connection.disconnect()
            except Exception:
                pass

    def call(self, name: str, **data) -> dict | None:
        """Send request `name`: its response data (maybe empty), or None when OBS is not
        connected or refused the request (no such scene, ...)."""
        with self._lock:
            connection = self._connect()
            if connection is None:
                return None
            try:
                response = connection.call(getattr(requests, name)(**data))
            except (WebSocketException, OSError, MessageTimeout) as error:
                print(f"[obs: connection lost ({error!r})]")
                self.disconnect()
                return None
        if not response.status:
            # Keys repeat their state requests, so a failure is logged once per connection.
            key = (name, repr(sorted(data.items())))
            if key not in self._logged_failures:
                self._logged_failures.add(key)
                print(f"[obs {name} {data}: failed]")
            return None
        return response.datain

    def call_or_raise(self, name: str, **data) -> dict:
        """`call` for the editor: raises `ObsError` instead of returning None."""
        if self._connect() is None:
            host, port, _ = self.address or ("?", "?", "")
            reason = f": {self.last_error}" if self.last_error else ""
            raise ObsError(f"OBS does not answer on {host}:{port}{reason} (OBS: Tools, WebSocket Server Settings)")
        result = self.call(name, **data)
        if result is None:
            raise ObsError(f"OBS refused {name}")
        return result

    async def query(self, name: str, ttl: float = STATE_TTL, **data) -> dict | None:
        """`call` for state, shared with the other keys for `ttl` seconds."""
        key = (name, tuple(sorted(data.items())))
        cached = self._cache.get(key)
        if cached and cached[0] > monotonic():
            return cached[1]
        result = await to_thread(self.call, name, **data)
        self._cache[key] = (monotonic() + ttl, result)
        return result

    async def value(self, name: str, field: str, **data) -> Any:
        """One field of the answer to `query`."""
        result = await self.query(name, **data)
        return None if result is None else result.get(field)

    async def request(self, name: str, **data) -> dict | None:
        """`call` for actions; the next queries ask OBS again."""
        result = await to_thread(self.call, name, **data)
        self._cache.clear()
        return result

    async def program_scene(self) -> str | None:
        return await self.value("GetCurrentProgramScene", "currentProgramSceneName")

    async def studio_mode(self) -> bool:
        return bool(await self.value("GetStudioModeEnabled", "studioModeEnabled"))


def read_settings() -> dict:
    with open(expanduser(DEFAULT_CONFIGURATION_PATH), "rb") as config_file:
        return tomllib.load(config_file).get("plugins", {}).get("obs", {})


@contextmanager
def editor_client():
    """A connection for the editor (another process than the daemon), closed afterwards."""
    client = ObsClient(read_settings())
    try:
        yield client
    finally:
        client.disconnect()


def format_timecode(timecode: str | None) -> str:
    """"01:02:03.456" -> "1:02:03", "00:12:34.567" -> "12:34"."""
    if not timecode:
        return ""
    hours, minutes, seconds = timecode.split(".")[0].split(":")
    if int(hours):
        return f"{int(hours)}:{minutes}:{seconds}"
    return f"{minutes}:{seconds}"


def format_ms(milliseconds: int | None) -> str:
    seconds = int(milliseconds or 0) // 1000
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    return f"{seconds // 60}:{seconds % 60:02}"


# The connection of the daemon, configured by ObsPlugin.setUp.
obs = ObsClient()
