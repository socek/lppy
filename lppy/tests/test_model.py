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


def test_plugins_can_be_turned_off_and_on():
    doc = document('[plugins.obs]\nport = 4455\n\n' + FILE)
    assert doc.plugin_enabled("obs") and doc.plugin_enabled("discord")
    doc.set_plugin_enabled("discord", False)
    doc.set_plugin_enabled("obs", False)
    assert not doc.plugin_enabled("discord")
    assert "[plugins.discord]\nenabled = false" in doc.text()
    doc.set_plugin_enabled("discord", True)
    doc.set_plugin_enabled("obs", True)
    assert "discord" not in doc.text()
    assert "port = 4455" in doc.text() and "enabled" not in doc.text()


def test_count_plugin_uses_includes_gestures():
    doc = document()
    doc.set_gesture(doc.resolver("main", "1", "key1"), "hold", OTHER)
    assert doc.count_plugin_uses("runscript") == 1
    assert doc.count_plugin_uses("other") == 1


def test_fuzzy_match_ignores_case_and_accents():
    from lppy.gui.model import fuzzy_match

    assert fuzzy_match("wieczor", "scene.Wieczór")
    assert fuzzy_match("lodz", "Łódź")[1] == [0, 1, 2, 3]
    assert fuzzy_match("xyz", "abc") is None
    assert fuzzy_match("", "anything") == (0.0, [])


def test_fuzzy_match_prefers_word_starts():
    from lppy.gui.model import fuzzy_match

    assert fuzzy_match("lvol", "living_room volume")[1] == [0, 12, 13, 14]
    assert fuzzy_match("rec obs", "obs / record_button")  # words in any order


def test_fuzzy_filter_sorts_by_score_and_searches_descriptions():
    from lppy.gui.model import fuzzy_filter

    items = [("obs / screenshot", ""), ("obs / set_scene", "Switches to a scene"), ("discord / mute", "Mute the mic")]
    found = [item[0] for item, _, _ in fuzzy_filter("scene", items, lambda item: item)]
    assert found == ["obs / set_scene"]
    assert [item[0] for item, _, _ in fuzzy_filter("mic", items, lambda item: item)] == ["discord / mute"]
    assert [item[0] for item, _, _ in fuzzy_filter("", items, lambda item: item)] == [item[0] for item in items]


def test_action_descriptions_come_from_the_plugin_classes():
    from lppy.gui.model import discover_action_types

    types = {(t.plugin, t.type): t for t in discover_action_types()[0]}
    assert types["obs", "record_button"].description  # generated class: the doc of its action
    assert "Resolver drawn" not in types["page", "choose"].description  # not of lppy.driver
