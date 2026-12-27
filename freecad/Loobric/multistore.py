# MIT License
# Copyright (c) 2025 sliptonic
# SPDX-License-Identifier: MIT

"""Pure helpers for the multistore mode of the Loobric asset store.

FreeCAD main (milestone 27.1, PR #32044) lets an addon register its own
asset store under its own name. Reads search the stores in the order of the
``AssetStoreSearchOrder`` preference (the first store wins for one asset
id), and writes go to the ``AssetStoreWriteStore`` preference. Loobric uses
this API when it is present (design decisions D1–D6 and 11):

- the store registers as :data:`STORE_NAME`, not as ``"local"``;
- the search order becomes ``loobric`` first, then the prior order, so the
  server copy wins a collision and the user's local and stock tools stay
  visible behind it;
- the write store becomes ``loobric``, so a new tool goes to the server;
- deactivation removes ``loobric`` from the order and restores the prior
  write store;
- after each reconcile the store announces the tool assets that changed in
  the mirror through ``notify_asset_changed``, so open browsers refresh.

Assumptions:

- The API is detected by feature, never by version: a manager with
  ``notify_asset_changed`` and a preferences module with the four
  search-order / write-store accessors.
- An unset search order reads as :data:`DEFAULT_SEARCH_ORDER` and an unset
  write store as :data:`DEFAULT_WRITE_STORE` (the upstream defaults).
- A crash or an uninstall skips deactivation. The preferences then still
  name ``loobric``; FreeCAD skips the unregistered store on reads and fails
  writes loudly. Restoring the preferences is hygiene, not the safety
  mechanism. The next activation therefore never treats ``loobric`` as the
  prior write store.
- The change announcement compares two content snapshots of the mirror's
  tool files; it needs no knowledge of what the sync engine did.

No FreeCAD imports; runs headless under pytest.
"""

import hashlib
import os

from .mirrorsync import MIRROR_MAPPING

STORE_NAME = "loobric"
DEFAULT_SEARCH_ORDER = ("local", "builtin")
DEFAULT_WRITE_STORE = "local"

_PREFERENCE_API = ("getAssetStoreSearchOrder", "setAssetStoreSearchOrder",
                   "getAssetStoreWriteStore", "setAssetStoreWriteStore")


def has_multistore_api(manager, preferences):
    """True when FreeCAD has the multistore API (feature detection).

    ``manager`` is ``camassets.cam_assets``; ``preferences`` is the
    ``Path.Preferences`` module. Both must have the API: a FreeCAD with
    only one half is treated as legacy (the swap-as-``"local"`` mode)."""
    return (callable(getattr(manager, "notify_asset_changed", None))
            and all(callable(getattr(preferences, name, None))
                    for name in _PREFERENCE_API))


def search_order_with(order, name=STORE_NAME):
    """``order`` with ``name`` first, exactly once; other stores keep their
    relative order."""
    return (name,) + tuple(s for s in order if s != name)


def search_order_without(order, name=STORE_NAME):
    """``order`` without ``name``; never empty (falls back to the upstream
    default, because an empty preference reads as that default anyway)."""
    rest = tuple(s for s in order if s != name)
    return rest or DEFAULT_SEARCH_ORDER


def write_store_to_restore(current, prior, name=STORE_NAME):
    """The write store to set when Loobric deactivates.

    - ``current`` is not ``name``: the user (or another addon) changed it
      while Loobric was active — keep it.
    - otherwise restore ``prior``, unless ``prior`` is missing or is
      ``name`` itself (a crash leftover) — then the upstream default."""
    if current != name:
        return current
    if not prior or prior == name:
        return DEFAULT_WRITE_STORE
    return prior


def activate_preferences(preferences, name=STORE_NAME):
    """Put ``name`` first in the search order and make it the write store.

    Returns the prior write store, for :func:`deactivate_preferences`. A
    prior value equal to ``name`` (a crash leftover) is returned as the
    upstream default instead."""
    prior = preferences.getAssetStoreWriteStore()
    if prior == name:
        prior = DEFAULT_WRITE_STORE
    preferences.setAssetStoreSearchOrder(
        search_order_with(preferences.getAssetStoreSearchOrder(), name))
    preferences.setAssetStoreWriteStore(name)
    return prior


def deactivate_preferences(preferences, prior, name=STORE_NAME):
    """Remove ``name`` from the search order and restore the write store
    per :func:`write_store_to_restore`."""
    preferences.setAssetStoreSearchOrder(
        search_order_without(preferences.getAssetStoreSearchOrder(), name))
    preferences.setAssetStoreWriteStore(
        write_store_to_restore(preferences.getAssetStoreWriteStore(), prior,
                               name))



# Remove a `name` that an earlier session left in the preferences (a crash
# skips deactivation). Call only while the store is NOT active. Returns True
# when something was repaired. The prior write store is not known any more,
# so the upstream default replaces it.
def release_leftovers(preferences, name=STORE_NAME):
    if (name not in preferences.getAssetStoreSearchOrder()
            and preferences.getAssetStoreWriteStore() != name):
        return False
    deactivate_preferences(preferences, None, name)
    return True


# -- change announcements -----------------------------------------------------

def _layout():
    """(asset_type, subdir, extension) for each mapped tool asset type."""
    result = []
    for asset_type, pattern in MIRROR_MAPPING.items():
        subdir, filename = pattern.split("/", 1)
        result.append((asset_type, subdir,
                       filename.replace("{asset_id}", "")))
    return result


def tool_snapshot(mirror_dir):
    """``{(asset_type, asset_id): sha1}`` for every tool file in the mirror.

    Only the :data:`mirrorsync.MIRROR_MAPPING` layout counts (``.trash/``
    and unrelated files are ignored). A missing mirror is an empty
    snapshot."""
    snapshot = {}
    for asset_type, subdir, ext in _layout():
        folder = os.path.join(str(mirror_dir), subdir)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for filename in names:
            if not filename.endswith(ext):
                continue
            try:
                with open(os.path.join(folder, filename), "rb") as f:
                    digest = hashlib.sha1(f.read()).hexdigest()
            except OSError:
                continue
            snapshot[(asset_type, filename[:-len(ext)])] = digest
    return snapshot


def snapshot_changes(before, after):
    """Sorted ``[(asset_type, asset_id, action)]`` between two snapshots;
    ``action`` is ``"created"``, ``"updated"`` or ``"deleted"`` (the
    vocabulary of ``notify_asset_changed``)."""
    changes = []
    for key in set(before) | set(after):
        if key not in before:
            changes.append(key + ("created",))
        elif key not in after:
            changes.append(key + ("deleted",))
        elif before[key] != after[key]:
            changes.append(key + ("updated",))
    return sorted(changes)


def asset_uri(asset_type, asset_id):
    """The CAM asset URI string, ``<asset_type>://<asset_id>``."""
    return "%s://%s" % (asset_type, asset_id)
