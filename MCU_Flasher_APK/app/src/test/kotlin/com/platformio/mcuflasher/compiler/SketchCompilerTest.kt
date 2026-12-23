package com.platformio.mcuflasher.compiler

import java.io.File
import java.nio.file.Files
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchCompilerTest {
    private val root: File = Files.createTempDirectory("sketch-compiler").toFile()

    @After
    fun cleanUp() {
        root.deleteRecursively()
    }

    @Test
    fun everySketchFileTakesPartInTheBuild(): Unit = runBlocking {
        val platform = File(root, "platform")
        File(platform, "cores/arduino").mkdirs()
        File(platform, "cores/arduino/main.cpp").writeText("int main() {}\n")
        File(platform, "variants/standard").mkdirs()
        val compiled = mutableListOf<String>()
        var merged = ""
        var headerBeside = false
        // Stands in for the toolchain: records each compiled unit and writes every step's output.
        val compiler = SketchCompiler(File(root, "cache"), File(root, "toolchain"), run = { args, _, _ ->
            if ("-c" in args) {
                val unit = File(args[args.indexOf("-o") - 1])
                compiled += unit.name
                if (unit.name == "Robot.ino.cpp") merged = unit.readText()
                if (unit.name == "motor.cpp") headerBeside = File(unit.parentFile, "motor.h").isFile
            }
            val output = when {
                "-o" in args -> args[args.indexOf("-o") + 1]
                "rcs" in args -> args[args.indexOf("rcs") + 1]
                else -> args.last()
            }
            File(output).writeBytes(ByteArray(64))
            0
        })
        val source = SketchSource(Any(), listOf(
            "Robot.ino" to "void setup() { drive(); }\nvoid loop() {}\n",
            "drive.ino" to "void drive() {}\n",
            "motor.cpp" to "#include \"motor.h\"\n",
            "motor.h" to "#pragma once\n",
            "util.c" to "int util;\n",
        ))
        val build = compiler.build(source, SketchBoard.UNO, platform, null, "test", {}, {})
        assertEquals(listOf("main.cpp", "Robot.ino.cpp", "motor.cpp", "util.c"), compiled)
        // The .ino files join in tab order, with each declared before its first use.
        assertTrue(merged.indexOf("#line 1 \"Robot.ino\"") in 0 until merged.indexOf("#line 1 \"drive.ino\""))
        assertTrue("void drive();" in merged)
        assertTrue(headerBeside)
        assertEquals(64, build.images.single().bytes.size)
    }
}
