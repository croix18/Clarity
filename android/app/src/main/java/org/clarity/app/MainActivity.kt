package org.clarity.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.ContentValues
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.OutputStream
import java.util.concurrent.Executors

/**
 * One screen: the Clarity web app, served from inside the APK. Clean uses the same code as the phone web app;
 * Names calls into [Library] for the folder work. There's no network permission, so nothing can be sent anywhere.
 */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private lateinit var root: FrameLayout
    private lateinit var library: Library
    private lateinit var saver: Saver
    private val worker = Executors.newSingleThreadExecutor()
    private var fileCallback: ValueCallback<Array<Uri>>? = null
    private var pickId: String? = null
    private val saving = HashMap<String, Pair<Uri, OutputStream>>()

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        library = Library(this)
        saver = Saver(this)

        root = FrameLayout(this)
        root.setBackgroundColor(if (systemDark()) Color.BLACK else CREAM)
        // Keep the page clear of the status bar, the camera cutout and the gesture bar.
        root.setOnApplyWindowInsetsListener { v, insets ->
            val b = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            WindowInsets.CONSUMED
        }
        web = WebView(this)
        web.setBackgroundColor(Color.TRANSPARENT)
        root.addView(web, FrameLayout.LayoutParams(-1, -1))
        setContentView(root)
        window.setDecorFitsSystemWindows(false)

        with(web.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = true
            setSupportZoom(false)
            builtInZoomControls = false
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                serve(request.url)

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) =
                request.url.host != HOST
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                fileCallback?.onReceiveValue(null)
                fileCallback = callback
                val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "video/*"
                    putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("video/*", "application/octet-stream"))
                    putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.mode == FileChooserParams.MODE_OPEN_MULTIPLE)
                }
                return try {
                    startActivityForResult(pick, REQ_FILES); true
                } catch (e: Exception) {
                    fileCallback = null; false
                }
            }
        }
        web.addJavascriptInterface(Bridge(), "ClarityAndroid")
        if (savedInstanceState != null) web.restoreState(savedInstanceState) else web.loadUrl("https://$HOST/index.html")
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    override fun onDestroy() {
        saving.values.forEach { runCatching { it.second.close() } }
        worker.shutdown()
        web.destroy()
        super.onDestroy()
    }

    private fun systemDark() =
        (resources.configuration.uiMode and android.content.res.Configuration.UI_MODE_NIGHT_MASK) ==
            android.content.res.Configuration.UI_MODE_NIGHT_YES

    // ------------------------------------------------------------------------------------------ files in the APK

    private fun serve(url: Uri): WebResourceResponse {
        if (url.host != HOST) return blocked()
        var path = url.path?.trimStart('/') ?: ""
        if (path.isEmpty() || path.endsWith("/")) path += "index.html"
        if (path.contains("..")) return blocked()
        return try {
            var bytes = assets.open("web/$path").use { it.readBytes() }
            if (path == "index.html") {
                val html = String(bytes, Charsets.UTF_8).replace(
                    "<script type=\"module\" src=\"app.js\"></script>",
                    "<link rel=\"stylesheet\" href=\"android.css\">\n  <script src=\"android.js\" defer></script>\n" +
                        "  <script type=\"module\" src=\"app.js\"></script>")
                bytes = html.toByteArray(Charsets.UTF_8)
            }
            WebResourceResponse(mime(path), if (mime(path).startsWith("text") || path.endsWith(".js")) "utf-8" else null,
                200, "OK", mapOf("Cache-Control" to "no-store"), ByteArrayInputStream(bytes))
        } catch (e: Exception) {
            WebResourceResponse("text/plain", "utf-8", 404, "Not Found", emptyMap(), ByteArrayInputStream(ByteArray(0)))
        }
    }

    private fun blocked() =
        WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(ByteArray(0)))

    private fun mime(path: String) = when (path.substringAfterLast('.').lowercase()) {
        "html" -> "text/html"
        "js", "mjs" -> "text/javascript"
        "css" -> "text/css"
        "png" -> "image/png"
        "svg" -> "image/svg+xml"
        "woff" -> "font/woff"
        "woff2" -> "font/woff2"
        "webmanifest", "json" -> "application/json"
        else -> "application/octet-stream"
    }

    // ------------------------------------------------------------------------------------------ results

    @Deprecated("Activity results")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        when (requestCode) {
            REQ_FILES -> {
                val uris = if (resultCode != RESULT_OK || data == null) null else {
                    val clip = data.clipData
                    if (clip != null) Array(clip.itemCount) { clip.getItemAt(it).uri }
                    else data.data?.let { arrayOf(it) }
                }
                uris?.forEach { saver.remember(it) }
                fileCallback?.onReceiveValue(uris)
                fileCallback = null
            }
            REQ_TREE -> {
                val id = pickId ?: return
                pickId = null
                val uri = data?.data
                if (resultCode != RESULT_OK || uri == null) { reply(id, JSONObject().put("cancelled", true)); return }
                val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                runCatching { contentResolver.takePersistableUriPermission(uri, flags) }
                library.tree?.let { old ->
                    if (old != uri) runCatching { contentResolver.releasePersistableUriPermission(old, flags) }
                }
                library.tree = uri
                reply(id, JSONObject().put("folder", library.folderName()))
            }
        }
    }

    private fun progress(id: String, fraction: Double) = runOnUiThread {
        web.evaluateJavascript("window.__clarityProgress && window.__clarityProgress(${JSONObject.quote(id)}, $fraction)", null)
    }

    private fun reply(id: String, result: JSONObject) = runOnUiThread {
        web.evaluateJavascript("window.__clarityNative(${JSONObject.quote(id)}, ${JSONObject.quote(result.toString())})", null)
    }

    // ------------------------------------------------------------------------------------------ the page's calls

    inner class Bridge {
        /** Folder work runs one job at a time off the screen's thread, and answers the page when done. */
        @JavascriptInterface
        fun run(method: String, arg: String, id: String) {
            if (method == "pickFolder") {
                runOnUiThread {
                    pickId = id
                    val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).addFlags(
                        Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
                            Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
                    try { startActivityForResult(intent, REQ_TREE) } catch (e: Exception) {
                        pickId = null
                        reply(id, JSONObject().put("error", "This phone has no folder picker."))
                    }
                }
                return
            }
            worker.execute {
                val result = try {
                    when (method) {
                        "state" -> JSONObject().put("folder", library.folderName()).put("canUndo", library.canUndo())
                        "scan" -> library.scan(JSONObject(arg).optBoolean("arrange", true))
                        "apply" -> library.apply()
                        "undo" -> library.undo()
                        "saveCopy" -> {
                            var last = 0L
                            val r = saver.save(JSONObject(arg)) { f ->
                                val now = System.currentTimeMillis()
                                if (now - last >= 200 || f >= 1.0) { last = now; progress(id, f) }
                            }
                            if (r.optBoolean("ok")) runOnUiThread {
                                Toast.makeText(this@MainActivity, "Saved to Movies › Clarity", Toast.LENGTH_SHORT).show()
                            }
                            r
                        }
                        else -> JSONObject().put("error", "Unknown request.")
                    }
                } catch (e: SecurityException) {
                    library.tree = null
                    JSONObject().put("error", "Clarity can't open that folder anymore. Choose it again.")
                } catch (e: Exception) {
                    JSONObject().put("error", e.message ?: "Something went wrong.")
                }
                reply(id, result)
            }
        }

        /** Saving a cleaned video: the page sends it in pieces, and it goes to Movies/Clarity. */
        @JavascriptInterface
        fun begin(name: String, mime: String): String {
            val values = ContentValues().apply {
                put(MediaStore.Video.Media.DISPLAY_NAME, name)
                put(MediaStore.Video.Media.MIME_TYPE, mime.ifEmpty { "video/mp4" })
                put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/Clarity")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
            return try {
                val uri = contentResolver.insert(MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values)!!
                val out = contentResolver.openOutputStream(uri)!!
                val id = uri.toString()
                synchronized(saving) { saving[id] = uri to out }
                id
            } catch (e: Exception) { "" }
        }

        @JavascriptInterface
        fun write(id: String, base64: String): Boolean = try {
            val out = synchronized(saving) { saving[id] }!!.second
            out.write(Base64.decode(base64, Base64.DEFAULT)); true
        } catch (e: Exception) { false }

        @JavascriptInterface
        fun finish(id: String): Boolean {
            val (uri, out) = synchronized(saving) { saving.remove(id) } ?: return false
            return try {
                out.close()
                contentResolver.update(uri, ContentValues().apply { put(MediaStore.Video.Media.IS_PENDING, 0) }, null, null)
                runOnUiThread { Toast.makeText(this@MainActivity, "Saved to Movies › Clarity", Toast.LENGTH_SHORT).show() }
                true
            } catch (e: Exception) {
                runCatching { contentResolver.delete(uri, null, null) }; false
            }
        }

        @JavascriptInterface
        fun abort(id: String) {
            val (uri, out) = synchronized(saving) { saving.remove(id) } ?: return
            runCatching { out.close() }
            runCatching { contentResolver.delete(uri, null, null) }
        }

        /** The page's light or dark choice, so the status bar and the edges match it. */
        @JavascriptInterface
        fun setDark(dark: Boolean) = runOnUiThread {
            root.setBackgroundColor(if (dark) Color.BLACK else CREAM)
            val light = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            window.insetsController?.setSystemBarsAppearance(if (dark) 0 else light, light)
        }
    }

    companion object {
        const val HOST = "appassets.androidplatform.net"
        const val REQ_FILES = 1
        const val REQ_TREE = 2
        val CREAM = Color.rgb(0xFB, 0xF7, 0xEE)
    }
}
