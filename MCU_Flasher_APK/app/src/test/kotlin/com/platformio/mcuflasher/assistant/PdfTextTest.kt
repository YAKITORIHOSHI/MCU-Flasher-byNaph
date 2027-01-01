package com.platformio.mcuflasher.assistant

import java.io.ByteArrayOutputStream
import java.io.File
import java.util.zip.DeflaterOutputStream
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

class PdfTextTest {
    private class Builder {
        private val out = ByteArrayOutputStream().apply { write("%PDF-1.5\n".toByteArray()) }

        fun raw(text: String) = apply { out.write(text.toByteArray(Charsets.ISO_8859_1)) }
        fun item(id: Int, text: String) = raw("$id 0 obj\n$text\nendobj\n")
        fun stream(id: Int, dict: String, text: String) = apply {
            val packed = ByteArrayOutputStream()
            DeflaterOutputStream(packed).use { it.write(text.toByteArray(Charsets.ISO_8859_1)) }
            raw("$id 0 obj\n<< /Filter /FlateDecode /Length ${packed.size()} $dict >>\nstream\r\n")
            out.write(packed.toByteArray())
            raw("\nendstream\nendobj\n")
        }

        fun bytes(): ByteArray = out.toByteArray()
    }

    private fun plain(vararg contents: String) = Builder().apply {
        item(1, "<< /Type /Catalog /Pages 2 0 R >>")
        item(2, "<< /Type /Pages /Count ${contents.size} /Kids [${contents.indices.joinToString(" ") { "${10 + it} 0 R" }}] /Resources << /Font << /F1 3 0 R >> >> >>")
        item(3, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /FirstChar 32 /Widths [278 ${"500 ".repeat(94)}] " +
            "/Encoding << /Differences [1 /fi /Omega 39 /quoteright] >> >>")
        contents.forEachIndexed { index, text ->
            item(10 + index, "<< /Type /Page /Parent 2 0 R /Contents ${20 + index} 0 R >>")
            stream(20 + index, "", text)
        }
        raw("trailer\n<< /Root 1 0 R >>\n%%EOF")
    }.bytes()

    @Test
    fun linesWordsAndEscapesComeOut() {
        val pdf = plain(
            "BT /F1 10 Tf 72 700 Td (Supply \\(VCC\\)) Tj 0 -14 Td [(Vol) 20 (tage) -400 (3.3\\040V)] TJ T* ET\n" +
                "BT /F1 10 Tf 1 0 0 1 72 640 Tm (Pin) Tj 1 0 0 1 200 640 Tm <47 50 49 4F> Tj 1 0 0 1 72 620 Tm (\\001lter 47 k\\002, it\\047s) Tj ET",
            "q 1 0 0 1 0 0 cm BT /F1 10 Tf 72 700 Td (Second page) Tj ET Q",
        )
        val read = PdfText.read(pdf, 10_000)
        assertEquals("[Page 1]\nSupply (VCC)\nVoltage 3.3 V\nPin  GPIO\nfilter 47 kΩ, it’s\n\n[Page 2]\nSecond page", read.text)
        assertEquals(2, read.read)
        assertEquals(2, read.pages)
        assertEquals(1, PdfText.read(pdf, 70).read)
        assertTrue(PdfText.isPdf(pdf))
    }

    @Test
    fun packedObjectsAndCodesWithATableAreRead() {
        val objects = listOf(
            1 to "<< /Type /Catalog /Pages 2 0 R >>",
            2 to "<< /Type /Pages /Count 1 /Kids [4 0 R] >>",
            3 to "<< /Type /Font /Subtype /Type0 /Encoding /Identity-H /ToUnicode 8 0 R /DescendantFonts [5 0 R] >>",
            4 to "<< /Type /Page /Parent 2 0 R /Contents [9 0 R] /Resources << /Font << /C0 3 0 R >> /XObject << /Fm 7 0 R >> >> >>",
            5 to "<< /Type /Font /Subtype /CIDFontType2 /DW 600 /W [1 [600 600] 3 9 600] >>",
        )
        val bodies = objects.map { it.second + " " }
        val head = objects.mapIndexed { index, (id, _) -> "$id ${bodies.take(index).sumOf(String::length)}" }.joinToString(" ") + " "
        val pdf = Builder()
            .stream(6, "/Type /ObjStm /N ${objects.size} /First ${head.length}", head + bodies.joinToString(""))
            .stream(8, "", "1 beginbfchar <0001> <0045> endbfchar 1 beginbfrange <0002> <0004> <0053> endbfrange 1 beginbfrange <0005> <0006> [<0050> <00660069>] endbfrange")
            .stream(9, "", "BT /C0 12 Tf 1 0 0 1 50 500 Tm <000100020005> Tj ET /Fm Do")
            .stream(7, "/Type /XObject /Subtype /Form /Matrix [1 0 0 1 0 -40]", "BT /C0 12 Tf 50 500 Td <0006> Tj ET")
            .raw("20 0 obj\n<< /Type /XRef /Root 1 0 R >>\nendobj\nstartxref\n0\n%%EOF").bytes()
        assertEquals("[Page 1]\nESP\nfi", PdfText.read(pdf, 1_000).text)
    }

    @Test
    fun aScanAProtectedAndADamagedFileAreRefused() {
        fun reason(pdf: ByteArray) = assertThrows(ChatFileRefused::class.java) { PdfText.read(pdf, 1_000) }.message!!
        assertTrue("no text" in reason(plain("q 600 0 0 800 0 0 cm /Im0 Do Q")))
        assertTrue("protected" in reason(Builder().raw("trailer << /Encrypt 5 0 R /Root 1 0 R >>").bytes()))
        assertTrue("could not be read" in reason("%PDF-1.4 cut off".toByteArray()))
    }

    /** With MCU_FLASHER_PDF naming a real PDF, writes what the app reads of it beside it for comparing. */
    @Test
    fun aRealPdfCanBeCompared() {
        val path = System.getenv("MCU_FLASHER_PDF")
        assumeTrue(path != null)
        for (name in path!!.split(File.pathSeparator)) {
            val start = System.nanoTime()
            val read = PdfText.read(File(name).readBytes(), 2_000_000)
            File("$name.app.txt").writeText("${read.read}/${read.pages} pages, ${(System.nanoTime() - start) / 1_000_000} ms\n${read.text}")
        }
    }
}
