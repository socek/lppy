import tomlkit

from lppy.driver.action_resolvers import ConfigField
from lppy.driver.action_resolvers import ScreenKey
from lppy.driver.action_resolvers import Suggestion
from lppy.gui.model import ActionType
from lppy.gui.model import ConfigDocument
from lppy.gui.model import LazyTable
from lppy.gui.model import separate_tables

FILE = """# my deck
[configs.main.pages.1.action_resolvers.key1]
name = "Run" # label
plugin = "runscript"
type = "exec"
cmd = "ls"
stale = 1
"""


class OtherKey(ScreenKey):
    config_fields = (ConfigField("target", "Target"), ConfigField("extra", "Extra", optional=True))


OTHER = ActionType("other", "key", OtherKey, "key")


def document(text=FILE) -> ConfigDocument:
    doc = ConfigDocument("/nonexistent/ldpy.toml")
    doc.doc = tomlkit.parse(text)
    return doc


def test_fields_include_the_icon_of_screen_keys():
    assert [field.key for field in OTHER.fields] == ["target", "extra", "icon"]
    assert [field.key for field in OTHER.own_fields] == ["target", "extra"]


def test_set_action_keeps_comments_name_and_gestures():
    doc = document()
    resolver = doc.resolver("main", "1", "key1")
    doc.set_gesture(resolver, "hold", OTHER)
    doc.set_action("main", "1", "key1", OTHER)
    text = doc.text()
    assert "# my deck" in text
    assert 'name = "Run" # label' in text
    assert "stale" not in text and "cmd" not in text
    assert 'target = ""' in text
    assert "hold = {" in text


def test_set_gesture_adds_and_removes():
    doc = document()
    resolver = doc.resolver("main", "1", "key1")
    table = doc.set_gesture(resolver, "double_tap", OTHER)
    table["target"] = "x"
    assert dict(resolver["double_tap"]) == {"plugin": "other", "type": "key", "target": "x"}
    assert doc.set_gesture(resolver, "double_tap", OTHER) is resolver["double_tap"]  # same type: kept
    doc.set_gesture(resolver, "double_tap", None)
    assert "double_tap" not in resolver


def test_lazy_table_writes_nothing_until_a_value_is_set():
    doc = document()
    table = LazyTable(LazyTable(doc.doc, "plugins"), "homeassistant")
    assert table.get("url") is None and "url" not in table
    assert "plugins" not in doc.text()
    doc.set_value(table, "url", "http://ha")
    assert "[plugins.homeassistant]" in doc.text()
    doc.set_value(table, "url", "", remove_if_empty=True)
    assert "url" not in table


def test_separate_tables_adds_blank_line_before_next_header():
    text = "[a]\nx = 1\n[b]\ny = 2"
    assert separate_tables(text, ["[a]"]) == "[a]\nx = 1\n\n[b]\ny = 2"


def test_suggestions_accept_strings_and_drop_duplicates():
    field = ConfigField("x", "X", suggestions=lambda values: ["a", ("b", "desc"), "a", Suggestion("c")])
    assert field.get_suggestions({}) == [Suggestion("a"), Suggestion("b", "desc"), Suggestion("c")]
    assert ConfigField("y", "Y").get_suggestions({}) == []
