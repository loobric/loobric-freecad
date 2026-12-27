# MIT License
# Copyright (c) 2025 sliptonic
# SPDX-License-Identifier: MIT

"""Tests for the multistore helpers (multistore).

The assumptions under test:

- The multistore API is detected by FEATURE (the manager has
  ``notify_asset_changed`` and the preferences module has the search-order
  and write-store accessors), never by a version string.
- Activation puts ``loobric`` first in the search order exactly once, keeps
  every other store in its relative order, and makes ``loobric`` the write
  store. It returns the write store to restore later.
- Deactivation removes ``loobric`` from the search order and restores the
  prior write store — but never overwrites a write store the user changed
  while Loobric was active, and never restores ``loobric`` itself (the
  leftover of a crash).
- A mirror snapshot plus a diff of two snapshots names exactly the tool
  assets a reconcile created, updated, or deleted, so the store can
  announce them through ``notify_asset_changed``.

FakePreferences is a dict-backed stand-in for ``Path.Preferences``. It
assumes the upstream semantics verified on FreeCAD main (2026-12-15): an
unset search order reads as ``("local", "builtin")`` and an unset write
store reads as ``"local"``.
"""

from freecad.Loobric import multistore


class FakePreferences:
    """Dict-backed ``Path.Preferences`` stand-in (see the module docstring)."""

    def __init__(self, order="", write=""):
        self.order = order
        self.write = write

    def getAssetStoreSearchOrder(self, default=None):
        stores = [s.strip() for s in self.order.split(",") if s.strip()]
        if stores:
            return tuple(stores)
        return default if default is not None else ("local", "builtin")

    def setAssetStoreSearchOrder(self, stores):
        self.order = stores if isinstance(stores, str) else ",".join(stores)

    def getAssetStoreWriteStore(self, default="local"):
        return self.write or default

    def setAssetStoreWriteStore(self, store):
        self.write = store


class ManagerWithApi:
    def notify_asset_changed(self, store_name, uri, action):
        pass


class ManagerWithoutApi:
    pass


class PreferencesWithoutApi:
    pass


# -- feature detection ------------------------------------------------------

def test_detects_the_multistore_api_by_feature():
    assert multistore.has_multistore_api(ManagerWithApi(), FakePreferences())


def test_no_api_on_the_manager_means_legacy_mode():
    assert not multistore.has_multistore_api(ManagerWithoutApi(),
                                             FakePreferences())


def test_no_api_on_the_preferences_means_legacy_mode():
    assert not multistore.has_multistore_api(ManagerWithApi(),
                                             PreferencesWithoutApi())


# -- search order -------------------------------------------------------------

def test_search_order_with_puts_loobric_first():
    assert multistore.search_order_with(("local", "builtin")) == (
        "loobric", "local", "builtin")


def test_search_order_with_is_idempotent_and_moves_loobric_to_the_front():
    assert multistore.search_order_with(("local", "loobric", "builtin")) == (
        "loobric", "local", "builtin")
    once = multistore.search_order_with(("local", "builtin"))
    assert multistore.search_order_with(once) == once


def test_search_order_with_keeps_other_addon_stores_in_order():
    assert multistore.search_order_with(("other", "local", "builtin")) == (
        "loobric", "other", "local", "builtin")


def test_search_order_without_removes_only_loobric():
    assert multistore.search_order_without(
        ("loobric", "other", "local", "builtin")) == (
        "other", "local", "builtin")


def test_search_order_without_never_returns_an_empty_order():
    assert multistore.search_order_without(("loobric",)) == (
        "local", "builtin")


# -- write store --------------------------------------------------------------

def test_restore_the_prior_write_store():
    assert multistore.write_store_to_restore("loobric", "other") == "other"


def test_keep_a_write_store_the_user_changed_while_active():
    assert multistore.write_store_to_restore("local", "other") == "local"


def test_never_restore_loobric_itself():
    assert multistore.write_store_to_restore("loobric", "loobric") == "local"
    assert multistore.write_store_to_restore("loobric", None) == "local"


# -- activate / deactivate round trip ----------------------------------------

def test_activate_sets_order_and_write_store_and_returns_the_prior():
    prefs = FakePreferences(order="local,builtin", write="local")
    prior = multistore.activate_preferences(prefs)
    assert prior == "local"
    assert prefs.getAssetStoreSearchOrder() == ("loobric", "local", "builtin")
    assert prefs.getAssetStoreWriteStore() == "loobric"


def test_activate_then_deactivate_restores_the_user_values():
    prefs = FakePreferences(order="other,local,builtin", write="other")
    prior = multistore.activate_preferences(prefs)
    multistore.deactivate_preferences(prefs, prior)
    assert prefs.getAssetStoreSearchOrder() == ("other", "local", "builtin")
    assert prefs.getAssetStoreWriteStore() == "other"


def test_activate_on_unset_preferences_uses_the_upstream_defaults():
    prefs = FakePreferences()
    prior = multistore.activate_preferences(prefs)
    assert prior == "local"
    assert prefs.getAssetStoreSearchOrder() == ("loobric", "local", "builtin")


def test_activate_after_a_crash_does_not_remember_loobric_as_prior():
    """A crash skips deactivate: the preferences still name loobric."""
    prefs = FakePreferences(order="loobric,local,builtin", write="loobric")
    prior = multistore.activate_preferences(prefs)
    assert prior == "local"
    assert prefs.getAssetStoreSearchOrder() == ("loobric", "local", "builtin")
    multistore.deactivate_preferences(prefs, prior)
    assert prefs.getAssetStoreSearchOrder() == ("local", "builtin")
    assert prefs.getAssetStoreWriteStore() == "local"


# -- change announcements -----------------------------------------------------

def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_snapshot_lists_only_mirror_tool_files(tmp_path):
    _write(tmp_path, "Bit/a.fctb", "{}")
    _write(tmp_path, "Library/lib.fctl", "{}")
    _write(tmp_path, "Bit/notes.txt", "x")
    _write(tmp_path, ".trash/1/Bit/old.fctb", "{}")
    snap = multistore.tool_snapshot(tmp_path)
    assert sorted(snap) == [("toolbit", "a"), ("toolbitlibrary", "lib")]


def test_snapshot_of_a_missing_mirror_is_empty(tmp_path):
    assert multistore.tool_snapshot(tmp_path / "nope") == {}


def test_snapshot_changes_names_created_updated_and_deleted(tmp_path):
    _write(tmp_path, "Bit/same.fctb", "1")
    _write(tmp_path, "Bit/edit.fctb", "1")
    _write(tmp_path, "Bit/gone.fctb", "1")
    before = multistore.tool_snapshot(tmp_path)
    (tmp_path / "Bit/gone.fctb").unlink()
    _write(tmp_path, "Bit/edit.fctb", "2")
    _write(tmp_path, "Library/new.fctl", "1")
    after = multistore.tool_snapshot(tmp_path)
    assert multistore.snapshot_changes(before, after) == [
        ("toolbit", "edit", "updated"),
        ("toolbit", "gone", "deleted"),
        ("toolbitlibrary", "new", "created"),
    ]


def test_no_changes_between_equal_snapshots(tmp_path):
    _write(tmp_path, "Bit/a.fctb", "1")
    snap = multistore.tool_snapshot(tmp_path)
    assert multistore.snapshot_changes(snap, dict(snap)) == []


def test_asset_uri_string():
    assert multistore.asset_uri("toolbit", "abc") == "toolbit://abc"
