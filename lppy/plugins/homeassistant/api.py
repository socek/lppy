"""A small client of the Home Assistant REST API (https://developers.home-assistant.io/docs/api/rest)."""

import json
import tomllib
from asyncio import to_thread
from os.path import expanduser
from time import monotonic
from urllib.error import HTTPError
from urllib.error import URLError
from urllib.request import Request
from urllib.request import urlopen

from lppy.driver.consts import DEFAULT_CONFIGURATION_PATH

TIMEOUT = 3
# All Home Assistant actions share one list of states, fetched at most this often.
STATES_TTL = 1.0


class HomeAssistantError(Exception):
    pass


def connection_settings(configuration: dict) -> tuple[str | None, str | None]:
    """(url, token) from `[plugins.homeassistant]`; the token may also be in the older
    `[plugins.rest.homeassistant] auth_token`."""
    plugins = configuration.get("plugins", {})
    settings = plugins.get("homeassistant", {})
    legacy = plugins.get("rest", {}).get("homeassistant", {})
    url = settings.get("url") or legacy.get("url")
    token = settings.get("token") or legacy.get("auth_token")
    return (url.rstrip("/") if url else None), token


def read_connection_settings() -> tuple[str | None, str | None]:
    """The settings from the configuration file, for the editor."""
    with open(expanduser(DEFAULT_CONFIGURATION_PATH), "rb") as config_file:
        return connection_settings(tomllib.load(config_file))


class HomeAssistant:
    def __init__(self, url: str | None, token: str | None):
        self.url = url
        self.token = token
        self._states: dict[str, dict] = {}
        self._states_until = 0.0
        self.available = False

    def _call(self, method: str, path: str, body: dict | None = None):
        if not self.url or not self.token:
            raise HomeAssistantError("set url and token in [plugins.homeassistant]")
        request = Request(
            self.url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=TIMEOUT) as response:
                return json.loads(response.read() or b"null")
        except HTTPError as error:
            raise HomeAssistantError(f"{method} {path}: HTTP {error.code}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise HomeAssistantError(f"{self.url} is not reachable: {error}") from error

    def get_states_now(self) -> list[dict]:
        return self._call("GET", "/api/states")

    async def states(self) -> dict[str, dict]:
        """entity_id -> state object; empty when Home Assistant cannot be reached."""
        if monotonic() < self._states_until:
            return self._states
        self._states_until = monotonic() + STATES_TTL
        try:
            states = await to_thread(self.get_states_now)
        except HomeAssistantError as error:
            if self.available:
                print(f"[homeassistant: {error}]")
            self.available = False
            self._states = {}
            return self._states
        self.available = True
        self._states = {state["entity_id"]: state for state in states}
        return self._states

    async def state(self, entity_id: str) -> dict | None:
        return (await self.states()).get(entity_id)

    async def call_service(self, domain: str, service: str, **data):
        try:
            await to_thread(self._call, "POST", f"/api/services/{domain}/{service}", data)
        except HomeAssistantError as error:
            print(f"[homeassistant: {error}]")
        self._states_until = 0.0  # show the result on the next update
