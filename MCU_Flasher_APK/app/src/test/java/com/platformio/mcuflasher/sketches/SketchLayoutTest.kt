package com.platformio.mcuflasher.sketches

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SketchLayoutTest {
    @Test
    fun onlyTheListedTypesAreTabs() {
        for (name in listOf("Blink.ino", "Blink.c", "Blink.S", "src/h/Led.h", "src/hpp/Led.hpp", "src/cpp/Led.cpp",
            "src/c/led.c", "src/S/delay.S", "data/index.html", "data/style.css", "data/app.js", "notes.txt", "README.md")) {
            assertTrue(name, SketchLayout.isTab(name))
        }
        for (name in listOf("AGENTS.md", "agents.md", "data/config.json", "main.py", "data/logo.png", "src/cpp/x.cc", "src/h/x.hh")) {
            assertFalse(name, SketchLayout.isTab(name))
        }
        assertTrue(SketchLayout.isTab("data/AGENTS.md"))
        assertTrue(SketchLayout.isTab("main.py", python = true))
    }

    @Test
    fun aMicroPythonSketchKeepsItsFilesWhereTheyAre() {
        val files = listOf(SketchFile("main.py", "import led\n"), SketchFile("led.py", ""), SketchFile("pins.h", "#define LED 2\n"))
        assertEquals(emptyMap<String, String>(), SketchLayout.organizePlan(files, "main.py"))
        assertEquals("MicroPython", SketchLayout.kindLabel("main.py"))
    }

    @Test
    fun flatNamesFromOlderAppsGoBackToTheirFolders() {
        assertEquals("src/cpp/Motor.cpp", SketchLayout.flatNamePath("src~cpp~Motor.cpp"))
        assertEquals("data/app.js", SketchLayout.flatNamePath("data~app.js"))
        assertEquals("src/h/Led.h", SketchLayout.flatNamePath("src~h~Led.h.txt"))
        assertNull(SketchLayout.flatNamePath("Blink.ino"))
        assertNull(SketchLayout.flatNamePath("my~notes.txt"))
        assertEquals("src/cpp/Motor.cpp" to false, SketchLayout.pathOfCloudName("src~cpp~Motor.cpp"))
        assertEquals("src/cpp/Motor.cpp" to false, SketchLayout.pathOfCloudName("src~cpp~Motor.cpp.txt"))
        val files = listOf(SketchFile("Blink.ino", "void setup() {}\nvoid loop() {}\n"), SketchFile("src~cpp~Motor.cpp", "int m;\n"))
        assertEquals(mapOf("src~cpp~Motor.cpp" to "src/cpp/Motor.cpp"), SketchLayout.organizePlan(files, "Blink.ino"))
    }
}
