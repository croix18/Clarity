package org.clarity.app

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import org.json.JSONObject
import java.io.FileInputStream
import java.io.IOException
import java.nio.ByteBuffer

/**
 * Saves a cleaned video by copying it straight from the original the person picked, following the cleaner's
 * recipe: which byte ranges of the original to keep, and the few new bytes that go between them. A whole movie
 * never passes through the page, so a 4 GB file saves at the phone's own copying speed.
 */
class Saver(private val context: Context) {
    private data class Picked(val uri: Uri, val name: String, val size: Long)

    /** A part of the copy: a range of the original, or new bytes. */
    sealed class Part {
        data class Range(val from: Long, val to: Long) : Part()
        class Bytes(val bytes: ByteArray) : Part()
    }

    /** Thrown when the original can't be read from here; the page then sends the copy itself. */
    class CantReadSource(message: String) : Exception(message)

    /** Notes each video picked in the file chooser, so it can be found again when its cleaned copy is saved. */
    fun remember(uri: Uri) {
        val resolver = context.contentResolver
        var name: String? = null
        var size = -1L
        runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    name = c.getString(0)
                    if (!c.isNull(1)) size = c.getLong(1)
                }
            }
        }
        val n = name ?: return
        // Keep the right to read it if the screen is rebuilt (turning the phone, for one).
        runCatching { resolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        synchronized(picked) {
            picked.removeAll { it.uri == uri }
            picked.add(Picked(uri, n, size))
            while (picked.size > KEEP) {
                val old = picked.removeAt(0)
                runCatching { resolver.releasePersistableUriPermission(old.uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            }
        }
    }

    /**
     * Saves to Movies/Clarity. arg: {name, mime, size, source: {name, size}, plan: [{from, to} | {bytes: base64}]}.
     * Answers {ok, where} or {error}, or {fallback: true} when the page should send the copy itself.
     */
    fun save(arg: JSONObject, progress: (Double) -> Unit): JSONObject {
        val source = arg.getJSONObject("source")
        val srcName = source.getString("name")
        val srcSize = source.getLong("size")
        val pick = synchronized(picked) { picked.lastOrNull { it.name == srcName && (it.size < 0 || it.size == srcSize) } }
            ?: return JSONObject().put("fallback", true)
        val parts = parsePlan(arg)
        val total = arg.getLong("size")
        if (total(parts) != total) return JSONObject().put("error", "The cleaned copy didn't add up, so it wasn't saved.")

        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, arg.getString("name"))
            put(MediaStore.Video.Media.MIME_TYPE, arg.optString("mime").ifEmpty { "video/mp4" })
            put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/Clarity")
            put(MediaStore.Video.Media.IS_PENDING, 1)
        }
        val out = try {
            resolver.insert(MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values)!!
        } catch (e: Exception) {
            return JSONObject().put("error", "Couldn't make a new video in Movies › Clarity. Your original is unchanged.")
        }
        return try {
            val written = copy(pick.uri, srcSize, parts, out, total, progress)
            if (written != total) throw IOException("short copy")
            resolver.update(out, ContentValues().apply { put(MediaStore.Video.Media.IS_PENDING, 0) }, null, null)
            JSONObject().put("ok", true).put("where", "Movies › Clarity")
        } catch (e: CantReadSource) {
            runCatching { resolver.delete(out, null, null) }
            JSONObject().put("fallback", true)
        } catch (e: Exception) {
            runCatching { resolver.delete(out, null, null) }
            val full = e.message?.contains("ENOSPC") == true || e.message?.contains("No space", ignoreCase = true) == true
            JSONObject().put("error",
                if (full) "Your phone is out of space, so it wasn't saved. Your original is unchanged."
                else "Couldn't save it. Your original is unchanged.")
        }
    }

    private fun copy(src: Uri, srcSize: Long, parts: List<Part>, dest: Uri, total: Long, progress: (Double) -> Unit): Long {
        val resolver = context.contentResolver
        val pfd = try {
            resolver.openFileDescriptor(src, "r") ?: throw CantReadSource("no file")
        } catch (e: CantReadSource) { throw e } catch (e: Exception) { throw CantReadSource(e.message ?: "can't open") }
        return pfd.use {
            if (pfd.statSize >= 0 && pfd.statSize != srcSize) throw CantReadSource("the original changed")
            FileInputStream(pfd.fileDescriptor).channel.use { ch ->
                (resolver.openOutputStream(dest, "w") ?: throw IOException("can't write")).use { os ->
                    val buf = ByteBuffer.allocate(1 shl 20)
                    var written = 0L
                    var reported = 0L
                    for (part in parts) {
                        when (part) {
                            is Part.Bytes -> { os.write(part.bytes); written += part.bytes.size }
                            is Part.Range -> {
                                try { ch.position(part.from) } catch (e: Exception) { throw CantReadSource("can't seek") }
                                var left = part.to - part.from
                                while (left > 0) {
                                    buf.clear()
                                    if (left < buf.capacity()) buf.limit(left.toInt())
                                    val n = try { ch.read(buf) } catch (e: Exception) { throw CantReadSource("can't read") }
                                    if (n <= 0) throw CantReadSource("the original ended early")
                                    os.write(buf.array(), 0, n)
                                    left -= n
                                    written += n
                                    if (written - reported >= REPORT_EVERY) { reported = written; progress(written.toDouble() / total) }
                                }
                            }
                        }
                    }
                    progress(1.0)
                    written
                }
            }
        }
    }

    companion object {
        private const val KEEP = 40
        private const val REPORT_EVERY = 8L shl 20
        private val picked = mutableListOf<Picked>()

        fun parsePlan(arg: JSONObject): List<Part> {
            val plan = arg.getJSONArray("plan")
            var pos = -1L
            return List(plan.length()) { i ->
                val p = plan.getJSONObject(i)
                if (p.has("bytes")) Part.Bytes(java.util.Base64.getDecoder().decode(p.getString("bytes")))
                else {
                    val r = Part.Range(p.getLong("from"), p.getLong("to"))
                    require(r.from >= 0 && r.to >= r.from && r.from >= pos) { "bad range" }
                    pos = r.to
                    r
                }
            }
        }

        fun total(parts: List<Part>) = parts.sumOf { if (it is Part.Range) it.to - it.from else (it as Part.Bytes).bytes.size.toLong() }
    }
}
