package com.platformio.mcuflasher.sketches

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SerialFormattingTest {
    private fun links(line: AnnotatedString) =
        line.getLinkAnnotations(0, line.length).map { (it.item as LinkAnnotation.Url).url to it.start }

    @Test fun ansiColorsStyleTheTextAndCarryToTheNextLine() {
        val lines = SerialFormatting.lines("\u001B[31mboom\u001B[0m ok\n\u001B[32mone\ntwo\n")
        assertEquals(listOf("boom ok", "one", "two"), lines.map { it.text })
        assertEquals(SerialInks.error, lines[0].spanStyles.first { it.start == 0 }.item.color)
        assertEquals(SerialInks.normal, lines[0].spanStyles.first { it.start == 4 }.item.color)
        assertEquals(SerialInks.success, lines[2].spanStyles.single().item.color)
    }

    @Test fun clearScreenDropsEarlierLinesAndAPartialEscapeIsHidden() {
        assertEquals(listOf("new"), SerialFormatting.lines("old\nolder\n\u001B[2Jnew").map { it.text })
        assertEquals(listOf("hello"), SerialFormatting.lines("[0mhello").map { it.text })
        assertEquals(listOf("titled"), SerialFormatting.lines("\u001B]0;window\u0007titled").map { it.text })
    }

    @Test fun appLinesAndLogLevelsAreTinted() {
        assertEquals(SerialInks.magenta, SerialFormatting.lineTint("> hello"))
        assertEquals(SerialInks.system, SerialFormatting.lineTint("[RST]"))
        assertEquals(SerialInks.error, SerialFormatting.lineTint("[E][wifi.cpp:12] failed"))
        assertEquals(SerialInks.warning, SerialFormatting.lineTint("W (1234) boot: low voltage"))
        assertEquals(SerialInks.error, SerialFormatting.lineTint("ERROR: no card"))
        assertEquals(SerialInks.info, SerialFormatting.lineTint("INFO connected"))
        assertNull(SerialFormatting.lineTint("Errors are counted"))
    }

    @Test fun addressesAndIpsBecomeLinks() {
        assertEquals(listOf("http://192.168.4.1/" to 5), links(SerialFormatting.lines("Open 192.168.4.1/ now")[0]))
        assertEquals(listOf("http://10.0.0.7:8080" to 4), links(SerialFormatting.lines("IP: 10.0.0.7:8080.")[0]))
        assertEquals(listOf("https://www.example.com" to 6), links(SerialFormatting.lines("visit www.example.com, then")[0]))
        assertEquals(listOf("http://esp32.local/status" to 0), links(SerialFormatting.lines("esp32.local/status")[0]))
        assertEquals(listOf("https://a.io/x?y=1" to 0), links(SerialFormatting.lines("https://a.io/x?y=1")[0]))
        assertEquals(emptyList<Pair<String, Int>>(), links(SerialFormatting.lines("listening on 0.0.0.0")[0]))
        assertNull(SerialFormatting.urlOf("10.0.0.1:99999"))
    }
}
