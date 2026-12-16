package com.platformio.mcuflasher.compiler

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PackageIntegrityTest {
    private fun withPackage(test: (File) -> Unit) {
        val root = Files.createTempDirectory("package").toFile()
        try {
            File(root, "cores/esp32").mkdirs()
            File(root, "platform.txt").writeText("name=ESP32 Arduino\nversion=4.0.0\n")
            File(root, "boards.txt").writeText("esp32.name=ESP32 Dev Module\n")
            File(root, "cores/esp32/Arduino.h").writeText("#pragma once\n")
            File(root, ".installed").writeText("core-all")
            test(root)
        } finally {
            root.deleteRecursively()
        }
    }

    private val critical = listOf("platform.txt", "boards.txt")

    @Test
    fun anUntouchedPackageIsIntact() = withPackage { root ->
        assertEquals(3, PackageIntegrity.record(root, critical))
        var last = 0f
        assertEquals(IntegrityReport.Intact(3), PackageIntegrity.verify(root, critical, progress = { last = it }))
        assertEquals(1f, last)
    }

    @Test
    fun aDeletedFileIsFound() = withPackage { root ->
        PackageIntegrity.record(root, critical)
        File(root, "cores/esp32/Arduino.h").delete()
        assertEquals(IntegrityReport.Damaged("cores/esp32/Arduino.h is missing", 1), PackageIntegrity.verify(root, critical))
    }

    @Test
    fun aTruncatedFileIsFound() = withPackage { root ->
        PackageIntegrity.record(root, critical)
        File(root, "cores/esp32/Arduino.h").writeText("#")
        val report = PackageIntegrity.verify(root, critical)
        assertTrue(report is IntegrityReport.Damaged && report.problem.startsWith("cores/esp32/Arduino.h changed size"))
    }

    @Test
    fun aKeyFileWithOtherContentsOfTheSameSizeIsFound() = withPackage { root ->
        PackageIntegrity.record(root, critical)
        File(root, "platform.txt").writeText("name=ESP32 Arduino\nversion=9.9.9\n")
        assertEquals(IntegrityReport.Damaged("platform.txt has different contents", 1), PackageIntegrity.verify(root, critical))
    }

    @Test
    fun anOlderInstallGetsItsListRecordedOnce() = withPackage { root ->
        assertEquals(IntegrityReport.Baseline(3), PackageIntegrity.verify(root, critical))
        assertEquals(IntegrityReport.Intact(3), PackageIntegrity.verify(root, critical))
    }

    @Test
    fun anOlderInstallWithoutItsKeyFilesIsDamaged() = withPackage { root ->
        File(root, "boards.txt").delete()
        assertEquals(IntegrityReport.Damaged("boards.txt is missing", 1), PackageIntegrity.verify(root, critical))
    }

    @Test
    fun skippedPathsAndMissingFoldersAreHandled() = withPackage { root ->
        File(root, "bin").mkdirs()
        File(root, "bin/gcc").writeText("link")
        assertEquals(3, PackageIntegrity.record(root, critical, skip = setOf("bin/gcc")))
        File(root, "bin/gcc").delete()
        assertEquals(IntegrityReport.Intact(3), PackageIntegrity.verify(root, critical, skip = setOf("bin/gcc")))
        assertEquals(IntegrityReport.Missing, PackageIntegrity.verify(File(root, "absent"), critical))
    }
}
