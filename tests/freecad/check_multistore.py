# MIT License
# Copyright (c) 2025 sliptonic
# SPDX-License-Identifier: MIT

"""Integration check: Loobric multistore mode against a real FreeCAD build.

Runs under FreeCADCmd (no GUI) from a build that has PR #32044. It drives
assetstore.complete()/deactivate() with a hand-built `prepared` dict (no
server: the store rides along, so no worker starts), and replaces
mirrorsync.refresh_mirror with a stub that writes one file — the stub
stands in for a server pull.

Not collected by pytest (the name does not start with ``test_``). Run it
with a throwaway user home, so the preference writes stay out of your own
FreeCAD configuration:

    FREECAD_USER_HOME=$(mktemp -d) <build>/bin/FreeCADCmd tests/freecad/check_multistore.py

The last line is ``RESULT: <n> checks, <k> failed``.
"""
import json
import pathlib
import os
import shutil
import sys
import tempfile
import traceback

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import freecad
freecad.__path__.append(os.path.join(REPO, "freecad"))

from Path import Preferences
from Path.Tool import camassets
from freecad.Loobric import assetstore, mirrorlock, mirrorsync, multistore

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (("  -- %s" % detail) if detail and not cond else ""))


try:
    am = camassets.cam_assets
    camassets.ensure_assets_initialized(am)          # seed "local" as FreeCAD does

    check("feature detection finds the multistore API", assetstore.multistore_available())

    Preferences.setAssetStoreSearchOrder("local,builtin")
    Preferences.setAssetStoreWriteStore("local")

    mirror = tempfile.mkdtemp(prefix="loobric-mirror-")
    os.makedirs(os.path.join(mirror, "Bit"))
    os.makedirs(os.path.join(mirror, "Library"))
    stock_bits = sorted(os.listdir(os.path.join(Preferences.getBuiltinAssetPath(), "Bit")))
    stock = stock_bits[0]
    src = os.path.join(Preferences.getBuiltinAssetPath(), "Bit", stock)
    shutil.copy(src, os.path.join(mirror, "Bit", stock))           # same id as a stock tool
    data = json.load(open(src))
    data["name"] = "Server-only tool"
    json.dump(data, open(os.path.join(mirror, "Bit", "server-only.fctb"), "w"))

    events = []
    am.add_asset_observer(lambda s, u, a: events.append((s, str(u), a)))

    store = assetstore.MultistoreLoobricAssetStore(
        pathlib.Path(mirror), camassets.user_asset_store, client=None,
        announce=assetstore._announce_asset_changed)
    lock = mirrorlock.MirrorLock(mirror)
    lock.acquire()
    assetstore.begin_activation()
    assetstore.complete({"store": store, "lock": lock, "owns_sync": False, "summary": None})

    check("store registered as 'loobric'", am.stores.get("loobric") is store)
    check("'local' is still the stock FileStore", am.stores.get("local") is camassets.user_asset_store)
    check("search order is loobric,local,builtin",
          Preferences.getAssetStoreSearchOrder() == ("loobric", "local", "builtin"),
          Preferences.getAssetStoreSearchOrder())
    check("write store is loobric", Preferences.getAssetStoreWriteStore() == "loobric")

    attributed = dict((u.asset_id, s) for u, s in am.list_assets_attributed("toolbit"))
    stock_id = stock[:-len(".fctb")]
    check("server-only tool listed from loobric", attributed.get("server-only") == "loobric", attributed.get("server-only"))
    check("shared id shadowed by loobric (first wins)", attributed.get(stock_id) == "loobric", attributed.get(stock_id))
    local_only = [i for i, s in attributed.items() if s == "local"]
    check("local-only tools stay visible behind loobric", len(local_only) > 0, len(local_only))

    shapes = am.list_assets_attributed("toolbitshape")
    check("no shape is attributed to loobric", shapes and all(s != "loobric" for _u, s in shapes),
          [s for _u, s in shapes][:5])
    shape_uri = shapes[0][0]
    check("a shape still resolves through the search order", am.get_raw(shape_uri) is not None)

    # a new tool written with store=None lands in the mirror
    raw = open(src, "rb").read()
    am.add_raw("toolbit", "new-from-ui", raw)
    check("new toolbit written to the mirror", os.path.exists(os.path.join(mirror, "Bit", "new-from-ui.fctb")))

    # a new shape written with store=None goes to the local FileStore, not the mirror
    shape_raw = am.get_raw(shape_uri)
    am.add_raw("toolbitshape", "loobric-test-shape", shape_raw)
    local_shape = os.path.join(str(camassets.user_asset_store._base_dir), "Tools", "Shape", "loobric-test-shape.fcstd")
    check("new shape written to the local store", os.path.exists(local_shape))
    check("no Shape dir in the mirror", not os.path.exists(os.path.join(mirror, "Shape")))
    os.remove(local_shape)

    # a reconcile that pulls a file announces it
    def fake_refresh(mirror_dir, client, log=None, read_only=False):
        json.dump(data, open(os.path.join(str(mirror_dir), "Bit", "pulled.fctb"), "w"))
        os.remove(os.path.join(str(mirror_dir), "Bit", "server-only.fctb"))
        return {"held": []}
    mirrorsync.refresh_mirror = fake_refresh
    events.clear()
    store.reconcile()
    check("reconcile announces created + deleted",
          ("loobric", "toolbit://pulled", "created") in events
          and ("loobric", "toolbit://server-only", "deleted") in events, events)

    assetstore.deactivate()
    check("deactivate removes the loobric store", "loobric" not in am.stores)
    check("deactivate restores the search order",
          Preferences.getAssetStoreSearchOrder() == ("local", "builtin"), Preferences.getAssetStoreSearchOrder())
    check("deactivate restores the write store", Preferences.getAssetStoreWriteStore() == "local")
    check("local store untouched after deactivate", am.stores.get("local") is camassets.user_asset_store)
    shutil.rmtree(mirror, ignore_errors=True)
except Exception:
    traceback.print_exc()
    results.append(("no exception", False))

failed = [n for n, ok in results if not ok]
print("RESULT: %d checks, %d failed" % (len(results), len(failed)))
