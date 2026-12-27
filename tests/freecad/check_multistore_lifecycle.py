# MIT License
# Copyright (c) 2025 sliptonic
# SPDX-License-Identifier: MIT

"""Integration check: activate, quit and crash in the multistore mode.

Runs under FreeCADCmd like check_multistore.py (same assumptions: no server,
a hand-built ``prepared`` dict, a throwaway user home):

    FREECAD_USER_HOME=$(mktemp -d) <build>/bin/FreeCADCmd tests/freecad/check_multistore_lifecycle.py

The last line is ``RESULT: <n> checks, <k> failed``.
"""
import os
import pathlib
import shutil
import tempfile
import traceback

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import freecad
freecad.__path__.append(os.path.join(REPO, "freecad"))

from Path import Preferences
from Path.Tool import camassets
from freecad.Loobric import assetstore, mirrorlock

results = []
CLEAN = (("local", "builtin"), "local")
ACTIVE = (("loobric", "local", "builtin"), "loobric")


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + ((" -- %s" % (detail,)) if not cond else ""))


def prefs():
    return (Preferences.getAssetStoreSearchOrder(),
            Preferences.getAssetStoreWriteStore())


def activate(mirror):
    store = assetstore.MultistoreLoobricAssetStore(
        pathlib.Path(mirror), camassets.user_asset_store, client=None,
        announce=assetstore._announce_asset_changed)
    lock = mirrorlock.MirrorLock(mirror)
    assetstore.begin_activation()
    assetstore.complete({"store": store, "lock": lock, "owns_sync": False,
                         "summary": None})


try:
    am = camassets.cam_assets
    camassets.ensure_assets_initialized(am)
    mirror = tempfile.mkdtemp(prefix="loobric-mirror-")
    os.makedirs(os.path.join(mirror, "Bit"))
    os.makedirs(os.path.join(mirror, "Library"))
    source = os.path.join(Preferences.getBuiltinAssetPath(), "Bit")
    shutil.copy(os.path.join(source, sorted(os.listdir(source))[0]),
                os.path.join(mirror, "Bit", "team-tool.fctb"))
    events = []
    am.add_asset_observer(lambda s, u, a: events.append((s, str(u), a)))

    activate(mirror)
    check("activation announces the mirrored tools",
          events == [("loobric", "toolbit://team-tool", "created")], events)
    events.clear()
    assetstore.deactivate()
    check("deactivation announces the mirrored tools",
          events == [("loobric", "toolbit://team-tool", "deleted")], events)

    activate(mirror)
    assetstore.restore_preferences()                 # the application quits
    check("quit restores the preferences", prefs() == CLEAN, prefs())
    assetstore.deactivate()
    check("deactivate after that changes nothing", prefs() == CLEAN, prefs())

    activate(mirror)
    check("no repair while the store is active",
          not assetstore.release_leftover_preferences() and prefs() == ACTIVE,
          prefs())
    assetstore.deactivate()

    Preferences.setAssetStoreSearchOrder(ACTIVE[0])  # a crash left these
    Preferences.setAssetStoreWriteStore(ACTIVE[1])
    check("leftover preferences are repaired",
          assetstore.release_leftover_preferences() and prefs() == CLEAN,
          prefs())
    am.add_raw("toolbit", "after-crash",
               open(os.path.join(mirror, "Bit", "team-tool.fctb"), "rb").read())
    check("a tool can be saved after the repair",
          am.exists("toolbit://after-crash", store="local"))
    shutil.rmtree(mirror, ignore_errors=True)
except Exception:
    traceback.print_exc()
    results.append(("no exception", False))

failed = [n for n, ok in results if not ok]
print("RESULT: %d checks, %d failed" % (len(results), len(failed)))
