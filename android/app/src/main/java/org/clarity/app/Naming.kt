package org.clarity.app

import java.text.Normalizer

/**
 * Names movies and TV episodes from what the file and folder names already say. Nothing is looked up online.
 * The same rules as the Windows app (clarity/core/naming.py), so both name a library the same way.
 *
 * Layout:
 *   Movies/Title (Year)/Title (Year).ext
 *   Shows/Show Name/Season 02/Show Name - S02E03 - Episode Title.ext
 */
object Naming {
    data class Guess(
        val kind: String,               // "movie" or "episode"
        val title: String,
        val year: Int? = null,
        val season: Int? = null,
        val episodes: List<Int> = emptyList(),
        val episodeTitle: String = "",
    ) {
        fun label(): String =
            if (kind == "movie") (if (year != null) "$title ($year)" else title) else "$title ${episodeCode(this)}"
    }

    /** target: path from the chosen folder, folders then file name; null when nothing changes. */
    data class Plan(val target: List<String>?, val label: String)

    private val JUNK = setOf(
        "2160p", "1080p", "1080i", "720p", "576p", "480p", "4k", "uhd", "hdr", "hdr10", "hdr10plus", "dv", "dovi",
        "sdr", "bluray", "blu-ray", "bdrip", "brrip", "bdremux", "remux", "web-dl", "webdl", "webrip", "web",
        "hdtv", "pdtv", "dvdrip", "dvdscr", "dvd", "hdrip", "x264", "x265", "h264", "h265", "h.264", "h.265",
        "hevc", "avc", "av1", "xvid", "divx", "aac", "aac2", "ac3", "eac3", "dd5", "ddp5", "dts", "dts-hd",
        "truehd", "atmos", "flac", "10bit", "8bit", "proper", "repack", "extended", "unrated", "uncut", "imax",
        "internal", "limited", "multi", "subbed", "dubbed", "nf", "amzn", "dsnp", "hmax", "atvp", "hulu", "yts",
        "rarbg", "ettv", "eztv",
    )
    private val STRONG_JUNK = JUNK - setOf("web", "dv", "multi", "limited", "internal", "nf", "proper")

    private val CAMERA = Regex(
        "^(img|vid|mvi|mov|dsc|dscn|dscf|gopr|gp|gx|gh|pxl|dji|cimg|mah|wp|signal|snapchat|" +
            "screen ?recording|screenrecorder|rpreplay|trim|video)[ _-]?\\d|^\\d{8}[ _-]\\d{6}|^p\\d{7}$",
        RegexOption.IGNORE_CASE,
    )
    private val SMALL_WORDS = setOf(
        "a", "an", "the", "and", "but", "or", "nor", "of", "in", "on", "at", "to", "for", "by", "vs", "with",
        "from", "as", "de", "la", "le", "et",
    )
    private val COUNTRY = setOf("us", "uk", "au", "nz", "ca")

    private val EP_SXE = Regex("(?i)(?<![a-z0-9])s(\\d{1,2})[ ._-]?e(\\d{1,3})((?:[ ._-]?-?[ ._-]?e\\d{1,3})*)(?![0-9])")
    private val EP_X = Regex("(?i)(?<![a-z0-9])(\\d{1,2})x(\\d{2,3})((?:-\\d{1,2}x\\d{2,3}|-\\d{2,3})*)(?![0-9a-z])")
    private val EP_WORDS = Regex("(?i)\\bseason[ ._-]?(\\d{1,2})[ ._-]*(?:episode|ep)[ ._-]?(\\d{1,3})\\b")
    private val EP_ONLY = Regex("(?i)(?:^|[ ._-])(?:e|ep|episode)[ ._-]?(\\d{1,3})(?![0-9])")
    private val SEASON_DIR = Regex("(?i)^(?:season|series|staffel|saison|temporada)[ ._-]?(\\d{1,2})$|^s(\\d{1,2})$")
    private val YEAR = Regex("(?<![0-9])(19[2-9]\\d|20[0-4]\\d)(?![0-9])")
    private val DATE_LIKE = Regex(
        "(19|20)\\d{2}[-_.](0[1-9]|1[0-2])[-_.](0[1-9]|[12]\\d|3[01])|(19|20)\\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\\d|3[01])",
    )
    val MOVIE_DIRS = setOf("movies", "movie", "films", "film")
    val SHOW_DIRS = setOf("shows", "tv", "tv shows", "tvshows", "series", "tv series")
    val SIDECAR_EXTS = setOf(".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup")
    val VIDEO_EXTS = setOf(
        ".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".webm", ".mpg", ".mpeg", ".ts", ".m2ts", ".mts",
        ".flv", ".3gp", ".ogv", ".vob",
    )

    fun episodeCode(g: Guess): String {
        val eps = g.episodes.ifEmpty { listOf(0) }
        var code = "S%02dE%02d".format(g.season ?: 0, eps.first())
        if (eps.size > 1) code += "-E%02d".format(eps.last())
        return code
    }

    fun ext(name: String): String {
        val i = name.lastIndexOf('.')
        return if (i > 0) name.substring(i).lowercase() else ""
    }

    fun stem(name: String): String {
        val i = name.lastIndexOf('.')
        return if (i > 0) name.substring(0, i) else name
    }

    // ---------------------------------------------------------------------------------------------- words

    private fun words(input: String): List<String> {
        var s = input
        s = Regex("\\[((?:19|20)\\d{2})\\]").replace(s, " ($1) ")
        s = Regex("\\[(\\d{3,4}p)\\]").replace(s, " $1 ")
        s = Regex("\\[[^\\]]*\\]|\\{[^}]*\\}").replace(s, " ")
        s = Regex("(?i)\\bh\\.26([45])").replace(s, "h26$1")
        s = Regex("\\.(?! )").replace(s, " ")
        s = s.replace("_", " ")
        return s.split(Regex("\\s+")).filter { it.isNotEmpty() }
    }

    private fun key(w: String) = w.trim('(', ')', '[', ']', '-', ',').lowercase()
    private val RES = Regex("\\d{3,4}p")
    private val AUDIO = Regex("(dd|ddp|aac|dts)\\d(\\.\\d)?")

    /** Drops everything from the first release tag. Returns the words kept and whether a strong tag was seen. */
    private fun cutJunk(ws: List<String>): Pair<List<String>, Boolean> {
        for ((i, w) in ws.withIndex()) {
            val k = key(w)
            if (k in JUNK || RES.matches(k) || AUDIO.matches(k)) {
                val strong = ws.drop(i).any { key(it) in STRONG_JUNK || RES.matches(key(it)) }
                return ws.take(i) to strong
            }
        }
        return ws to false
    }

    private fun tidy(ws: List<String>): String {
        var s = ws.joinToString(" ")
        s = Regex("[\\s\\-–—:,.]+$").replace(s, "")
        s = Regex("^[\\s\\-–—:,.]+").replace(s, "")
        s = Regex("\\(\\s*\\)").replace(s, "")
        s = Regex("\\s{2,}").replace(s, " ").trim()
        return s
    }

    private fun splitWords(s: String) = s.split(Regex("\\s+")).filter { it.isNotEmpty() }

    /** Title-cases names written all in one case (scene style). Names that already mix cases stay as they are. */
    fun titleCase(s: String): String {
        val letters = s.filter { it.isLetter() }
        if (letters.isNotEmpty() && letters.any { it.isUpperCase() } && letters.any { it.isLowerCase() }) return s
        val parts = s.split(" ")
        return parts.mapIndexed { i, w ->
            val lw = w.lowercase()
            when {
                i > 0 && lw in SMALL_WORDS && i != parts.size - 1 -> lw
                i > 0 && Regex("[ivx]+").matches(lw) -> w.uppercase()
                else -> w.take(1).uppercase() + w.drop(1).lowercase()
            }
        }.joinToString(" ")
    }

    private fun showName(raw: String): Pair<String, Int?> {
        var s = tidy(cutJunk(words(raw)).first)
        var year: Int? = null
        val m = Regex("\\(?\\b(19[2-9]\\d|20[0-4]\\d)\\)?$").find(s)
        if (m != null && m.range.first > 0) {
            year = m.groupValues[1].toInt()
            s = tidy(splitWords(s.substring(0, m.range.first)))
        }
        val parts = s.split(" ").toMutableList()
        var country: String? = null
        if (parts.size > 1 && parts.last().trim('(', ')').lowercase() in COUNTRY) {
            country = parts.removeAt(parts.size - 1).trim('(', ')').uppercase()
        }
        var name = titleCase(parts.joinToString(" "))
        if (country != null) name += " ($country)"
        return name to year
    }

    // ---------------------------------------------------------------------------------------------- reading

    /** fileName with its extension; dirs from the chosen folder down to the file's folder. */
    fun guess(fileName: String, dirs: List<String>): Guess? {
        val st = stem(fileName)
        if (CAMERA.containsMatchIn(st.trim()) || Regex("(?i)\\bsample\\b").containsMatchIn(st)) return null
        return episode(st, dirs) ?: movie(st, dirs)
    }

    private fun episode(stem: String, dirs: List<String>): Guess? {
        var season: Int? = null
        var episodes = mutableListOf<Int>()
        var before = ""
        var after = ""
        val sxe = EP_SXE.find(stem)
        if (sxe != null) {
            season = sxe.groupValues[1].toInt()
            episodes.add(sxe.groupValues[2].toInt())
            Regex("(?i)e(\\d{1,3})").findAll(sxe.groupValues[3]).forEach { episodes.add(it.groupValues[1].toInt()) }
            before = stem.substring(0, sxe.range.first); after = stem.substring(sxe.range.last + 1)
        } else {
            val x = EP_X.find(stem)
            if (x != null && !YEAR.matches(x.groupValues[1] + x.groupValues[2])) {
                season = x.groupValues[1].toInt()
                episodes.add(x.groupValues[2].toInt())
                Regex("(?:x|-)(\\d{2,3})").findAll(x.groupValues[3]).forEach { episodes.add(it.groupValues[1].toInt()) }
                before = stem.substring(0, x.range.first); after = stem.substring(x.range.last + 1)
            } else {
                val w = EP_WORDS.find(stem)
                if (w != null) {
                    season = w.groupValues[1].toInt()
                    episodes.add(w.groupValues[2].toInt())
                    before = stem.substring(0, w.range.first); after = stem.substring(w.range.last + 1)
                }
            }
        }
        var seasonDirIdx: Int? = null
        for (i in dirs.indices.reversed()) {
            val sm = SEASON_DIR.matchEntire(dirs[i].trim())
            if (sm != null) {
                seasonDirIdx = i
                if (season == null) season = (sm.groupValues[1].ifEmpty { sm.groupValues[2] }).toInt()
                break
            }
        }
        if (episodes.isEmpty() && seasonDirIdx != null) {
            val padded = " $stem"
            val m = EP_ONLY.find(padded)
            if (m != null) {
                episodes = mutableListOf(m.groupValues[1].toInt())
                before = padded.substring(0, m.range.first); after = padded.substring(m.range.last + 1)
            } else if (Regex("\\d{1,3}").matches(stem.trim())) {
                episodes = mutableListOf(stem.trim().toInt()); before = ""; after = ""
            }
        }
        if (season == null || episodes.isEmpty()) return null
        val eps = episodes.toSortedSet().toList()

        var (show, year) = showName(before)
        if (show.isEmpty()) {
            // The name comes from the folders: Show/Season 2/file, or Show/file
            val cand = (if (seasonDirIdx != null) dirs.take(seasonDirIdx) else dirs)
                .filter { it.trim().lowercase() !in SHOW_DIRS }
            if (cand.isEmpty()) return null
            val fromDir = showName(cand.last())
            show = fromDir.first; year = fromDir.second
            if (show.isEmpty()) return null
        }
        var epTitle = tidy(cutJunk(words(after)).first)
        if (epTitle.isNotEmpty() && (Regex("[\\W\\d_]*").matches(epTitle) || epTitle.length > 80)) epTitle = ""
        return Guess("episode", show, year, season, eps, if (epTitle.isNotEmpty()) titleCase(epTitle) else "")
    }

    private fun movie(stem: String, dirs: List<String>): Guess? {
        val inMovieDir = dirs.any { it.trim().lowercase() in MOVIE_DIRS }
        for (source in listOf(stem, dirs.lastOrNull() ?: "")) {
            if (source.isEmpty() || DATE_LIKE.containsMatchIn(source) || CAMERA.containsMatchIn(source.trim())) continue
            movieFrom(source, inMovieDir)?.let { return it }
        }
        return null
    }

    private fun movieFrom(name: String, inMovieDir: Boolean): Guess? {
        val ws = words(name)
        val (kept, strong) = cutJunk(ws)
        val text = kept.joinToString(" ")
        for (m in YEAR.findAll(text).toList().reversed()) {
            val start = m.range.first
            val end = m.range.last + 1
            val title = tidy(splitWords(text.substring(0, start).replace("(", " ")))
            if (title.isEmpty()) continue
            val bracketed = text.substring(maxOf(0, start - 1), start) in setOf("(", "[") ||
                (end < text.length && text[end] in ")]")
            val rest = tidy(splitWords(text.substring(end).replace(")", " ").replace("]", " ")))
            if (rest.isNotEmpty() && !strong) continue  // "Paris 2019 with Mom": a year in the middle of a sentence
            if (!(bracketed || strong || inMovieDir || kept.size < ws.size)) return null
            return Guess("movie", titleCase(title), m.groupValues[1].toInt())
        }
        return null
    }

    // ---------------------------------------------------------------------------------------------- where it goes

    private val INVALID = Regex("[<>:\"/\\\\|?*\\x00-\\x1f]")
    private val RESERVED = setOf("con", "prn", "aux", "nul") + (1..9).map { "com$it" } + (1..9).map { "lpt$it" }

    /** A name that's safe on any file system. */
    fun cleanStem(input: String): String {
        var s = Normalizer.normalize(input, Normalizer.Form.NFC)
        s = INVALID.replace(s, " ")
        s = s.replace("​", "").replace("﻿", "")
        s = Regex("(?i)\\s*-\\s*Copy(\\s*\\(\\d+\\))?$").replace(s, "")
        s = Regex("(?i)^Copy of\\s+").replace(s, "")
        s = Regex("\\s*\\(\\d{1,2}\\)$").replace(s, "")
        s = Regex("[_\\s]{2,}").replace(s, " ")
        s = Regex("\\.{2,}").replace(s, ".")
        s = Regex("\\s+([,.)\\]])").replace(s, "$1")
        s = s.trim(' ', '.', '_', '-')
        if (s.isEmpty()) s = "video"
        if (s.lowercase() in RESERVED) s = "$s video"
        return s.take(180)
    }

    /**
     * rootName: the chosen folder's own name. topDirs: the folders directly inside it, so an existing
     * "TV" or "Films" folder is used instead of making a new "Shows" or "Movies".
     */
    fun target(g: Guess, fileName: String, dirs: List<String>, rootName: String, topDirs: List<String>, arrange: Boolean): List<String> {
        val ext = ext(fileName)
        fun existing(names: Set<String>, default: String) = topDirs.firstOrNull { it.lowercase() in names } ?: default
        if (g.kind == "movie") {
            val base = cleanStem(g.label())
            if (!arrange) return dirs + (base + ext)
            val top = if (rootName.lowercase() in MOVIE_DIRS) emptyList() else listOf(existing(MOVIE_DIRS, "Movies"))
            return top + base + (base + ext)
        }
        val show = cleanStem(if (g.year != null) "${g.title} (${g.year})" else g.title)
        val name = cleanStem("$show - ${episodeCode(g)}" + (if (g.episodeTitle.isNotEmpty()) " - ${g.episodeTitle}" else ""))
        if (!arrange) return dirs + (name + ext)
        val top = if (rootName.lowercase() in SHOW_DIRS) emptyList() else listOf(existing(SHOW_DIRS, "Shows"))
        return top + show + "Season %02d".format(g.season ?: 0) + (name + ext)
    }

    fun plan(fileName: String, dirs: List<String>, rootName: String, topDirs: List<String>, arrange: Boolean): Plan {
        val g = guess(fileName, dirs) ?: return Plan(null, "Not named like a movie or show")
        val t = target(g, fileName, dirs, rootName, topDirs, arrange)
        if (t == dirs + fileName) return Plan(null, "${g.label()} · already named well")
        return Plan(t, g.label())
    }

    /** Subtitle files that go with a video: same name, maybe with a language (Movie.srt, Movie.en.srt).
     *  Returns (sibling name, what follows the video's name, e.g. ".en.srt"). */
    fun sidecars(videoName: String, siblings: List<String>): List<Pair<String, String>> {
        val st = stem(videoName)
        return siblings.mapNotNull { n ->
            if (ext(n) in SIDECAR_EXTS && n.lowercase().startsWith(st.lowercase())) {
                val suffix = n.substring(st.length)
                if (suffix.startsWith(".") && suffix.length <= 24) n to suffix else null
            } else null
        }
    }
}
