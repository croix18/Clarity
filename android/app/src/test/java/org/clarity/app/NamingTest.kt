package org.clarity.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The same cases as the Windows app's tests/test_naming.py, so both apps name things alike. */
class NamingTest {
    private fun plan(rel: String, arrange: Boolean = true, root: String = "Download", top: List<String> = emptyList()): Naming.Plan {
        val parts = rel.split("/")
        return Naming.plan(parts.last(), parts.dropLast(1), root, top, arrange)
    }

    private fun target(rel: String, arrange: Boolean = true) = plan(rel, arrange).target?.joinToString("/")

    @Test fun moviesAndEpisodes() {
        val cases = mapOf(
            "Inception.2010.1080p.BluRay.x264-SPARKS.mkv" to "Movies/Inception (2010)/Inception (2010).mkv",
            "Top Gun Maverick [2022] [1080p] [YTS.MX].mp4" to "Movies/Top Gun Maverick (2022)/Top Gun Maverick (2022).mp4",
            "Downloads/the.matrix.1999.720p.web-dl.mkv" to "Movies/The Matrix (1999)/The Matrix (1999).mkv",
            "Movies/Heat 1995.mkv" to "Movies/Heat (1995)/Heat (1995).mkv",
            "The.Office.US.S02E03.The.Fire.720p.HDTV.x264.mkv" to
                "Shows/The Office (US)/Season 02/The Office (US) - S02E03 - The Fire.mkv",
            "Breaking Bad 2x03.mkv" to "Shows/Breaking Bad/Season 02/Breaking Bad - S02E03.mkv",
            "Friends.S01E01E02.mkv" to "Shows/Friends/Season 01/Friends - S01E01-E02.mkv",
            "Bluey/Season 1/03.mkv" to "Shows/Bluey/Season 01/Bluey - S01E03.mkv",
        )
        for ((rel, want) in cases) assertEquals(rel, want, target(rel))
    }

    @Test fun homeVideosLeftAlone() {
        for (rel in listOf("IMG_0412.MOV", "VID_20240704_213000.mp4", "Trip to Paris 2019.mp4", "Paris 2019 with Mom.mov",
                "Birthday 2023-05-01.mp4", "PXL_20231225_101010.mp4")) {
            assertNull(rel, plan(rel).target)
        }
    }

    @Test fun inPlaceWhenNotSorting() {
        assertEquals("Downloads/Inception (2010).mkv", target("Downloads/Inception.2010.1080p.BluRay.x264-SPARKS.mkv", false))
    }

    @Test fun alreadyNamedWell() {
        val p = plan("Movies/Inception (2010)/Inception (2010).mkv")
        assertNull(p.target)
        assertTrue(p.label.contains("already"))
    }

    @Test fun usesExistingFolders() {
        assertEquals(listOf("TV", "Bluey", "Season 01", "Bluey - S01E03.mkv"),
            plan("Bluey/Season 1/03.mkv", top = listOf("TV", "Bluey")).target)
        assertEquals(listOf("Bluey", "Season 01", "Bluey - S01E03.mkv"),
            plan("Bluey/Season 1/03.mkv", root = "Shows").target)
    }

    @Test fun subtitlesFollow() {
        val subs = Naming.sidecars("Movie.2010.mkv", listOf("Movie.2010.en.srt", "Movie.2010.srt", "Other.srt", "Movie.2010.mkv"))
        assertEquals(listOf("Movie.2010.en.srt" to ".en.srt", "Movie.2010.srt" to ".srt"), subs)
    }
}
