package com.platformio.mcuflasher

import java.io.IOException
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class BufferedSerialReadTest {
    @Test fun fillsShortReadsAndKeepsSurplusForTheNextCall() {
        val chunks = ArrayDeque(listOf(byteArrayOf(1, 2), byteArrayOf(), byteArrayOf(3, 4, 5)))
        val reader = BufferedSerialRead { target, wait ->
            assertTrue(wait > 0)
            val chunk = chunks.removeFirst()
            chunk.copyInto(target)
            chunk.size
        }
        val first = ByteArray(3)
        val second = ByteArray(2)
        assertTrue(reader.readExactly(first, first.size, 1000))
        assertTrue(reader.readExactly(second, second.size, 1000))
        assertArrayEquals(byteArrayOf(1, 2, 3), first)
        assertArrayEquals(byteArrayOf(4, 5), second)
        assertTrue(chunks.isEmpty())
    }

    @Test fun expiresWithFiniteDriverTimeouts() {
        var reads = 0
        val reader = BufferedSerialRead { _, wait ->
            reads++
            assertTrue(wait in 1..10)
            0
        }
        assertFalse(reader.readExactly(ByteArray(1), 1, 0))
        assertEquals(0, reads)
        assertFalse(reader.readExactly(ByteArray(1), 1, 10))
        assertTrue(reads > 0)
    }

    @Test fun propagatesDisconnectDuringPartialRead() {
        var calls = 0
        val reader = BufferedSerialRead { _, _ ->
            if (calls++ > 0) throw IOException("USB detached")
            1
        }
        val failure = assertThrows(IOException::class.java) { reader.readExactly(ByteArray(2), 2, 1000) }
        assertEquals("USB detached", failure.message)
    }
}
