"""Test doubles: a device whose serial writer records the frames it would send."""

import asyncio

from lppy.driver.devices import LoupeDeckLive
from lppy.driver.page import Page


class RecordingWriter:
    def __init__(self):
        self.data = bytearray()

    def write(self, data):
        self.data.extend(data)

    async def drain(self):
        pass


class FakePlugin:
    """A plugin offering the given resolver classes."""

    def __init__(self, name, resolvers):
        self.name = name
        self.resolvers = resolvers
        self.settings = {}

    def get_action_resolvers(self):
        return self.resolvers


class FakeApplication:
    def __init__(self, *plugins):
        self.plugins = {plugin.name: plugin for plugin in plugins}
        self.devices = {}
        self.running = True


def make_device(pages: dict, plugins=(), **configuration) -> LoupeDeckLive:
    """A LoupeDeckLive with `pages` ({"1": {slot: resolver configuration}}) and a recording writer."""
    device = LoupeDeckLive()
    config = {"pages": {name: {"action_resolvers": slots} for name, slots in pages.items()}, **configuration}
    device.setUp(FakeApplication(*plugins), config, "/dev/null")
    device.writer = RecordingWriter()  # type: ignore[assignment]
    return device


def frames(data: bytes) -> list[tuple[int, bytes]]:
    """(command, payload) of every frame sent, from the bytes the writer got."""
    result = []
    index = 0
    while index < len(data):
        assert data[index] == 0x82
        if data[index + 1] == 0xFF:
            length = int.from_bytes(data[index + 6 : index + 10], "big")
            index += 14
        else:
            length = data[index + 1] - 0x80
            index += 6
        message = data[index : index + length]
        result.append((message[1], bytes(message[3:])))
        index += length
    return result


def run(coroutine):
    return asyncio.run(coroutine)


__all__ = ["Page", "RecordingWriter", "FakePlugin", "FakeApplication", "make_device", "frames", "run"]
