from asyncio import Task
from asyncio import create_task
from asyncio import sleep

# Events that start and end a press, for touch keys and for buttons and knobs.
DOWN_EVENTS = {"touch": "touch_end", "press": "unpress"}
UP_EVENTS = {up: down for down, up in DOWN_EVENTS.items()}
GESTURES = ("hold", "double_tap")
HOLD_TIME = 0.5
DOUBLE_TAP_TIME = 0.3


class Gesture:
    """Tells a tap from a hold and a double tap on one control.

    It is used only for controls that have a `hold` or `double_tap` action, so the others react
    at once. A tap runs the main action when the press ends, or, when a double tap is
    configured, after `DOUBLE_TAP_TIME` without a second tap. A hold runs as soon as the
    control is held for `HOLD_TIME`.
    """

    def __init__(self, page: "Page", key: str, hold=None, double_tap=None):
        self.page = page
        self.key = key
        self.hold = hold
        self.double_tap = double_tap
        self.down_event: str | None = None
        self.payload: tuple = ()
        self.held = False
        self._hold_task: Task | None = None
        self._tap_task: Task | None = None

    @property
    def main(self):
        return self.page.action_resolvers.get(self.key)

    async def down(self, event: str, payload: tuple):
        if self.down_event is not None:
            return  # the device repeats touch events while the finger moves
        self.down_event = event
        self.payload = payload
        self.held = False
        if self.hold is not None:
            self._hold_task = create_task(self._wait_for_hold(event, payload))

    async def up(self, event: str, payload: tuple):
        if self.down_event is None:
            return
        down_event = self.down_event
        self.down_event = None
        if self._hold_task:
            self._hold_task.cancel()
            self._hold_task = None
        if self.held:
            return
        if self.double_tap is None:
            await self.page.run(self.main, down_event, self.payload)
        elif self._tap_task and not self._tap_task.done():
            self._tap_task.cancel()
            self._tap_task = None
            await self.page.run(self.double_tap, down_event, self.payload)
        else:
            self._tap_task = create_task(self._wait_for_second_tap(down_event, self.payload))

    async def _wait_for_hold(self, event: str, payload: tuple):
        await sleep(HOLD_TIME)
        self.held = True
        await self.page.run(self.hold, event, payload)

    async def _wait_for_second_tap(self, event: str, payload: tuple):
        await sleep(DOUBLE_TAP_TIME)
        await self.page.run(self.main, event, payload)


class Page:
    def __init__(self):
        self.device = None
        self.configuration = None
        self.action_resolvers = {}
        self.gestures: dict[str, Gesture] = {}

    def setUp(self, device, configuration):
        self.device = device
        self.configuration = configuration
        configs = configuration.get("action_resolvers", {})
        for key, action_resolver_configuration in configs.items():
            resolver = self._create_resolver(key, action_resolver_configuration)
            if resolver is None:
                continue
            self.action_resolvers[key] = resolver
            extra = {}
            for gesture in GESTURES:
                if isinstance(action_resolver_configuration.get(gesture), dict):
                    gesture_resolver = self._create_resolver(key, action_resolver_configuration[gesture])
                    if gesture_resolver is not None:
                        extra[gesture] = gesture_resolver
            if extra:
                self.gestures[key] = Gesture(self, key, **extra)

    def _create_resolver(self, key: str, configuration: dict):
        """The resolver for `configuration`, or None when its plugin is disabled or unknown."""
        plugin = self.device.application.plugins.get(configuration.get("plugin"))
        resolver_class = plugin.get_action_resolvers().get(configuration.get("type")) if plugin else None
        if resolver_class is None:
            print(f"[{key}: {configuration.get('plugin')} / {configuration.get('type')} is not available, skipped]")
            return None
        resolver = resolver_class()
        resolver.plugin = plugin
        resolver.setUp(self, key, {"name": "", **configuration})
        return resolver

    def get_action_resolver(self, name: str):
        return self.action_resolvers.get(name)

    def get_all_resolvers(self):
        """The resolvers of the controls and of their gestures."""
        yield from self.action_resolvers.values()
        for gesture in self.gestures.values():
            yield from (resolver for resolver in (gesture.hold, gesture.double_tap) if resolver)

    def get_all_graphic_resolvers(self):
        for value in self.action_resolvers.values():
            if value.can_be_painted:
                yield value

    async def handle_command(self, key, action, *payload):
        for ar_key, value in self.action_resolvers.items():
            if ar_key == key:
                continue
            await value.reset()

        if action == "touch" and key in self.action_resolvers and self.device:
            await self.device.vibrate()

        gesture = self.gestures.get(key)
        if gesture and action in DOWN_EVENTS:
            return await gesture.down(action, payload)
        if gesture and action in UP_EVENTS:
            return await gesture.up(action, payload)

        resolver = self.action_resolvers.get(key)
        if not resolver:
            return
        return await self.call(resolver, action, payload)

    async def call(self, resolver, action: str, payload: tuple):
        result = await getattr(resolver, action)(*payload)
        resolver.invalidate_state()  # show the effect of the action without waiting
        return result

    async def run(self, resolver, down_event: str, payload: tuple):
        """A whole press of `resolver`, its down and then its up event, for gestures."""
        if resolver is None:
            return
        # A gesture may run an action of another kind, e.g. a key's hold runs a button action.
        if not hasattr(resolver, down_event):
            down_event = next((event for event in DOWN_EVENTS if hasattr(resolver, event)), None)
            if down_event is None:
                return
            payload = (0, 0) if down_event == "touch" else ()
        for event in (down_event, DOWN_EVENTS[down_event]):
            if hasattr(resolver, event):
                await self.call(resolver, event, payload)
