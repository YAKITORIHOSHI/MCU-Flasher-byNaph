package com.platformio.mcuflasher.compiler

import com.platformio.mcuflasher.sketches.SketchLayout
import java.io.File
import java.io.IOException
import java.nio.file.Files
import kotlin.io.encoding.Base64
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MicroPythonProgramTest {
    private val root: File = Files.createTempDirectory("micropython").toFile()
    private val commands = mutableListOf<List<String>>()

    @After
    fun cleanUp() {
        root.deleteRecursively()
    }

    private fun build(files: List<Pair<String, String>>, board: SketchBoard = SketchBoard.ESP32C3, printed: List<String> = emptyList()) =
        runBlocking {
            buildMicroPython(SketchSource(Any(), files), board, root, "mpy-cross", { command, folder, output ->
                commands += command
                assertTrue(File(folder, command.last()).isFile)
                printed.forEach(output)
                if (printed.isEmpty()) 0 else 1
            }, {}, {})
        }

    @Test
    fun theFilesReachTheBoardWithMainLast() {
        val picture = byteArrayOf(-1, 0, 10)
        val built = build(listOf(
            "main.py" to "import sensors\n", "boot.py" to "", "sensors.py" to "", "secret_keys.py" to "",
            SketchLayout.cloudName("data/logo.png", binary = true) to Base64.Default.encode(picture), "data/index.html" to "<p>é",
        ))
        assertEquals(
            listOf("data/index.html", "data/logo.png", "secret_keys.py", "sensors.py", "boot.py", "main.py"),
            built.program.map { it.first },
        )
        assertArrayEquals(picture, built.program[1].second)
        assertEquals("<p>é", built.program[0].second.decodeToString())
        // Only the modules are checked, for the board's own instruction set.
        assertEquals(listOf("secret_keys.py", "sensors.py", "boot.py", "main.py"), commands.map { it.last() })
        assertTrue(commands.all { it[1] == "-march=rv32imc" })
        assertTrue(root.listFiles().orEmpty().isEmpty())
        commands.clear()
        listOf(SketchBoard.ESP32, SketchBoard.NODEMCU_V2).forEach { build(listOf("main.py" to ""), it) }
        assertEquals(listOf("-march=xtensawin", "-march=xtensa"), commands.map { it[1] })
    }

    @Test
    fun aMistakeNamesItsLineAndAnAvrBoardIsRefused() {
        val printed = listOf("Traceback (most recent call last):", "  File \"main.py\", line 3", "SyntaxError: invalid syntax")
        val mistake = assertThrows(IOException::class.java) { build(listOf("main.py" to "x\n"), printed = printed) }
        assertEquals("main.py, line 3: SyntaxError: invalid syntax", mistake.message)
        val refused = assertThrows(IOException::class.java) {
            build(listOf("main.py" to "", SECRET_KEYS_MODULE to "$SECRET_KEYS_NOTE\n#error The secret key PIN can't be used.\n"))
        }
        assertEquals("The secret key PIN can't be used.", refused.message)
        val avr = assertThrows(IOException::class.java) { build(listOf("main.py" to ""), SketchBoard.UNO) }
        assertEquals("MicroPython runs on ESP32 and ESP8266 boards. Select one in Controls.", avr.message)
    }
}
