"""Configuration file editing for the lppy GUI, independent of GTK.

The file is edited with tomlkit, so comments and the layout of the parts that are not changed
stay as they were.
"""

import os
import tomllib
from dataclasses import dataclass
from importlib import import_module
from os.path import dirname
from os.path import expanduser
from pkgutil import iter_modules
from shutil import copy2

import tomlkit
from tomlkit.items import Table

from lppy import plugins
from lppy.driver.action_resolvers import Button
from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import GraphicActionResolver
from lppy.driver.action_resolvers import Knob
from lppy.driver.consts import DEFAULT_CONFIGURATION_PATH
from lppy.driver.devices import VIBRATIONS
from lppy.driver.devices import LoupeDeckLive
from lppy.driver.page import GESTURES
from lppy.driver.plugin import LDPlugin

KEYS = [f"key{number}" for number in range(1, 13)]
LEFT_KNOBS = ["knob1", "knob2", "knob3"]
RIGHT_KNOBS = ["knob4", "knob5", "knob6"]
BUTTONS = [LoupeDeckLive.button_indexes[index] for index in range(7, 15)]
RESERVED_KEYS = ("name", "plugin", "type")
GESTURE_LABELS = {"hold": "Hold", "double_tap": "Double tap"}
VIBRATION_CHOICES = ("off",) + tuple(VIBRATIONS)
SERVICE = "lppy.service"


def slot_kind(slot: str) -> str:
    if slot.startswith("knob"):
        return "knob"
    if slot.startswith("key"):
        return "key"
    return "button"


@dataclass(frozen=True)
class ActionType:
    plugin: str
    type: str
    resolver: type
    kind: str  # "key", "knob" or "button"

    @property
    def label(self) -> str:
        return f"{self.plugin} / {self.type}"

    @property
    def fields(self) -> tuple[ConfigField, ...]:
        """The settings of the action, then those every action of its kind has (the icon)."""
        own = getattr(self.resolver, "config_fields", ())
        common = getattr(self.resolver, "common_config_fields", ())
        own_keys = {field.key for field in own}
        return tuple(own) + tuple(field for field in common if field.key not in own_keys)


    @property
    def own_fields(self) -> tuple[ConfigField, ...]:
        """The settings of the action alone, without those of its kind (for gestures)."""
        return tuple(getattr(self.resolver, "config_fields", ()))


@dataclass(frozen=True)
class PluginSettings:
    name: str
    fields: tuple[ConfigField, ...]


def resolver_kind(resolver: type) -> str | None:
    if issubclass(resolver, Knob):
        return "knob"
    if issubclass(resolver, GraphicActionResolver):
        return "key"
    if issubclass(resolver, Button):
        return "button"
    return None


def gesture_types(action_types: list[ActionType]) -> list[ActionType]:
    """Actions a hold or a double tap can run: those started by a touch or a press."""
    return [action_type for action_type in action_types if action_type.kind in ("key", "button")]


def iter_plugin_classes():
    """(module name, plugin class) of every plugin, or (module name, error) when it fails."""
    for _, module_name, _ in iter_modules([dirname(plugins.__file__)]):
        try:
            module = import_module(f"lppy.plugins.{module_name}.plugin")
        except ModuleNotFoundError:
            continue
        except Exception as error:  # a plugin that cannot connect to its service, ...
            yield module_name, error
            continue
        for obj in vars(module).values():
            if isinstance(obj, type) and issubclass(obj, LDPlugin) and obj is not LDPlugin:
                yield module_name, obj


def discover_plugin_settings() -> list[PluginSettings]:
    """Settings that plugins declare for `[plugins.<name>]`."""
    result = []
    for _, plugin in iter_plugin_classes():
        if isinstance(plugin, type) and getattr(plugin, "settings_fields", ()):
            result.append(PluginSettings(plugin.name, tuple(plugin.settings_fields)))
    return sorted(result, key=lambda settings: settings.name)


def discover_action_types() -> tuple[list[ActionType], list[str]]:
    """Action types of all plugins, and the plugins that failed to load."""
    types = []
    errors = []
    for module_name, plugin_class in iter_plugin_classes():
        if isinstance(plugin_class, Exception):
            errors.append(f"{module_name}: {plugin_class}")
            continue
        plugin = plugin_class()
        for type_name, resolver in plugin.get_action_resolvers().items():
            kind = resolver_kind(resolver)
            if kind:
                types.append(ActionType(plugin.name, type_name, resolver, kind))
    types.sort(key=lambda action_type: action_type.label)
    return types, errors


class ConfigDocument:
    def __init__(self, path: str = DEFAULT_CONFIGURATION_PATH):
        self.path = expanduser(path)
        self.doc = tomlkit.document()
        self.dirty = False
        self._backed_up = False
        self._new_headers: list[str] = []

    def load(self):
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as config_file:
                self.doc = tomlkit.parse(config_file.read())
        else:
            self.doc = tomlkit.document()
        self.dirty = False

    def text(self) -> str:
        return separate_tables(tomlkit.dumps(self.doc), self._new_headers)

    def save(self):
        """Write the file, after checking it parses, keeping the previous version as .bak."""
        text = self.text()
        tomllib.loads(text)
        directory = dirname(self.path)
        os.makedirs(directory, exist_ok=True)
        if not self._backed_up and os.path.exists(self.path):
            copy2(self.path, self.path + ".bak")
            self._backed_up = True
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as config_file:
            config_file.write(text)
        os.replace(temporary, self.path)
        self.dirty = False

    # configs and pages

    def _table(self, parent, key) -> Table:
        if key not in parent:
            parent[key] = tomlkit.table()
        return parent[key]

    def config_names(self) -> list[str]:
        return list(self.doc.get("configs", {}).keys())

    def config(self, config_name: str) -> Table:
        return self._table(self._table(self.doc, "configs"), config_name)

    def add_config(self, config_name: str):
        self.config(config_name)
        self.add_page(config_name)
        self.dirty = True

    def page_names(self, config_name: str) -> list[str]:
        pages = self.config(config_name).get("pages", {})
        return sorted(pages.keys(), key=lambda name: (not name.isdigit(), int(name) if name.isdigit() else 0, name))

    def add_page(self, config_name: str) -> str:
        existing = self.page_names(config_name)
        number = 1
        while str(number) in existing:
            number += 1
        pages = self._table(self.config(config_name), "pages")
        page = tomlkit.table()
        page["action_resolvers"] = tomlkit.table()
        pages[str(number)] = page
        self.dirty = True
        return str(number)

    def remove_page(self, config_name: str, page_name: str):
        del self.config(config_name)["pages"][page_name]
        self.dirty = True

    def resolvers(self, config_name: str, page_name: str) -> Table:
        page = self._table(self._table(self.config(config_name), "pages"), page_name)
        return self._table(page, "action_resolvers")

    def resolver(self, config_name: str, page_name: str, slot: str) -> Table | None:
        return self.resolvers(config_name, page_name).get(slot)

    def set_action(self, config_name: str, page_name: str, slot: str, action_type: ActionType):
        """Bind `action_type` to `slot`, keeping the name and fields the new type also uses.

        An existing table is changed in place, so comments inside it stay.
        """
        table = self.resolver(config_name, page_name, slot)
        if table is None:
            table = tomlkit.table()
            table["name"] = action_type.type.replace("_", " ").title()
            self.resolvers(config_name, page_name)[slot] = table
            table = self.resolver(config_name, page_name, slot)
            path = ("configs", config_name, "pages", page_name, "action_resolvers", slot)
            self._new_headers.append("[" + ".".join(tomlkit.key(part).as_string() for part in path) + "]")
        elif table.get("plugin") == action_type.plugin and table.get("type") == action_type.type:
            return
        table["plugin"] = action_type.plugin
        table["type"] = action_type.type
        field_keys = {field.key for field in action_type.fields} | set(GESTURES)
        for key in [key for key in table if key not in RESERVED_KEYS and key not in field_keys]:
            del table[key]
        for field in action_type.fields:
            if field.key not in table and not field.optional:
                table[field.key] = field.choices[0] if field.choices else ""
        self.dirty = True

    def set_gesture(self, resolver: Table, gesture: str, action_type: ActionType | None) -> Table | None:
        """Bind `action_type` to a gesture (`hold`, `double_tap`) of a control, or remove it."""
        current = resolver.get(gesture)
        if action_type is None:
            if gesture in resolver:
                del resolver[gesture]
                self.dirty = True
            return None
        if (
            isinstance(current, dict)
            and current.get("plugin") == action_type.plugin
            and current.get("type") == action_type.type
        ):
            return current
        table = tomlkit.inline_table()
        table["plugin"] = action_type.plugin
        table["type"] = action_type.type
        for field in action_type.own_fields:
            if not field.optional:
                table[field.key] = field.choices[0] if field.choices else ""
        resolver[gesture] = table
        self.dirty = True
        return resolver[gesture]

    def clear_slot(self, config_name: str, page_name: str, slot: str):
        resolvers = self.resolvers(config_name, page_name)
        if slot in resolvers:
            del resolvers[slot]
            self.dirty = True

    def set_value(self, table, key: str, value, remove_if_empty: bool = False):
        if remove_if_empty and value in ("", None):
            if key in table:
                del table[key]
                self.dirty = True
            return
        if table.get(key) != value:
            table[key] = value
            self.dirty = True

    # devices and plugin settings

    def devices(self):
        if "devices" not in self.doc:
            self.doc["devices"] = tomlkit.aot()
        return self.doc["devices"]

    def add_device(self) -> Table:
        device = tomlkit.table()
        device["url"] = "/dev/ttyACM0"
        names = self.config_names()
        device["config"] = names[0] if names else "main"
        self.devices().append(device)
        self.dirty = True
        return device

    def remove_device(self, index: int):
        del self.devices()[index]
        self.dirty = True

    def plugin_settings(self) -> Table:
        return self._table(self.doc, "plugins")


class LazyTable:
    """A table that is added to `parent` only when a value is first stored in it.

    The editor shows the declared settings of every plugin; this keeps the file free of empty
    `[plugins.<name>]` tables for the plugins that are not set up.
    """

    def __init__(self, parent, key: str):
        self.parent = parent
        self.key = key

    @property
    def table(self):
        return self.parent.get(self.key)

    def get(self, key, default=None):
        table = self.table
        return table.get(key, default) if table is not None else default

    def __contains__(self, key) -> bool:
        table = self.table
        return table is not None and key in table

    def __getitem__(self, key):
        table = self.table
        if table is None:
            raise KeyError(key)
        return table[key]

    def __setitem__(self, key, value):
        if self.key not in self.parent:
            self.parent[self.key] = tomlkit.table()
        self.parent[self.key][key] = value

    def __delitem__(self, key):
        del self.parent[self.key][key]

    def __iter__(self):
        return iter(self.table or ())

    def keys(self):
        return list(self)

    def items(self):
        return [(key, self[key]) for key in self]


def separate_tables(text: str, headers: list[str]) -> str:
    """Put a blank line after each table added by the editor, before the next table header.

    tomlkit appends a new table right before the next one; only those places are changed, so
    the rest of the file keeps its own spacing.
    """
    lines = text.split("\n")
    for header in headers:
        if header not in lines:
            continue  # removed again
        start = lines.index(header)
        following = next(
            (index for index in range(start + 1, len(lines)) if lines[index].startswith("[")), None
        )
        if following is not None and lines[following - 1].strip():
            lines.insert(following, "")
    return "\n".join(lines)
