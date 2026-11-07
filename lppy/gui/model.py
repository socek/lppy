"""Configuration file editing for the lppy GUI, independent of GTK.

The file is edited with tomlkit, so comments and the layout of the parts that are not changed
stay as they were.
"""

import os
import subprocess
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
from lppy.driver.devices import LoupeDeckLive
from lppy.driver.plugin import LDPlugin

KEYS = [f"key{number}" for number in range(1, 13)]
LEFT_KNOBS = ["knob1", "knob2", "knob3"]
RIGHT_KNOBS = ["knob4", "knob5", "knob6"]
BUTTONS = [LoupeDeckLive.button_indexes[index] for index in range(7, 15)]
RESERVED_KEYS = ("name", "plugin", "type")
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
        return getattr(self.resolver, "config_fields", ())


def resolver_kind(resolver: type) -> str | None:
    if issubclass(resolver, Knob):
        return "knob"
    if issubclass(resolver, GraphicActionResolver):
        return "key"
    if issubclass(resolver, Button):
        return "button"
    return None


def discover_action_types() -> tuple[list[ActionType], list[str]]:
    """Action types of all plugins, and the plugins that failed to load."""
    types = []
    errors = []
    for _, module_name, _ in iter_modules([dirname(plugins.__file__)]):
        try:
            module = import_module(f"lppy.plugins.{module_name}.plugin")
        except ModuleNotFoundError:
            continue
        except Exception as error:  # a plugin that cannot connect to its service, ...
            errors.append(f"{module_name}: {error}")
            continue
        for obj in vars(module).values():
            if not (isinstance(obj, type) and issubclass(obj, LDPlugin) and obj is not LDPlugin):
                continue
            plugin = obj()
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
        field_keys = {field.key for field in action_type.fields}
        for key in [key for key in table if key not in RESERVED_KEYS and key not in field_keys]:
            del table[key]
        for field in action_type.fields:
            if field.key not in table and not field.optional:
                table[field.key] = field.choices[0] if field.choices else ""
        self.dirty = True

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


def reload_daemon() -> str | None:
    """Restart the lppy service so it reads the new configuration; return an error or None."""
    try:
        subprocess.run(
            ["systemctl", "--user", "restart", SERVICE],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except FileNotFoundError:
        return "systemctl not found"
    except subprocess.CalledProcessError as error:
        return (error.stderr or error.stdout or str(error)).strip()
    except subprocess.TimeoutExpired:
        return f"restarting {SERVICE} timed out"
    return None
