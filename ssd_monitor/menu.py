"""Top-bar menu published with libdbusmenu-glib (no GTK dependency).

The tree is built once; later updates only touch the properties or the
info rows that actually changed, so an open menu does not flicker.
"""

import logging

import gi

gi.require_version("Dbusmenu", "0.4")
from gi.repository import Dbusmenu, GLib  # noqa: E402

from .strings import T  # noqa: E402

log = logging.getLogger(__name__)

MENU_PATH = "/MenuBar"


def _escape(label):
    # dbusmenu treats "_" as a mnemonic marker.
    return label.replace("_", "__")


def _item(label=None, enabled=True):
    item = Dbusmenu.Menuitem.new()
    if label is not None:
        item.property_set(Dbusmenu.MENUITEM_PROP_LABEL, _escape(label))
    if not enabled:
        item.property_set_bool(Dbusmenu.MENUITEM_PROP_ENABLED, False)
    return item


def _separator():
    item = Dbusmenu.Menuitem.new()
    item.property_set(Dbusmenu.MENUITEM_PROP_TYPE, Dbusmenu.CLIENT_TYPES_SEPARATOR)
    return item


class Menu:
    def __init__(self, on_about_to_show, on_refresh, on_open, on_autostart, on_quit):
        self._on_about_to_show = on_about_to_show
        self.server = Dbusmenu.Server.new(MENU_PATH)
        self.root = Dbusmenu.Menuitem.new()
        self.root.connect("about-to-show", self._about_to_show)
        self._info = {}       # mount -> Menuitem
        self._order = []      # mounts in display order

        self._sep1 = _separator()
        self._refresh = self._action(T("menu_refresh"), on_refresh)
        self._open = self._action(T("menu_open"), on_open)
        self._autostart = self._action(T("menu_autostart"), lambda: on_autostart(
            self._autostart.property_get_int(Dbusmenu.MENUITEM_PROP_TOGGLE_STATE)
            != Dbusmenu.MENUITEM_TOGGLE_STATE_CHECKED))
        self._autostart.property_set(Dbusmenu.MENUITEM_PROP_TOGGLE_TYPE,
                                     Dbusmenu.MENUITEM_TOGGLE_CHECK)
        self._autostart.property_set_int(Dbusmenu.MENUITEM_PROP_TOGGLE_STATE,
                                         Dbusmenu.MENUITEM_TOGGLE_STATE_UNCHECKED)
        self._sep2 = _separator()
        self._quit = self._action(T("menu_quit"), on_quit)
        for item in (self._sep1, self._refresh, self._open, self._autostart,
                     self._sep2, self._quit):
            self.root.child_append(item)
        self.server.set_root(self.root)

    def _action(self, label, callback):
        item = _item(label)

        def activated(_item, _timestamp):
            # Run outside the D-Bus dispatch so a slow handler cannot stall it.
            GLib.idle_add(lambda: callback() and False)

        item.connect("item-activated", activated)
        return item

    def _about_to_show(self, _item):
        try:
            self._on_about_to_show()
        except Exception:  # noqa: BLE001 - never let a UI callback kill the menu
            log.exception("about-to-show handler failed")
        return False

    def set_lines(self, lines):
        """lines: list of (mount, text) shown as disabled info rows, in order."""
        mounts = [mount for mount, _ in lines]
        for mount in [m for m in self._order if m not in mounts]:
            self.root.child_delete(self._info.pop(mount))
        for pos, (mount, text) in enumerate(lines):
            label = _escape(text)
            item = self._info.get(mount)
            if item is None:
                item = _item(text, enabled=False)
                self._info[mount] = item
                self.root.child_add_position(item, pos)
            else:
                if item.property_get(Dbusmenu.MENUITEM_PROP_LABEL) != label:
                    item.property_set(Dbusmenu.MENUITEM_PROP_LABEL, label)
                if self.root.get_children().index(item) != pos:
                    self.root.child_reorder(item, pos)
        self._order = mounts

    def set_autostart(self, enabled):
        state = (Dbusmenu.MENUITEM_TOGGLE_STATE_CHECKED if enabled
                 else Dbusmenu.MENUITEM_TOGGLE_STATE_UNCHECKED)
        if self._autostart.property_get_int(Dbusmenu.MENUITEM_PROP_TOGGLE_STATE) != state:
            self._autostart.property_set_int(Dbusmenu.MENUITEM_PROP_TOGGLE_STATE, state)

    def destroy(self):
        # libdbusmenu cannot unset the root; the object goes away with the
        # bus connection, so just drop our references.
        self._info.clear()
        self.server = None
