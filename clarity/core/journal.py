"""The operation journal: crash recovery, history, undo, and emptying Holding and Quarantine."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

from .db import Database
from .fsops import batch_label, holding_dir, list_tree, move, remove_empty_dirs
from .scan import HOLDING_DIR, QUARANTINE_DIR, TMP_PREFIX, rescan_paths

UNFINISHED = ("planned", "writing", "verified", "original_held")


def _set(db, op_id, state, **cols):
    sets, vals = ["state=?"], [state]
    for k, v in cols.items():
        sets.append(f"{k}=?")
        vals.append(v)
    vals.append(op_id)
    db.execute(f"UPDATE operations SET {', '.join(sets)} WHERE id=?", vals)


def _exists(p):
    return bool(p) and os.path.exists(p)


def _remove_tmp(p):
    if _exists(p) and os.path.basename(p).startswith(TMP_PREFIX):
        try:
            os.remove(p)
        except OSError:
            pass


def recover(db: Database) -> list[str]:
    """Finish or roll back anything interrupted. Returns plain-English notes of what was done."""
    notes = []
    for op in db.query(f"SELECT * FROM operations WHERE state IN ({','.join('?' * len(UNFINISHED))}) ORDER BY id",
                       UNFINISHED):
        src, tmp, final, held = op["src_path"], op["tmp_path"], op["final_path"], op["held_path"]
        name = os.path.basename(src)
        kind, state = op["kind"], op["state"]
        try:
            if kind in ("rewrite", "copy_out"):
                if state in ("planned", "writing"):
                    _remove_tmp(tmp)
                    _set(db, op["id"], "rolled_back", error="Interrupted before the new file was finished",
                         finished_at=time.time())
                    notes.append(f"{name}: an interrupted clean-up was rolled back; the original is untouched.")
                    continue
                if kind == "copy_out":
                    if _exists(tmp) and not _exists(final):
                        os.replace(tmp, final)
                    _set(db, op["id"], "done", finished_at=time.time())
                    notes.append(f"{name}: a verified copy was finished.")
                    continue
                # rewrite, state verified or original_held
                if not _exists(src) and not held:
                    # The original moved to Holding but the journal hadn't recorded where yet: find it.
                    held = _find_in_holding(db, op)
                    if held:
                        db.execute("UPDATE operations SET held_path=? WHERE id=?", (held, op["id"]))
                if _exists(src) and not (_exists(held)):
                    # Original never moved (or the new file already sits at the same path and the
                    # original is safe in Holding is handled below). Discard the verified temp and roll back.
                    if os.path.normcase(src) == os.path.normcase(final or "") and op["out_size"] and \
                            os.path.getsize(src) == op["out_size"] and not _exists(tmp):
                        _set(db, op["id"], "done", finished_at=time.time())
                        continue
                    _remove_tmp(tmp)
                    _set(db, op["id"], "rolled_back", error="Interrupted before the original was moved",
                         finished_at=time.time())
                    notes.append(f"{name}: an interrupted clean-up was rolled back; the original is untouched.")
                    continue
                if _exists(held):
                    if _exists(tmp):
                        os.replace(tmp, final)  # the verified new file goes into place
                        _set(db, op["id"], "done", finished_at=time.time())
                        notes.append(f"{name}: an interrupted clean-up was completed (the file had already passed its checks).")
                    elif _exists(final) and (not op["out_size"] or os.path.getsize(final) == op["out_size"]):
                        _set(db, op["id"], "done", finished_at=time.time())
                    else:
                        move(held, src)
                        _set(db, op["id"], "rolled_back", error="Interrupted; original restored", finished_at=time.time())
                        notes.append(f"{name}: an interrupted clean-up was rolled back and the original restored.")
            elif kind in ("quarantine", "rename"):
                target = held if kind == "quarantine" else final
                if _exists(target) and not _exists(src):
                    _set(db, op["id"], "done", finished_at=time.time())
                else:
                    _set(db, op["id"], "rolled_back", finished_at=time.time())
        except OSError as e:
            notes.append(f"{name}: couldn't finish recovering ({e}). Nothing was deleted; check Holding.")
    # Stray temp files from a hard crash (e.g. power loss) where the journal row never got its temp path.
    return notes


def _find_in_holding(db: Database, op) -> str | None:
    batch = db.one("SELECT * FROM batches WHERE id=?", (op["batch_id"],))
    if not batch or batch["root_id"] is None:
        return None
    root = db.root_path(batch["root_id"])
    base = os.path.join(root, HOLDING_DIR)
    rel = os.path.relpath(op["src_path"], root)
    if not os.path.isdir(base):
        return None
    for label in sorted(os.listdir(base), reverse=True):
        cand = os.path.join(base, label, rel)
        if os.path.exists(cand) and os.path.getsize(cand) == op["src_size"]:
            return cand
    return None


# ---------------------------------------------------------------------------------------------------
# History and undo
# ---------------------------------------------------------------------------------------------------

@dataclass
class BatchInfo:
    id: int
    kind: str
    label: str
    created_at: float
    undone_at: float | None
    done: int
    failed: int
    skipped: int
    undoable: bool


def history(db: Database, root_id: int | None = None) -> list[BatchInfo]:
    q = "SELECT * FROM batches" + (" WHERE root_id=?" if root_id else "") + " ORDER BY id DESC LIMIT 500"
    out = []
    for b in db.query(q, (root_id,) if root_id else ()):
        counts = {r["state"]: r["n"] for r in db.query(
            "SELECT state, COUNT(*) n FROM operations WHERE batch_id=? GROUP BY state", (b["id"],))}
        done = counts.get("done", 0)
        out.append(BatchInfo(b["id"], b["kind"], b["label"] or b["kind"], b["created_at"], b["undone_at"], done,
                             counts.get("failed", 0) + counts.get("rolled_back", 0), counts.get("skipped", 0),
                             undoable=bool(done) and not b["undone_at"] and b["kind"] != "purge"))
    return out


def batch_ops(db: Database, batch_id: int):
    return db.query("SELECT * FROM operations WHERE batch_id=? ORDER BY id", (batch_id,))


def undo_batch(db: Database, batch_id: int) -> list[str]:
    """Reverse every finished operation in a batch, newest first. Returns notes (problems, if any)."""
    batch = db.one("SELECT * FROM batches WHERE id=?", (batch_id,))
    if not batch or batch["undone_at"]:
        return ["Already undone."]
    root = db.root_path(batch["root_id"]) if batch["root_id"] else None
    label = batch_label() + " (undo)"
    notes = []
    touched = []
    emptied: set[str] = set()
    for op in reversed(batch_ops(db, batch_id)):
        if op["state"] != "done":
            continue
        src, final, held = op["src_path"], op["final_path"], op["held_path"]
        try:
            if op["kind"] == "rewrite":
                if not _exists(held):
                    notes.append(f"{os.path.basename(src)}: the original is no longer in Holding, so this one can't be undone.")
                    continue
                if _exists(final):
                    # The cleaned file isn't deleted either; it goes to Holding beside the undo.
                    aside = os.path.join(holding_dir(root, label), "Cleaned versions", os.path.relpath(final, root))
                    move(final, aside)
                dest = src if not _exists(src) else _alt(src)
                move(held, dest)
                touched += [dest, final]
            elif op["kind"] == "copy_out":
                if _exists(final) and root:
                    aside = os.path.join(holding_dir(root, label), "Removed copies", os.path.basename(final))
                    move(final, aside)
            elif op["kind"] == "rename":
                if _exists(final):
                    dest = src if not _exists(src) else _alt(src)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    os.rename(final, dest)
                    touched += [dest, final]
                    if root and os.path.dirname(final) != os.path.dirname(dest):
                        emptied.add(os.path.dirname(final))
            elif op["kind"] == "quarantine":
                if _exists(held):
                    dest = src if not _exists(src) else _alt(src)
                    move(held, dest)
                    touched.append(dest)
                else:
                    notes.append(f"{os.path.basename(src)}: no longer in Quarantine.")
                    continue
            _set(db, op["id"], "undone", undone_at=time.time())
        except OSError as e:
            notes.append(f"{os.path.basename(src)}: couldn't undo ({e}).")
    db.execute("UPDATE batches SET undone_at=? WHERE id=?", (time.time(), batch_id))
    if root:
        for p in touched:
            if p:
                db.execute("DELETE FROM files WHERE path=?", (p,))
        try:
            rescan_paths(db, root, [p for p in touched if p and os.path.exists(p)])
        except Exception:
            pass
        for folder in (HOLDING_DIR, QUARANTINE_DIR):
            remove_empty_dirs(os.path.join(root, folder))
        from .sanitize import _remove_empty_up_to
        for d in sorted(emptied, key=len, reverse=True):
            _remove_empty_up_to(d, root)
    return notes


def _alt(path: str) -> str:
    stem, ext = os.path.splitext(path)
    from .fsops import unique_path
    return unique_path(f"{stem} (restored){ext}")


# ---------------------------------------------------------------------------------------------------
# Holding and Quarantine
# ---------------------------------------------------------------------------------------------------

@dataclass
class HeldItem:
    path: str
    size: int
    area: str            # holding | quarantine
    original_path: str | None
    op_id: int | None
    reason: str


def held_items(db: Database, root: str) -> list[HeldItem]:
    items = []
    known = {}
    for op in db.query("SELECT * FROM operations WHERE held_path IS NOT NULL AND state='done'"):
        known[os.path.normcase(op["held_path"])] = op
    for area, folder in (("holding", HOLDING_DIR), ("quarantine", QUARANTINE_DIR)):
        base = os.path.join(root, folder)
        if not os.path.isdir(base):
            continue
        for p, size in list_tree(base):
            op = known.get(os.path.normcase(p))
            reason = ""
            if op is not None:
                d = json.loads(op["detail"] or "{}")
                reason = d.get("reason") or ("Original kept after a clean-up" if area == "holding" else "Duplicate")
            elif area == "holding":
                reason = "Set aside by an undo"
            items.append(HeldItem(p, size, area, op["src_path"] if op is not None else None,
                                  op["id"] if op is not None else None, reason))
    return items


def restore_items(db: Database, root: str, items: list[HeldItem]) -> list[str]:
    """Put held or quarantined files back where they came from (or beside it, if that spot is taken)."""
    notes = []
    touched = []
    for it in items:
        if not _exists(it.path):
            continue
        dest = it.original_path or os.path.join(root, os.path.basename(it.path))
        if _exists(dest):
            dest = _alt(dest)
        try:
            move(it.path, dest)
            touched.append(dest)
            if it.op_id:
                op = db.one("SELECT * FROM operations WHERE id=?", (it.op_id,))
                if op and op["kind"] == "quarantine":
                    _set(db, it.op_id, "undone", undone_at=time.time())
        except OSError as e:
            notes.append(f"{os.path.basename(it.path)}: {e}")
    rescan_paths(db, root, touched)
    for folder in (HOLDING_DIR, QUARANTINE_DIR):
        remove_empty_dirs(os.path.join(root, folder))
    return notes


def purge_items(db: Database, root: str, items: list[HeldItem], confirmed: bool) -> tuple[int, int, list[str]]:
    """Permanently delete files in Holding or Quarantine. Only ever called after the person confirms in the app.

    Refuses anything outside the two Clarity folders. Returns (files deleted, bytes freed, problems)."""
    if not confirmed:
        raise PermissionError("Permanent deletion needs confirmation.")
    allowed = [os.path.normcase(os.path.realpath(os.path.join(root, d))) + os.sep for d in (HOLDING_DIR, QUARANTINE_DIR)]
    cur = db.execute("INSERT INTO batches(root_id, kind, label, created_at) VALUES (?,?,?,?)",
                     (db.root_id(root), "purge", "Deleted permanently", time.time()))
    batch_id = cur.lastrowid
    n, freed, notes = 0, 0, []
    for it in items:
        p = os.path.normcase(os.path.realpath(it.path))
        if os.path.islink(it.path) or not any(p.startswith(a) for a in allowed):
            notes.append(f"{os.path.basename(it.path)}: refused (not in Holding or Quarantine).")
            continue
        try:
            size = os.path.getsize(it.path)
            os.remove(it.path)
            db.execute("INSERT INTO operations(batch_id, kind, state, src_path, src_size, detail, created_at, finished_at)"
                       " VALUES (?,?,?,?,?,?,?,?)", (batch_id, "purge", "done", it.path, size,
                                                     json.dumps({"original": it.original_path}), time.time(), time.time()))
            n += 1
            freed += size
        except OSError as e:
            notes.append(f"{os.path.basename(it.path)}: {e}")
    db.execute("UPDATE batches SET finished_at=? WHERE id=?", (time.time(), batch_id))
    for folder in (HOLDING_DIR, QUARANTINE_DIR):
        remove_empty_dirs(os.path.join(root, folder))
    return n, freed, notes
