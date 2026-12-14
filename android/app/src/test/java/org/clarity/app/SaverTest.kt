package org.clarity.app

import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SaverTest {
    private fun plan(json: String) = Saver.parsePlan(JSONObject(json))

    @Test fun readsRangesAndNewBytes() {
        val parts = plan("""{"plan":[{"from":0,"to":100},{"bytes":"AQID"},{"from":103,"to":5000000000}]}""")
        assertEquals(3, parts.size)
        assertEquals(Saver.Part.Range(0, 100), parts[0])
        assertArrayEquals(byteArrayOf(1, 2, 3), (parts[1] as Saver.Part.Bytes).bytes)
        assertEquals(Saver.Part.Range(103, 5_000_000_000), parts[2])
        assertEquals(5_000_000_000, Saver.total(parts))
    }

    @Test fun refusesRangesOutOfOrder() {
        val bad = runCatching { plan("""{"plan":[{"from":50,"to":100},{"from":10,"to":20}]}""") }
        assertTrue(bad.isFailure)
        val backwards = runCatching { plan("""{"plan":[{"from":50,"to":10}]}""") }
        assertTrue(backwards.isFailure)
    }
}
