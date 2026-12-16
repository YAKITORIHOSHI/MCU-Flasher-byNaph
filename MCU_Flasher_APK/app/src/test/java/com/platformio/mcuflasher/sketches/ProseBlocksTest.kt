package com.platformio.mcuflasher.sketches

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ProseBlocksTest {
    @Test
    fun shortProseStaysWhole() {
        val text = "One paragraph.\n\nAnother one."
        assertEquals(listOf(text), proseBlocks(text))
    }

    @Test
    fun longProseSplitsAtParagraphsAndKeepsListsTogether() {
        val paragraph = "This sentence explains a part of the sketch in some detail. ".repeat(12).trim()
        val list = "1. First step\n\n2. Second step\n\n   Still the second step."
        val text = listOf(paragraph, paragraph, list, paragraph).joinToString("\n\n")
        val blocks = proseBlocks(text)
        assertTrue(blocks.size > 1)
        // Nothing is lost or reordered.
        assertEquals(text, blocks.joinToString("\n\n"))
        // The list's items, and the indented paragraph inside it, are in one block.
        assertTrue(blocks.any { "1. First step" in it && "2. Second step" in it && "Still the second step." in it })
    }

    @Test
    fun earlierBlocksStayTheSameWhileTextStreamsIn() {
        val paragraph = "A sentence about the wiring of the board and its pins. ".repeat(14).trim()
        val full = listOf(paragraph, paragraph, paragraph, paragraph).joinToString("\n\n")
        val partial = proseBlocks(full.dropLast(200))
        val whole = proseBlocks(full)
        assertEquals(partial.dropLast(1), whole.take(partial.size - 1))
    }
}
