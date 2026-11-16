"""GTK editor for the lppy configuration file (~/.config/ldpy.toml)."""

import re
import sys
import threading
import tomllib

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402
from gi.repository import Gdk  # noqa: E402
from gi.repository import Gio  # noqa: E402
from gi.repository import GLib  # noqa: E402
from gi.repository import Gtk  # noqa: E402
from gi.repository import Pango  # noqa: E402

from lppy.gui.model import BUTTONS  # noqa: E402
from lppy.gui.model import KEYS  # noqa: E402
from lppy.gui.model import LEFT_KNOBS  # noqa: E402
from lppy.gui.model import RESERVED_KEYS  # noqa: E402
from lppy.gui.model import RIGHT_KNOBS  # noqa: E402
from lppy.gui.model import SERVICE  # noqa: E402
from lppy.gui.model import ConfigDocument  # noqa: E402
from lppy.gui.model import GESTURE_LABELS  # noqa: E402
from lppy.gui.model import VIBRATION_CHOICES  # noqa: E402
from lppy.gui.model import discover_action_types  # noqa: E402
from lppy.gui.model import discover_plugins  # noqa: E402
from lppy.gui.model import fuzzy_filter  # noqa: E402
from lppy.gui.model import gesture_types  # noqa: E402
from lppy.driver.action_resolvers import Suggestion  # noqa: E402
from lppy.gui.model import slot_kind  # noqa: E402
from lppy.gui.preview import render_slot  # noqa: E402
from lppy.gui.service import ServiceMonitor  # noqa: E402
from lppy.gui.tray import MenuItem  # noqa: E402
from lppy.gui.tray import TrayIcon  # noqa: E402

APP_ID = "com.github.socek.lppy.Config"
TRAY_WAIT_SECONDS = 5
SECRET_KEY = re.compile(r"secret|token|password", re.IGNORECASE)

CSS = """
.deck {
  background: #161616;
  border-radius: 28px;
  padding: 22px;
}
button.slot {
  background: #2c2c2c;
  color: #f2f2f2;
  border-radius: 12px;
  padding: 4px;
  box-shadow: none;
  border: 1px solid #3a3a3a;
}
button.slot:hover { background: #363636; }
button.slot.key { min-width: 96px; min-height: 96px; }
button.slot.knob { min-width: 76px; min-height: 76px; border-radius: 999px; }
button.slot.button { min-width: 64px; min-height: 64px; border-radius: 999px; }
button.slot.empty {
  background: #1d1d1d;
  color: alpha(#f2f2f2, 0.35);
  border: 1px dashed alpha(#f2f2f2, 0.18);
}
button.slot.selected {
  border: 2px solid @accent_bg_color;
  box-shadow: 0 0 0 3px alpha(@accent_bg_color, 0.35);
}
.slot-title { font-weight: bold; font-size: 0.85em; }
.slot-subtitle { font-size: 0.68em; opacity: 0.6; }
.slot-id { font-size: 0.62em; opacity: 0.45; }
.slot-small { font-size: 0.62em; }
.slot-preview { border-radius: 6px; }
.name-view { padding: 8px; border-radius: 8px; }
.status-dot { font-size: 1.1em; }
.status-running { color: #4cc766; }
.status-stopped { color: alpha(currentColor, 0.45); }
.status-failed { color: #e64040; }
.status-busy { color: #f2b233; }
"""


def status_class(service: ServiceMonitor) -> str:
    if service.state == "active":
        return "running"
    if service.state == "failed":
        return "failed"
    if service.state in ("activating", "deactivating", "reloading"):
        return "busy"
    return "stopped"


def humanize_slot(slot: str) -> str:
    match = re.fullmatch(r"([a-z]+)(\d*)", slot)
    if not match:
        return slot
    word, number = match.groups()
    return f"{word.title()} {number}".strip()


class SlotButton(Gtk.Button):
    def __init__(self, slot: str, on_select):
        super().__init__()
        self.slot = slot
        self.kind = slot_kind(slot)
        self.add_css_class("slot")
        self.add_css_class(self.kind)
        self.connect("clicked", lambda *_: on_select(slot))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=10)
        self.title.add_css_class("slot-title")
        if self.kind == "button":
            # Round buttons are small: two short lines, the rest is in the tooltip.
            self.title.set_max_width_chars(7)
            self.title.set_lines(2)
            self.title.set_ellipsize(Pango.EllipsizeMode.END)
            self.title.add_css_class("slot-small")
        self.subtitle = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=12)
        self.subtitle.add_css_class("slot-subtitle")
        self.preview = Gtk.Picture(
            can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN, visible=False, halign=Gtk.Align.CENTER
        )
        self.preview.add_css_class("slot-preview")
        size = 84 if self.kind == "key" else 52
        self.preview.set_size_request(size, size)
        box.append(self.preview)
        box.append(self.title)
        box.append(self.subtitle)
        if self.kind != "button":
            slot_id = Gtk.Label(label=self.slot)
            slot_id.add_css_class("slot-id")
            box.append(slot_id)
        self.set_child(box)

    def show(self, resolver, selected: bool, preview=None):
        """Show the slot; `preview` (a Gdk.Texture of the device image) replaces the labels."""
        self.preview.set_paintable(preview)
        self.preview.set_visible(preview is not None)
        self.title.set_visible(preview is None)
        self.subtitle.set_visible(preview is None)
        if resolver is None:
            self.add_css_class("empty")
            self.title.set_label("+")
            self.subtitle.set_label("" if self.kind == "button" else "empty")
            self.set_tooltip_text(f"{self.slot}: no action")
        else:
            self.remove_css_class("empty")
            name = str(resolver.get("name", ""))
            plugin_type = f"{resolver.get('plugin', '?')} / {resolver.get('type', '?')}"
            if self.kind == "button":
                self.title.set_label(name or "•")
                self.subtitle.set_label("")
            else:
                self.title.set_label(name or "(no name)")
                self.subtitle.set_label(plugin_type)
            self.set_tooltip_text(f"{self.slot}: {name.replace(chr(10), ' ')}\n{plugin_type}")
        if selected:
            self.add_css_class("selected")
        else:
            self.remove_css_class("selected")


class ConfigWindow(Adw.ApplicationWindow):
    def __init__(self, app, document: ConfigDocument, action_types, plugin_errors, service):
        super().__init__(application=app, title="lppy configuration")
        self.set_default_size(1180, 720)
        self.document = document
        self.action_types = action_types
        self.plugins = discover_plugins()
        self.config_name = (document.config_names() or ["main"])[0]
        self.page_name = None
        self.selected_slot = "key1"
        # ((config, page, slot), plugin) chosen in the editor before choosing its action.
        self.chosen_plugin: tuple[tuple, str] | None = None
        self.slot_buttons: dict[str, SlotButton] = {}
        self._closing_confirmed = False
        self._quitting = False  # Quit was chosen in the tray menu
        self.tray_available = False
        self.service = service
        self._updating_switch = False

        self.toasts = Adw.ToastOverlay()
        toolbar_view = Adw.ToolbarView()
        self.toasts.set_child(toolbar_view)
        self.set_content(self.toasts)

        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        header.pack_start(self._build_service_controls())

        self.save_button = Gtk.Button(label="Save")
        self.save_button.add_css_class("suggested-action")
        self.save_button.set_tooltip_text("Save the configuration file (Ctrl+S)")
        self.save_button.connect("clicked", lambda *_: self.save())
        header.pack_end(self.save_button)
        toolbar_view.add_top_bar(header)
        toolbar_view.set_content(self.stack)

        self.stack.add_titled_with_icon(self._build_layout_page(), "layout", "Layout", "view-grid-symbolic")
        self.plugins_page = Adw.PreferencesPage()
        self.stack.add_titled_with_icon(
            self.plugins_page, "plugins", "Plugins", "application-x-addon-symbolic"
        )
        self.settings_page = Adw.PreferencesPage()
        self.stack.add_titled_with_icon(
            self.settings_page, "settings", "Settings", "preferences-system-symbolic"
        )

        save_action = Gio.SimpleAction.new("save", None)
        save_action.connect("activate", lambda *_: self.save())
        self.add_action(save_action)
        app.set_accels_for_action("win.save", ["<Control>s"])
        self.connect("close-request", self._on_close_request)

        self.refresh_all()
        for error in plugin_errors:
            self.toast(f"Plugin not loaded: {error}", timeout=0)

    # lppy service

    def _build_service_controls(self):
        box = Gtk.Box(spacing=8, margin_start=4)
        self.status_dot = Gtk.Label(label="●")
        self.status_dot.add_css_class("status-dot")
        self.status_label = Gtk.Label(label="Checking lppy…")
        self.service_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.service_switch.set_tooltip_text(f"Start or stop {SERVICE}")
        self.service_switch.connect("notify::active", self._on_service_switch)
        self.service_restart = Gtk.Button(icon_name="view-refresh-symbolic")
        self.service_restart.set_tooltip_text(f"Restart {SERVICE} (reads the saved configuration again)")
        self.service_restart.connect("clicked", lambda *_: self.service.restart())
        box.append(self.status_dot)
        box.append(Gtk.Label(label="lppy"))
        box.append(self.service_switch)
        box.append(self.status_label)
        box.append(self.service_restart)
        for widget in (self.status_label,):
            widget.add_css_class("dim-label")
        return box

    def update_service(self):
        service = self.service
        for name in ("running", "stopped", "failed", "busy"):
            self.status_dot.remove_css_class(f"status-{name}")
        self.status_dot.add_css_class(f"status-{status_class(service)}")
        self.status_label.set_label(service.describe())
        tooltip = f"{SERVICE}: {service.state}" + (f" ({service.sub_state})" if service.sub_state else "")
        self.status_dot.set_tooltip_text(tooltip)
        self.status_label.set_tooltip_text(tooltip)
        self._updating_switch = True
        self.service_switch.set_active(service.running)
        self._updating_switch = False
        self.service_switch.set_sensitive(service.available)
        self.service_restart.set_sensitive(service.available and service.running)

    def _on_service_switch(self, switch, _):
        if self._updating_switch:
            return
        if switch.get_active():
            self.service.start()
        else:
            self.service.stop()

    def set_tray_available(self, available: bool):
        self.tray_available = available

    # helpers

    def toast(self, text: str, timeout: int = 3, button: str | None = None, on_button=None):
        toast = Adw.Toast(title=text, timeout=timeout)
        if button:
            toast.set_button_label(button)
            toast.connect("button-clicked", lambda *_: on_button())
        self.toasts.add_toast(toast)

    def changed(self):
        self.save_button.set_sensitive(self.document.dirty)
        self.set_title(("• " if self.document.dirty else "") + "lppy configuration")

    def refresh_all(self):
        self._refresh_config_dropdown()
        self._refresh_page_dropdown()
        self.refresh_deck()
        self.refresh_editor()
        self.refresh_settings()
        self.refresh_plugins()
        self.changed()

    # layout page

    def _build_layout_page(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        bar = Gtk.Box(spacing=8, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        bar.append(Gtk.Label(label="Configuration"))
        self.config_dropdown = Gtk.DropDown.new_from_strings([])
        self.config_dropdown.connect("notify::selected", self._on_config_selected)
        bar.append(self.config_dropdown)
        add_config = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add configuration")
        add_config.connect("clicked", self._on_add_config)
        bar.append(add_config)

        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=8, margin_end=8))
        bar.append(Gtk.Label(label="Page"))
        self.page_dropdown = Gtk.DropDown.new_from_strings([])
        self.page_dropdown.connect("notify::selected", self._on_page_selected)
        bar.append(self.page_dropdown)
        add_page = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add page")
        add_page.connect("clicked", self._on_add_page)
        bar.append(add_page)
        self.remove_page_button = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove page")
        self.remove_page_button.connect("clicked", self._on_remove_page)
        bar.append(self.remove_page_button)
        outer.append(bar)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, vexpand=True)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)
        paned.set_resize_end_child(False)

        deck_holder = Gtk.ScrolledWindow(hexpand=True)
        deck_center = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, margin_top=12,
                              margin_bottom=12, margin_start=12, margin_end=12)
        deck_center.append(self._build_deck())
        deck_holder.set_child(deck_center)
        paned.set_start_child(deck_holder)

        self.editor_scroll = Gtk.ScrolledWindow(width_request=380)
        paned.set_end_child(self.editor_scroll)
        outer.append(paned)
        return outer

    def _build_deck(self):
        deck = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        deck.add_css_class("deck")
        grid = Gtk.Grid(column_spacing=12, row_spacing=12)

        def add(slot, column, row):
            button = SlotButton(slot, self.select_slot)
            self.slot_buttons[slot] = button
            grid.attach(button, column, row, 1, 1)

        for row, slot in enumerate(LEFT_KNOBS):
            add(slot, 0, row)
        for index, slot in enumerate(KEYS):
            add(slot, 1 + index % 4, index // 4)
        for row, slot in enumerate(RIGHT_KNOBS):
            add(slot, 5, row)
        for row in range(3):
            grid.get_child_at(0, row).set_margin_end(10)
            grid.get_child_at(5, row).set_margin_start(10)
        deck.append(grid)

        buttons = Gtk.Box(spacing=18, halign=Gtk.Align.CENTER)
        for slot in BUTTONS:
            button = SlotButton(slot, self.select_slot)
            self.slot_buttons[slot] = button
            buttons.append(button)
        deck.append(buttons)
        return deck

    def _refresh_config_dropdown(self):
        names = self.document.config_names() or [self.config_name]
        self._updating = True
        self.config_dropdown.set_model(Gtk.StringList.new(names))
        self.config_dropdown.set_selected(names.index(self.config_name) if self.config_name in names else 0)
        self._updating = False

    def _refresh_page_dropdown(self):
        pages = self.document.page_names(self.config_name)
        if not pages:
            pages = [self.document.add_page(self.config_name)]
        if self.page_name not in pages:
            self.page_name = pages[0]
        self._updating = True
        self.page_dropdown.set_model(Gtk.StringList.new(pages))
        self.page_dropdown.set_selected(pages.index(self.page_name))
        self._updating = False
        self.remove_page_button.set_sensitive(len(pages) > 1)

    def _on_config_selected(self, dropdown, _):
        if getattr(self, "_updating", False):
            return
        item = dropdown.get_selected_item()
        if item:
            self.config_name = item.get_string()
            self.page_name = None
            self.refresh_all()

    def _on_page_selected(self, dropdown, _):
        if getattr(self, "_updating", False):
            return
        item = dropdown.get_selected_item()
        if item:
            self.page_name = item.get_string()
            self.refresh_deck()
            self.refresh_editor()

    def _on_add_page(self, *_):
        self.page_name = self.document.add_page(self.config_name)
        self._refresh_page_dropdown()
        self.refresh_deck()
        self.refresh_editor()
        self.changed()
        self.toast(f"Page {self.page_name} added. Bind a page / choose button to open it.")

    def _on_remove_page(self, *_):
        page = self.page_name
        dialog = Adw.AlertDialog(
            heading=f"Remove page {page}?",
            body="All keys, knobs and buttons on this page will be removed.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_dialog, response):
            if response == "remove":
                self.document.remove_page(self.config_name, page)
                self.page_name = None
                self.refresh_all()

        dialog.connect("response", on_response)
        dialog.present(self)

    def _on_add_config(self, *_):
        dialog = Adw.AlertDialog(heading="New configuration", body="Name of the configuration:")
        entry = Gtk.Entry(placeholder_text="e.g. streaming")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("add", "Add")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_dialog, response):
            name = entry.get_text().strip()
            if response != "add" or not name:
                return
            if name in self.document.config_names():
                self.toast(f"Configuration {name} already exists")
                return
            self.document.add_config(name)
            self.config_name = name
            self.page_name = None
            self.refresh_all()
            self.toast(f"Configuration {name} added. Assign it to a device in Settings.")

        dialog.connect("response", on_response)
        dialog.present(self)

    def select_slot(self, slot: str):
        self.selected_slot = slot
        self.refresh_deck()
        self.refresh_editor()

    def current_resolver(self):
        return self.document.resolver(self.config_name, self.page_name, self.selected_slot)

    def refresh_deck(self):
        for slot in self.slot_buttons:
            self.refresh_slot(slot)

    def find_action_type(self, resolver):
        if resolver is None:
            return None
        return next(
            (t for t in self.action_types if (t.plugin, t.type) == (resolver.get("plugin"), resolver.get("type"))),
            None,
        )

    def refresh_slot(self, slot: str):
        resolver = self.document.resolver(self.config_name, self.page_name, slot)
        preview = render_slot(self.find_action_type(resolver), resolver, slot) if resolver is not None else None
        self.slot_buttons[slot].show(resolver, slot == self.selected_slot, preview)

    # editor panel

    def refresh_editor(self):
        slot = self.selected_slot
        kind = slot_kind(slot)
        resolver = self.current_resolver()
        page = Adw.PreferencesPage()

        compatible = [action_type for action_type in self.available_types() if action_type.kind == kind]
        kind_text = {"key": "touch screen key", "knob": "knob with screen area", "button": "round button"}
        action_group = Adw.PreferencesGroup(
            title=f"{humanize_slot(slot)} · page {self.page_name}", description=kind_text[kind]
        )

        # The action is chosen in two steps: the plugin, then one of its actions for this kind of
        # control. A plugin with one such action is bound at once; otherwise the chosen plugin
        # is remembered here until an action is picked, and the slot keeps its old action.
        current_plugin = str(resolver.get("plugin")) if resolver is not None else None
        current_type = str(resolver.get("type")) if resolver is not None else None
        slot_key = (self.config_name, self.page_name, slot)
        chosen = self.chosen_plugin[1] if self.chosen_plugin and self.chosen_plugin[0] == slot_key else None
        plugin = chosen or current_plugin

        unknown = None
        if resolver is not None and not any(
            (t.plugin, t.type) == (current_plugin, current_type) for t in compatible
        ):
            unknown = f"{current_plugin} / {current_type}"

        plugin_names = sorted({action_type.plugin for action_type in compatible})
        descriptions = {info.name: info.description for info in self.plugins}
        plugin_options = [Suggestion("None", "No action")] + [
            Suggestion(name, descriptions.get(name, "")) for name in plugin_names
        ]
        if plugin and plugin not in plugin_names:
            off = not self.document.plugin_enabled(plugin)
            plugin_options.append(Suggestion(f"{plugin} ({'turned off' if off else 'not available'})"))
            plugin_selected = len(plugin_options) - 1
        else:
            plugin_selected = plugin_names.index(plugin) + 1 if plugin else 0

        def on_plugin(index):
            if index == 0:
                self.chosen_plugin = None
                self.document.clear_slot(self.config_name, self.page_name, slot)
                self.refresh_slot(slot)
                self.changed()
            elif index <= len(plugin_names):
                name = plugin_names[index - 1]
                actions = [t for t in compatible if t.plugin == name]
                if len(actions) == 1 and name != current_plugin:
                    self.chosen_plugin = None
                    self.document.set_action(self.config_name, self.page_name, slot, actions[0])
                    self.refresh_slot(slot)
                    self.changed()
                else:
                    self.chosen_plugin = None if name == current_plugin else (slot_key, name)
            else:
                return  # the unavailable plugin stays as it is
            self.refresh_editor()

        action_group.add(self._picker_row("Plugin", plugin_options, plugin_selected, on_plugin))

        if plugin and plugin in plugin_names:
            actions = [t for t in compatible if t.plugin == plugin]
            action_options = [Suggestion(t.type, t.description) for t in actions]
            if chosen and chosen != current_plugin:
                action_options.insert(0, Suggestion("Choose an action", f"of {chosen}; the key keeps its action until then"))
                action_selected = 0
                offset = 1
            elif any(t.type == current_type for t in actions):
                action_selected = next(i for i, t in enumerate(actions) if t.type == current_type)
                offset = 0
            else:  # the plugin no longer has this action
                action_options.append(Suggestion(f"{current_type} (not available)"))
                action_selected = len(action_options) - 1
                offset = 0

            def on_action(index):
                if not offset <= index < offset + len(actions):
                    return
                self.chosen_plugin = None
                self.document.set_action(self.config_name, self.page_name, slot, actions[index - offset])
                self.refresh_slot(slot)
                self.refresh_editor()
                self.changed()

            action_group.add(self._picker_row("Action", action_options, action_selected, on_action))
        elif unknown:
            action_group.add(Adw.ActionRow(title="Action", subtitle=current_type))

        if chosen and chosen != current_plugin:
            page.add(action_group)
            self.editor_scroll.set_child(page)
            return  # the settings below belong to the old action
        page.add(action_group)

        if resolver is None:
            hint = Adw.PreferencesGroup(description="Choose an action to bind it to this control.")
            page.add(hint)
            self.editor_scroll.set_child(page)
            return

        name_group = Adw.PreferencesGroup(
            title="Label", description="Shown on the device. Enter starts a new line."
        )
        name_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, height_request=64)
        name_view.add_css_class("name-view")
        name_view.add_css_class("card")
        name_view.get_buffer().set_text(str(resolver.get("name", "")))

        def on_name(buffer):
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
            self.document.set_value(resolver, "name", text)
            self.refresh_slot(slot)
            self.changed()

        name_view.get_buffer().connect("changed", on_name)
        name_group.add(name_view)
        page.add(name_group)

        action_type = next(
            (t for t in compatible if (t.plugin, t.type) == (resolver.get("plugin"), resolver.get("type"))),
            None,
        )
        fields = action_type.fields if action_type else ()
        if fields:
            settings_group = Adw.PreferencesGroup(title="Settings")
            for field in fields:
                settings_group.add(self._field_row(resolver, field, on_change=lambda: self.refresh_slot(slot)))
            page.add(settings_group)

        if kind in ("key", "button", "knob"):
            page.add(self._gestures_group(resolver, kind))

        known = set(RESERVED_KEYS) | {field.key for field in fields} | set(GESTURE_LABELS)
        extra = [key for key in resolver if key not in known]
        if extra:
            extra_group = Adw.PreferencesGroup(
                title="Other values",
                description="Values in the file that this action does not declare."
                if not unknown
                else f"The plugin of {unknown} is not available, so its settings are shown as stored.",
            )
            for key in extra:
                extra_group.add(self._value_row(resolver, key, key))
            page.add(extra_group)

        remove_group = Adw.PreferencesGroup()
        remove = Gtk.Button(label="Remove action", halign=Gtk.Align.START)
        remove.add_css_class("destructive-action")

        def on_remove(*_):
            self.document.clear_slot(self.config_name, self.page_name, slot)
            self.refresh_slot(slot)
            self.refresh_editor()
            self.changed()

        remove.connect("clicked", on_remove)
        remove_group.add(remove)
        page.add(remove_group)
        self.editor_scroll.set_child(page)

    def _gestures_group(self, resolver, kind):
        """Actions run when the control is held or tapped twice, each with its settings."""
        group = Adw.PreferencesGroup(
            title="Gestures",
            description="Another action for holding the control (½ s) or tapping it twice. "
            "With a double tap set, a single tap waits a moment to tell them apart.",
        )
        choices = gesture_types(self.available_types())
        for gesture, title in GESTURE_LABELS.items():
            options = [Suggestion("None", "No action")] + [
                Suggestion(action_type.label, action_type.description) for action_type in choices
            ]
            current = resolver.get(gesture)
            selected = 0
            if isinstance(current, dict):
                label = f"{current.get('plugin')} / {current.get('type')}"
                labels = [option.value for option in options]
                if label in labels:
                    selected = labels.index(label)
                else:
                    options.append(Suggestion(f"{label} (not available)"))
                    selected = len(options) - 1

            def on_gesture(index, gesture=gesture):
                if index > len(choices):
                    return  # the unavailable action stays as it is
                action_type = choices[index - 1] if index > 0 else None
                self.document.set_gesture(resolver, gesture, action_type)
                self.refresh_editor()
                self.changed()

            group.add(self._picker_row(title, options, selected, on_gesture))
            if isinstance(current, dict) and 0 < selected <= len(choices):
                for field in choices[selected - 1].own_fields:
                    field_row = self._field_row(current, field)
                    field_row.set_title(f"{title}: {field.label}" + (" (optional)" if field.optional else ""))
                    group.add(field_row)
        return group

    def _field_row(self, table, field, on_change=None):
        if field.choices:
            choices = list(field.choices)
            current = table.get(field.key)
            if current is not None and current not in choices:
                choices.append(str(current))
            row = Adw.ComboRow(title=field.label, model=Gtk.StringList.new(choices))
            if current in choices:
                row.set_selected(choices.index(current))
            if field.help:
                row.set_subtitle(field.help)

            def on_choice(combo, _):
                self.document.set_value(table, field.key, choices[combo.get_selected()])
                self.changed()
                if on_change:
                    on_change()

            row.connect("notify::selected", on_choice)
            return row

        title = field.label + (" (optional)" if field.optional else "")
        row = Adw.PasswordEntryRow(title=title) if SECRET_KEY.search(field.key) else Adw.EntryRow(title=title)
        row.set_text(str(table.get(field.key, "")))
        if field.help:
            row.set_tooltip_text(field.help)

        def on_text(entry):
            value = entry.get_text()
            if isinstance(table.get(field.key), int) and value.strip().isdigit():
                value = int(value)  # keep numbers (a port, ...) numbers in the file
            self.document.set_value(table, field.key, value, remove_if_empty=field.optional)
            self.changed()
            if on_change:
                on_change()

        handler = row.connect("changed", on_text)
        if field.suggestions is not None:

            def pick(value):
                text = row.get_text().strip()
                if field.separator and text:
                    parts = [part.strip() for part in text.split(field.separator.strip())]
                    if value in parts:
                        return
                    value = text.rstrip(field.separator.strip() + " ") + field.separator + value
                # set_text clears the entry first; store only the final value.
                with row.handler_block(handler):
                    row.set_text(value)
                on_text(row)

            row.add_suffix(self._suggestions_button(table, field, row, pick))
        return row

    def _suggestions_button(self, table, field, entry_row, pick):
        """A button listing the values the plugin suggests; choosing one fills the entry.

        The list is built each time it opens, from the current settings of the action, so it
        follows a change of another field (such as the sink type) and of the system.
        """
        button = Gtk.MenuButton(
            icon_name="view-list-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text="Choose from the available values",
        )
        button.add_css_class("flat")

        def create_popup(menu_button):
            popover = Gtk.Popover()
            popover.set_child(self._suggestions_list(table, field, entry_row.get_text(), pick, menu_button))
            menu_button.set_popover(popover)

        button.set_create_popup_func(create_popup)
        return button

    def _suggestions_list(self, table, field, current, pick, menu_button):
        try:
            suggestions = field.get_suggestions(dict(table))
        except Exception as error:  # the service of the plugin is not running, ...
            return self._popover_message(f"Could not list the values:\n{error}")
        if not suggestions:
            return self._popover_message("Nothing available right now.")

        def on_pick(suggestion):
            menu_button.popdown()
            pick(suggestion.value)

        return self._search_list(suggestions, current, on_pick)

    def _search_list(self, items, current, on_pick):
        """A list of `items` (Suggestion: value and description) with a fuzzy search entry
        above it. Typing filters and sorts it, Enter picks the first match, Down goes into the
        list (where typing goes on searching)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        search = Gtk.SearchEntry(placeholder_text=f"Search {len(items)} items", hexpand=True)
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE)
        listbox.add_css_class("navigation-sidebar")
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            propagate_natural_width=True,
            max_content_height=420,
            min_content_width=320,
        )
        scroll.set_child(listbox)
        box.append(search)
        box.append(scroll)
        shown: list = []

        def fill(query: str):
            listbox.remove_all()
            matches = fuzzy_filter(query, items, lambda item: (item.value, item.description))
            shown[:] = [item for item, _, _ in matches[:SEARCH_LIMIT]]
            for item, title_positions, description_positions in matches[:SEARCH_LIMIT]:
                row = Adw.ActionRow(
                    title=highlight(item.value, title_positions) or " ",
                    subtitle=highlight(item.description, description_positions),
                    activatable=True,
                )
                row.set_use_markup(True)
                if item.value == current:
                    row.add_suffix(Gtk.Image(icon_name="object-select-symbolic"))
                listbox.append(row)
            if len(matches) > SEARCH_LIMIT:
                more = Gtk.ListBoxRow(activatable=False, selectable=False)
                more.set_child(Gtk.Label(label=f"{len(matches) - SEARCH_LIMIT} more, type to narrow", css_classes=["dim-label"]))
                listbox.append(more)
            if not matches:
                empty = Gtk.ListBoxRow(activatable=False, selectable=False)
                empty.set_child(Gtk.Label(label="No match", css_classes=["dim-label"], margin_top=6, margin_bottom=6))
                listbox.append(empty)
            elif first := listbox.get_row_at_index(0):
                listbox.select_row(first)

        def on_activate(_entry):
            selected = listbox.get_selected_row()
            index = selected.get_index() if selected else 0
            if index < len(shown):
                on_pick(shown[index])

        def on_key(_controller, keyval, _keycode, _state):
            # Down moves into the list; arrows and Enter work there as usual.
            if keyval == Gdk.KEY_Down and shown:
                row = listbox.get_row_at_index(min(1, len(shown) - 1))
                listbox.select_row(row)
                row.grab_focus()
                return True
            return False

        def on_row(_listbox, row):
            if row.get_index() < len(shown):
                on_pick(shown[row.get_index()])

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", on_key)
        search.add_controller(keys)
        # "changed", not the delayed "search-changed": filtering is quick and feels instant.
        search.connect("changed", lambda entry: fill(entry.get_text()))
        search.connect("activate", on_activate)
        search.set_key_capture_widget(listbox)  # typing while the list has focus goes to the search
        search.connect("map", lambda entry: entry.grab_focus())
        listbox.connect("row-activated", on_row)
        fill("")
        return box

    def _picker_row(self, title, options, selected, on_select):
        """A row choosing one of `options` (Suggestions) from a searchable list; for long lists,
        where a drop-down is hard to use. `on_select(index)` runs after the list closes."""
        row = Adw.ActionRow(title=title)
        label = Gtk.Label(label=options[selected].value, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=30)
        button = Gtk.MenuButton(valign=Gtk.Align.CENTER, always_show_arrow=True, child=label)
        button.set_tooltip_text(options[selected].description or "Choose")
        row.add_suffix(button)
        row.set_activatable_widget(button)
        row.on_select = on_select  # for tests

        def create_popup(menu_button):
            def on_pick(option):
                menu_button.popdown()
                index = options.index(option)
                if index != selected:
                    # The editor is built again; let the popover close first.
                    GLib.idle_add(lambda: on_select(index) and False)

            popover = Gtk.Popover()
            popover.set_child(self._search_list(options, options[selected].value, on_pick))
            menu_button.set_popover(popover)

        button.set_create_popup_func(create_popup)
        return row

    def _popover_message(self, text):
        return Gtk.Label(label=text, wrap=True, max_width_chars=40, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)

    def _value_row(self, table, key, title, on_change=None):
        """An editing row for a scalar value, matching its type."""
        value = table[key]

        def done():
            self.changed()
            if on_change:
                on_change()

        if isinstance(value, bool):
            row = Adw.SwitchRow(title=title, active=bool(value))

            def on_switch(switch, _):
                self.document.set_value(table, key, switch.get_active())
                done()

            row.connect("notify::active", on_switch)
            return row
        if isinstance(value, int):
            low, high = (0, 65535) if key == "port" else (-1_000_000, 1_000_000)
            row = Adw.SpinRow.new_with_range(low, high, 1)
            row.set_title(title)
            row.set_value(int(value))

            def on_spin(spin, _):
                self.document.set_value(table, key, int(spin.get_value()))
                done()

            row.connect("notify::value", on_spin)
            return row
        if isinstance(value, str):
            row = Adw.PasswordEntryRow(title=title) if SECRET_KEY.search(key) else Adw.EntryRow(title=title)
            row.set_text(value)

            def on_text(entry):
                self.document.set_value(table, key, entry.get_text())
                done()

            row.connect("changed", on_text)
            return row
        return Adw.ActionRow(title=title, subtitle=f"{short_repr(value)} (edit in the file)")

    # settings page

    def refresh_settings(self):
        page = self.settings_page
        for group in list(getattr(self, "_settings_groups", [])):
            page.remove(group)
        self._settings_groups = []

        def add_group(group):
            page.add(group)
            self._settings_groups.append(group)

        add_group(self._devices_group())
        add_group(self._config_group())

    # plugins page

    def available_types(self):
        """Action types of the plugins that are turned on."""
        return [action_type for action_type in self.action_types if self.document.plugin_enabled(action_type.plugin)]

    def refresh_plugins(self):
        page = self.plugins_page
        for group in list(getattr(self, "_plugin_groups", [])):
            page.remove(group)
        self._plugin_groups = []

        def add_group(group):
            page.add(group)
            self._plugin_groups.append(group)

        add_group(Adw.PreferencesGroup(
            description="lppy does not load the plugins that are turned off: their controls stay in "
            "the file but are left empty. Changes apply after saving and restarting lppy.",
        ))
        for info in self.plugins:
            add_group(self._plugin_group(info))

        # Settings of plugins that are not installed, or older ones (such as plugins.rest).
        known = {info.name for info in self.plugins}
        plugins = self.document.doc.get("plugins", {})
        other = {key: value for key, value in plugins.items() if key not in known and isinstance(value, dict)}
        for title, table in iter_tables(other, "Settings"):
            group = Adw.PreferencesGroup(title=title, description=LEGACY_TABLES.get(title, "Not used by any installed plugin"))
            for key, value in table.items():
                if not isinstance(value, dict):
                    group.add(self._value_row(table, key, key))
            add_group(group)

    def _plugin_group(self, info):
        uses = self.document.count_plugin_uses(info.name)
        description = info.description or ""
        if uses:
            description += f"{' · ' if description else ''}used by {uses} control{'s' if uses != 1 else ''}"
        group = Adw.PreferencesGroup(title=info.name, description=description)
        switch = Gtk.Switch(valign=Gtk.Align.CENTER, active=self.document.plugin_enabled(info.name))
        switch.set_tooltip_text("Load this plugin")
        group.set_header_suffix(switch)

        rows = []
        if info.error:
            row = Adw.ActionRow(title="Could not be loaded", subtitle=info.error)
            row.set_subtitle_selectable(True)
            row.add_css_class("error")
            group.add(row)
        table = self.document.plugin_table(info.name)
        declared = {field.key for field in info.fields}
        for field in info.fields:
            rows.append(self._field_row(table, field))
        for key, value in table.items():
            if key not in declared and key != "enabled":
                rows.append(self._value_row(table, key, key))
        if info.can_check_connection:
            rows.append(self._connection_row(info))
        for row in rows:
            row.set_sensitive(switch.get_active())
            group.add(row)

        def on_switch(switch, _):
            self.document.set_plugin_enabled(info.name, switch.get_active())
            for row in rows:
                row.set_sensitive(switch.get_active())
            self.refresh_editor()
            self.changed()

        switch.connect("notify::active", on_switch)
        return group

    def _connection_row(self, info):
        """Connects to the service of the plugin with the settings as they are in the editor."""
        row = Adw.ActionRow(title="Connection", subtitle="Not tested")
        button = Gtk.Button(label="Test", valign=Gtk.Align.CENTER)
        spinner = Gtk.Spinner(valign=Gtk.Align.CENTER)
        row.add_suffix(spinner)
        row.add_suffix(button)

        def show(ok: bool, text: str):
            spinner.stop()
            button.set_sensitive(True)
            row.set_subtitle(text)
            row.remove_css_class("success" if not ok else "error")
            row.add_css_class("success" if ok else "error")
            return GLib.SOURCE_REMOVE

        def check(configuration):
            try:
                result = (True, f"✓ {info.plugin_class.check_connection(configuration)}")
            except Exception as error:  # whatever the service answered
                result = (False, f"✗ {error}")
            GLib.idle_add(show, *result)

        def on_click(*_):
            button.set_sensitive(False)
            spinner.start()
            row.set_subtitle("Connecting...")
            threading.Thread(target=check, args=(self.document.doc.unwrap(),), daemon=True).start()

        button.connect("clicked", on_click)
        return row

    def _devices_group(self):
        group = Adw.PreferencesGroup(
            title="Devices", description="Serial port of each Loupedeck and the configuration it uses."
        )
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add device", valign=Gtk.Align.CENTER)
        add.add_css_class("flat")

        def on_add(*_):
            self.document.add_device()
            self.refresh_settings()
            self.changed()

        add.connect("clicked", on_add)
        group.set_header_suffix(add)

        names = self.document.config_names() or ["main"]
        for index, device in enumerate(self.document.devices()):
            expander = Adw.ExpanderRow(title=str(device.get("url", "")), subtitle=str(device.get("config", "")))
            url_row = Adw.EntryRow(title="Serial port")
            url_row.set_text(str(device.get("url", "")))

            def on_url(entry, device=device, expander=expander):
                self.document.set_value(device, "url", entry.get_text())
                expander.set_title(entry.get_text())
                self.changed()

            url_row.connect("changed", on_url)
            expander.add_row(url_row)

            choices = list(names)
            if device.get("config") not in choices:
                choices.append(str(device.get("config", "")))
            config_row = Adw.ComboRow(title="Configuration", model=Gtk.StringList.new(choices))
            config_row.set_selected(choices.index(str(device.get("config", ""))))

            def on_config(combo, _, device=device, expander=expander, choices=choices):
                value = choices[combo.get_selected()]
                self.document.set_value(device, "config", value)
                expander.set_subtitle(value)
                self.changed()

            config_row.connect("notify::selected", on_config)
            expander.add_row(config_row)

            remove_row = Adw.ActionRow(title="Remove this device")
            remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
            remove.add_css_class("destructive-action")

            def on_remove(*_, index=index):
                self.document.remove_device(index)
                self.refresh_settings()
                self.changed()

            remove.connect("clicked", on_remove)
            remove_row.add_suffix(remove)
            expander.add_row(remove_row)
            group.add(expander)
        return group

    def _config_group(self):
        config = self.document.config(self.config_name)
        group = Adw.PreferencesGroup(title=f"Configuration “{self.config_name}”")

        brightness = Adw.SpinRow.new_with_range(0, 10, 1)
        brightness.set_title("Brightness")
        brightness.set_subtitle("Screen and button brightness, 0–10")
        brightness.set_value(int(config.get("brightness", 10)))

        def on_brightness(spin, _):
            self.document.set_value(config, "brightness", int(spin.get_value()))
            self.changed()

        brightness.connect("notify::value", on_brightness)
        group.add(brightness)

        partial = Adw.SwitchRow(
            title="Partial repaint",
            subtitle="Send only changed screen areas. Turn off if keys stop updating.",
            active=bool(config.get("partial_repaint", True)),
        )

        def on_partial(switch, _):
            if switch.get_active():
                self.document.set_value(config, "partial_repaint", None, remove_if_empty=True)
            else:
                self.document.set_value(config, "partial_repaint", False)
            self.changed()

        partial.connect("notify::active", on_partial)
        group.add(partial)

        vibration = Adw.ComboRow(
            title="Vibration",
            subtitle="Short vibration when a screen key is touched",
            model=Gtk.StringList.new(list(VIBRATION_CHOICES)),
        )
        current = config.get("vibration") or "off"
        vibration.set_selected(VIBRATION_CHOICES.index(current) if current in VIBRATION_CHOICES else 0)

        def on_vibration(combo, _):
            value = VIBRATION_CHOICES[combo.get_selected()]
            self.document.set_value(config, "vibration", None if value == "off" else value, remove_if_empty=True)
            self.changed()

        vibration.connect("notify::selected", on_vibration)
        group.add(vibration)

        idle = Adw.SpinRow.new_with_range(0, 3600, 30)
        idle.set_title("Dim after")
        idle.set_subtitle("Seconds without use before the screen dims and the buttons go dark; 0 never")
        idle.set_value(int(config.get("idle_timeout", 0) or 0))

        def on_idle(spin, _):
            value = int(spin.get_value())
            self.document.set_value(config, "idle_timeout", value or None, remove_if_empty=True)
            self.changed()

        idle.connect("notify::value", on_idle)
        group.add(idle)

        idle_brightness = Adw.SpinRow.new_with_range(0, 10, 1)
        idle_brightness.set_title("Dimmed brightness")
        idle_brightness.set_subtitle("Brightness while dimmed; touching anything restores it")
        idle_brightness.set_value(int(config.get("idle_brightness", 0)))

        def on_idle_brightness(spin, _):
            value = int(spin.get_value())
            self.document.set_value(config, "idle_brightness", value or None, remove_if_empty=True)
            self.changed()

        idle_brightness.connect("notify::value", on_idle_brightness)
        group.add(idle_brightness)
        return group

    # saving

    def save(self) -> bool:
        try:
            self.document.save()
        except (OSError, tomllib.TOMLDecodeError) as error:
            self.toast(f"Not saved: {error}", timeout=0)
            return False
        self.changed()
        if self.service.running:
            self.toast(
                "Saved. Restart lppy to use the new configuration.",
                timeout=8,
                button="Restart lppy",
                on_button=self.service.restart,
            )
        else:
            self.toast(f"Saved {self.document.path}")
        return True

    def quit_application(self):
        """Quit the editor (the Quit item of the tray menu), asking about unsaved changes first."""
        self._quitting = True
        self.present()
        self.close()

    def _on_close_request(self, *_):
        # Closing the window only hides it in the tray; the editor quits from the tray menu.
        # Unsaved changes stay in the hidden window. Without a tray the window could not be
        # shown again, so closing quits.
        if self.tray_available and not self._quitting:
            self.set_visible(False)
            return True
        if not self.document.dirty or self._closing_confirmed:
            self.get_application().quit()
            return False
        dialog = Adw.AlertDialog(heading="Save changes?", body="The configuration has unsaved changes.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("discard", "Discard")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_dialog, response):
            if response == "discard" or (response == "save" and self.save()):
                self._closing_confirmed = True
                self.close()
            else:
                self._quitting = False  # cancelled: closing hides the window again

        dialog.connect("response", on_response)
        dialog.present(self)
        return True


# A search list shows at most this many rows; typing narrows it down.
SEARCH_LIMIT = 150


def highlight(text: str, positions) -> str:
    """Pango markup of `text` with the characters at `positions` in bold."""
    positions = set(positions)
    return "".join(
        f"<b>{GLib.markup_escape_text(char)}</b>" if index in positions else GLib.markup_escape_text(char)
        for index, char in enumerate(text or "")
    )


# Tables of older versions that plugins still read.
LEGACY_TABLES = {
    "Settings “rest.homeassistant”": "Older place of the homeassistant token, used while its Token is empty",
}


def iter_tables(table, prefix, path=()):
    """Yield (title, table) for every table holding scalar values, depth first."""
    for key, value in table.items():
        if isinstance(value, dict):
            sub_path = path + (key,)
            if any(not isinstance(item, dict) for item in value.values()):
                yield f"{prefix} “{'.'.join(sub_path)}”", value
            yield from iter_tables(value, prefix, sub_path)


def short_repr(value) -> str:
    text = str(value)
    return text if len(text) < 40 else text[:37] + "..."


class ConfigApplication(Adw.Application):
    def __init__(self, path: str | None = None, hidden: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.path = path
        self.hidden = hidden

    def do_activate(self):
        if getattr(self, "window", None):
            self.window.present()  # started again, or shown from the tray
            return
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        document = ConfigDocument(self.path) if self.path else ConfigDocument()
        try:
            document.load()
        except Exception as error:
            dialog = Adw.AlertDialog(heading="Cannot read the configuration", body=str(error))
            dialog.add_response("close", "Close")
            dialog.connect("response", lambda *_: self.quit())
            window = Adw.ApplicationWindow(application=self)
            window.present()
            dialog.present(window)
            return
        action_types, errors = discover_action_types()
        self.service = ServiceMonitor(SERVICE)
        window = ConfigWindow(self, document, action_types, errors, self.service)
        self.window = window
        self._started_service = False
        self.service.connect("changed", self._on_service_changed)
        self.service.connect("error", lambda _service, message: window.toast(f"lppy: {message}", timeout=6))
        self.tray = self._create_tray(window)
        if self.hidden and self.tray:
            # Start in the tray. Without a panel to show the icon the window would be
            # unreachable, so show it if the icon is not registered soon.
            GLib.timeout_add_seconds(TRAY_WAIT_SECONDS, self._show_if_no_tray)
        else:
            window.present()

    def _show_if_no_tray(self):
        if not self.tray.registered:
            self.window.present()
            self.window.toast("No tray to start hidden in, so the window is shown")
        return False

    def _create_tray(self, window):
        def toggle_window():
            if window.get_visible():
                window.set_visible(False)
            else:
                window.present()

        def menu():
            service = self.service
            return [
                MenuItem("Hide window" if window.get_visible() else "Show window", toggle_window),
                MenuItem(separator=True),
                MenuItem(f"lppy: {service.describe()}", enabled=False),
                MenuItem(
                    "Stop lppy" if service.running else "Start lppy",
                    service.stop if service.running else service.start,
                    enabled=service.available,
                ),
                MenuItem("Restart lppy", service.restart, enabled=service.available and service.running),
                MenuItem(separator=True),
                MenuItem("Quit", window.quit_application),
            ]

        try:
            tray = TrayIcon("lppy-config", "lppy", toggle_window, menu)
        except GLib.Error as error:
            window.toast(f"No tray icon: {error.message}")
            return None
        tray.on_registered_changed = window.set_tray_available
        # The menu shows "Show" or "Hide" depending on the window.
        window.connect("notify::visible", lambda *_: tray.menu_changed())
        self.hold()  # keep running while the window is hidden in the tray
        return tray

    def _on_service_changed(self, service):
        window = self.window
        window.update_service()
        if self.tray:
            self.tray.update(status_class(service), f"lppy: {service.describe()}")
        if not self._started_service and service.loaded:
            self._started_service = True
            if service.state in ("inactive", "failed"):
                service.start()
                window.toast("lppy was not running, starting it")

    def do_shutdown(self):
        if getattr(self, "tray", None):
            self.tray.close()
        Adw.Application.do_shutdown(self)


USAGE = """Usage: python -m lppy.gui [--hidden] [path to ldpy.toml]

  --hidden  start in the tray without showing the window (for autostart)
"""


def main():
    import builtins

    if not hasattr(builtins, "ic"):  # plugins print debug output with icecream's ic
        try:
            from icecream import ic

            builtins.ic = ic
        except ImportError:
            builtins.ic = print
    arguments = sys.argv[1:]
    if "-h" in arguments or "--help" in arguments:
        print(USAGE)
        return 0
    hidden = "--hidden" in arguments
    paths = [argument for argument in arguments if argument != "--hidden"]
    if any(path.startswith("-") for path in paths) or len(paths) > 1:
        print(USAGE, file=sys.stderr)
        return 2
    return ConfigApplication(paths[0] if paths else None, hidden).run(sys.argv[:1])


if __name__ == "__main__":
    sys.exit(main())
