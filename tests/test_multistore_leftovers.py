# MIT License
# Copyright (c) 2025 sliptonic
# SPDX-License-Identifier: MIT

"""Preferences that a session left behind (a crash skips deactivation).

A leftover ``loobric`` write store makes every tool save fail while the
store is not registered. ``release_leftovers`` repairs that before use.
Assumption: the caller makes sure that the store is not active.
"""
from freecad.Loobric import multistore


class Prefs:
    """In-memory stand-in for the four Path.Preferences accessors."""

    def __init__(self, order, write):
        self.order, self.write, self.sets = tuple(order), write, 0

    def getAssetStoreSearchOrder(self):
        return self.order

    def setAssetStoreSearchOrder(self, order):
        self.order, self.sets = tuple(order), self.sets + 1

    def getAssetStoreWriteStore(self):
        return self.write

    def setAssetStoreWriteStore(self, store):
        self.write, self.sets = store, self.sets + 1


def test_leftovers_are_removed():
    prefs = Prefs(("loobric", "other", "local", "builtin"), "loobric")
    assert multistore.release_leftovers(prefs) is True
    assert prefs.order == ("other", "local", "builtin")
    assert prefs.write == "local"


def test_leftover_in_only_one_preference():
    prefs = Prefs(("local", "builtin"), "loobric")
    assert multistore.release_leftovers(prefs) is True
    assert (prefs.order, prefs.write) == (("local", "builtin"), "local")
    prefs = Prefs(("loobric", "local"), "other")
    assert multistore.release_leftovers(prefs) is True
    assert (prefs.order, prefs.write) == (("local",), "other")


def test_clean_preferences_are_not_written():
    prefs = Prefs(("other", "local"), "other")
    assert multistore.release_leftovers(prefs) is False
    assert prefs.sets == 0
