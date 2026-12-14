package org.clarity.app

import android.content.ContentResolver
import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Names and sorts movies and episodes inside one folder the person picked, through Android's document access.
 * Every move is written to a journal before it happens, by path inside that folder, so Undo can put each file
 * back even after a restart. Nothing is deleted except folders a move left empty, and Undo makes those again.
 */
class Library(private val context: Context) {
    private val resolver: ContentResolver get() = context.contentResolver
    private val prefs = context.getSharedPreferences("clarity", Context.MODE_PRIVATE)
    private val journalFile = File(context.filesDir, "last-rename.json")

    data class Doc(val id: String, val name: String, val mime: String) {
        val isDir get() = mime == Document.MIME_TYPE_DIR
    }

    private data class Planned(val from: List<String>, val to: List<String>, val label: String,
                               val subs: List<Pair<String, String>>)

    private var plan: List<Planned> = emptyList()

    var tree: Uri?
        get() = prefs.getString("tree", null)?.let(Uri::parse)
        set(value) { prefs.edit().putString("tree", value?.toString()).apply() }

    fun canUndo(): Boolean = journalFile.exists()

    fun folderName(): String? = tree?.let { t -> runCatching { nameOf(t, rootId(t)) }.getOrNull() }

    private fun rootId(t: Uri) = DocumentsContract.getTreeDocumentId(t)
    private fun docUri(t: Uri, id: String) = DocumentsContract.buildDocumentUriUsingTree(t, id)

    private fun nameOf(t: Uri, id: String): String =
        resolver.query(docUri(t, id), arrayOf(Document.COLUMN_DISPLAY_NAME), null, null, null)!!.use {
            it.moveToFirst(); it.getString(0)
        }

    private fun children(t: Uri, id: String): List<Doc> {
        val out = mutableListOf<Doc>()
        val uri = DocumentsContract.buildChildDocumentsUriUsingTree(t, id)
        resolver.query(uri, arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE),
            null, null, null)?.use { c ->
            while (c.moveToNext()) out.add(Doc(c.getString(0), c.getString(1) ?: "", c.getString(2) ?: ""))
        }
        return out
    }

    /** The document at a path inside the picked folder, or null. */
    private fun find(t: Uri, path: List<String>): Doc? {
        var cur = Doc(rootId(t), "", Document.MIME_TYPE_DIR)
        for (seg in path) cur = children(t, cur.id).firstOrNull { it.name == seg } ?: return null
        return cur
    }

    /** Makes the folders on a path that don't exist yet and says which ones it made. */
    private fun ensureDir(t: Uri, path: List<String>, made: MutableList<List<String>>): String {
        var id = rootId(t)
        for (i in path.indices) {
            val seg = path[i]
            val found = children(t, id).firstOrNull { it.name == seg }
            id = if (found != null) {
                if (!found.isDir) error("A file named $seg is in the way")
                found.id
            } else {
                val uri = DocumentsContract.createDocument(resolver, docUri(t, id), Document.MIME_TYPE_DIR, seg)
                    ?: error("Android couldn't make the folder $seg")
                made.add(path.subList(0, i + 1).toList())
                DocumentsContract.getDocumentId(uri)
            }
        }
        return id
    }

    /** Moves one file from one path to another inside the picked folder. */
    private fun moveOne(t: Uri, from: List<String>, to: List<String>, made: MutableList<List<String>>) {
        val doc = find(t, from) ?: error("It isn't where it was anymore")
        val fromParent = find(t, from.dropLast(1))!!.id
        val toParent = ensureDir(t, to.dropLast(1), made)
        if (to != from && find(t, to) != null) error("Something named ${to.last()} is already there")
        var uri = docUri(t, doc.id)
        if (fromParent != toParent) {
            uri = DocumentsContract.moveDocument(resolver, uri, docUri(t, fromParent), docUri(t, toParent))
                ?: error("Android couldn't move it")
        }
        if (from.last() != to.last()) {
            DocumentsContract.renameDocument(resolver, uri, to.last()) ?: error("Android couldn't rename it")
        }
    }

    /** Removes a folder and then its parents while they're empty, stopping at the picked folder. */
    private fun removeEmpty(t: Uri, path: List<String>, removed: MutableList<List<String>>) {
        var p = path
        while (p.isNotEmpty()) {
            val d = find(t, p) ?: return
            if (!d.isDir || children(t, d.id).isNotEmpty()) return
            if (!DocumentsContract.deleteDocument(resolver, docUri(t, d.id))) return
            removed.add(p)
            p = p.dropLast(1)
        }
    }

    // ---------------------------------------------------------------------------------------------- look

    fun scan(arrange: Boolean): JSONObject {
        val t = tree ?: return JSONObject().put("error", "Choose a folder first.")
        val root = rootId(t)
        val rootName = nameOf(t, root)
        val top = children(t, root)
        val topDirs = top.filter { it.isDir }.map { it.name }
        val items = JSONArray()
        val skipped = JSONArray()
        val planned = mutableListOf<Planned>()
        val claimed = mutableSetOf<String>()

        fun walk(dirs: List<String>, kids: List<Doc>, depth: Int) {
            for (d in kids.sortedBy { it.name.lowercase() }) {
                if (d.isDir) {
                    if (depth < 8 && !d.name.startsWith(".")) walk(dirs + d.name, children(t, d.id), depth + 1)
                    continue
                }
                if (Naming.ext(d.name) !in Naming.VIDEO_EXTS) continue
                val from = dirs + d.name
                val p = Naming.plan(d.name, dirs, rootName, topDirs, arrange)
                if (p.target == null) {
                    skipped.put(JSONObject().put("from", from.joinToString("/")).put("why", p.label))
                    continue
                }
                val to = unique(t, p.target, from, claimed)
                claimed.add(to.joinToString("/").lowercase())
                val subs = Naming.sidecars(d.name, kids.map { it.name })
                planned.add(Planned(from, to, p.label, subs))
                items.put(JSONObject().put("from", from.joinToString("/")).put("to", to.joinToString("/"))
                    .put("label", p.label).put("subs", subs.size))
            }
        }
        walk(emptyList(), top, 0)
        plan = planned
        return JSONObject().put("folder", rootName).put("items", items).put("skipped", skipped)
    }

    /** The target, or "Name (2).ext" if something else is already there or another video claimed it. */
    private fun unique(t: Uri, target: List<String>, from: List<String>, claimed: Set<String>): List<String> {
        val dirs = target.dropLast(1)
        val file = target.last()
        val existing = find(t, dirs)?.takeIf { it.isDir }?.let { d -> children(t, d.id).map { it.name.lowercase() }.toSet() }
            ?: emptySet()
        val self = from.joinToString("/").lowercase()
        fun taken(n: String): Boolean {
            val full = (dirs + n).joinToString("/").lowercase()
            return (n.lowercase() in existing && full != self) || full in claimed
        }
        if (!taken(file)) return target
        val st = Naming.stem(file)
        val ext = file.substring(st.length)
        var i = 2
        while (taken("$st ($i)$ext")) i++
        return dirs + "$st ($i)$ext"
    }

    // ---------------------------------------------------------------------------------------------- change

    fun apply(): JSONObject {
        val t = tree ?: return JSONObject().put("error", "Choose a folder first.")
        if (plan.isEmpty()) return JSONObject().put("done", 0).put("failed", JSONArray())
        val moves = JSONArray()
        val made = mutableListOf<List<String>>()
        val removed = mutableListOf<List<String>>()
        val journal = JSONObject().put("tree", t.toString()).put("moves", moves)
        fun save() {
            journal.put("made", JSONArray(made.map { JSONArray(it) }))
            journal.put("removed", JSONArray(removed.map { JSONArray(it) }))
            journalFile.writeText(journal.toString())
        }
        val failed = JSONArray()
        var done = 0
        val sources = linkedSetOf<List<String>>()

        fun record(from: List<String>, to: List<String>): JSONObject {
            val op = JSONObject().put("from", JSONArray(from)).put("to", JSONArray(to)).put("done", false)
            moves.put(op); save(); return op
        }

        for (p in plan) {
            val op = record(p.from, p.to)
            try {
                moveOne(t, p.from, p.to, made)
                op.put("done", true); save()
                val base = Naming.stem(p.to.last())
                for ((sub, suffix) in p.subs) {
                    val sFrom = p.from.dropLast(1) + sub
                    val sTo = p.to.dropLast(1) + (base + suffix)
                    if (sFrom == sTo) continue
                    val sop = record(sFrom, sTo)
                    runCatching { moveOne(t, sFrom, sTo, made); sop.put("done", true); save() }
                }
                if (p.from.size > 1 && p.from.dropLast(1) != p.to.dropLast(1)) sources.add(p.from.dropLast(1))
                done++
            } catch (e: Exception) {
                failed.put(JSONObject().put("from", p.from.joinToString("/")).put("why", e.message ?: "Android refused the change."))
            }
        }
        for (s in sources) removeEmpty(t, s, removed)
        save()
        plan = emptyList()
        if (done == 0) journalFile.delete()
        return JSONObject().put("done", done).put("failed", failed)
    }

    fun undo(): JSONObject {
        if (!journalFile.exists()) return JSONObject().put("error", "There's nothing to undo.")
        val journal = JSONObject(journalFile.readText())
        val t = Uri.parse(journal.getString("tree"))
        val moves = journal.getJSONArray("moves")
        fun list(a: JSONArray) = (0 until a.length()).map { a.getString(it) }
        val failed = JSONArray()
        var done = 0
        val scratch = mutableListOf<List<String>>()
        for (i in moves.length() - 1 downTo 0) {
            val op = moves.getJSONObject(i)
            if (!op.getBoolean("done")) continue
            val from = list(op.getJSONArray("from"))
            val to = list(op.getJSONArray("to"))
            try {
                moveOne(t, to, from, scratch)    // makes again any folder the rename emptied and removed
                done++
            } catch (e: Exception) {
                failed.put(JSONObject().put("from", to.joinToString("/")).put("why", e.message ?: "Android refused the change."))
            }
        }
        // Folders Clarity made go away again, deepest first, if they're empty.
        val made = journal.optJSONArray("made") ?: JSONArray()
        val madePaths = (0 until made.length()).map { list(made.getJSONArray(it)) }.sortedByDescending { it.size }
        for (p in madePaths) {
            val d = find(t, p) ?: continue
            if (d.isDir && children(t, d.id).isEmpty()) DocumentsContract.deleteDocument(resolver, docUri(t, d.id))
        }
        if (failed.length() == 0) journalFile.delete()
        return JSONObject().put("done", done).put("failed", failed)
    }
}
