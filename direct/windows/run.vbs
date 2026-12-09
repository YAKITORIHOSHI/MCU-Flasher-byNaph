' ---------------------------------------------
'  MCU Flasher by Naph - Auto-Bootstrap Launcher
'  Downloads Python if needed, installs deps,
'  and launches the GUI - fully unattended.
'
'  Starts with the current user token. Bootstrap requests elevation only for
'  a specific machine-level component when that component actually needs it.
' ---------------------------------------------

Dim fso, shell, scriptDir
Set fso   = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

' Bootstrap may be invoked from the workspace terminal. Its child Python
' must start without the workspace's conditional offline runtime guard.
Dim setupEnvironment, setupVariable
Set setupEnvironment = shell.Environment("PROCESS")
' Consume the portable entry's process-local payload before any Bootstrap work.
' Unmarked direct invocations retain the strings supplied by their WSH host.
Dim launchArguments, argumentReadNumber, argumentReadError
On Error Resume Next
launchArguments = ReadLauncherArguments(WScript.Arguments, setupEnvironment)
argumentReadNumber = Err.Number
argumentReadError = Err.Description
Err.Clear
On Error GoTo 0
If argumentReadNumber <> 0 Then
    MsgBox "MCU Flasher could not read its launcher arguments: " & argumentReadError, vbCritical, "MCU Flasher"
    WScript.Quit 1
End If
' Run expands environment names once; preserve literal percent paths in preflight too.
setupEnvironment("MCU_FLASHER_LITERAL_PERCENT") = "%"
For Each setupVariable In Array("MCU_FLASHER_OFFLINE_RUNTIME", "MCU_FLASHER_WORKSPACE_RUNTIME", "MCU_FLASHER_APP_ROOT", "PIP_NO_INDEX", _
                                "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE")
    If Len(setupEnvironment(setupVariable)) > 0 Then setupEnvironment.Remove setupVariable
Next
setupEnvironment("PYTHONNOUSERSITE") = "1"

' Reject unsupported hardware before bootstrap, cleanup, or runtime repair.
Dim logicalCores
logicalCores = shell.Environment("PROCESS")("NUMBER_OF_PROCESSORS")
If Not IsNumeric(logicalCores) Then
    MsgBox "MCU Flasher cannot determine this computer's CPU thread count." & vbCrLf & _
           "At least four logical CPU threads are required. Check Windows hardware information and restart.", _
           vbCritical, "MCU Flasher - Incompatible Hardware"
    WScript.Quit 1
End If
If CLng(logicalCores) < 4 Then
    MsgBox "MCU Flasher cannot start on this computer." & vbCrLf & vbCrLf & _
           "Detected logical CPU threads: " & logicalCores & vbCrLf & _
           "Minimum required: 4", vbCritical, "MCU Flasher - Incompatible Hardware"
    WScript.Quit 1
End If

' Use physical cores when Windows exposes them, including SMT processors.
Dim physicalCores, cpuService, processors, processor
physicalCores = 0
On Error Resume Next
Set cpuService = GetObject("winmgmts:\\.\root\cimv2")
If Err.Number = 0 Then
    Set processors = cpuService.ExecQuery("SELECT NumberOfCores FROM Win32_Processor")
    For Each processor In processors
        physicalCores = physicalCores + CLng(processor.NumberOfCores)
    Next
End If
If Err.Number <> 0 Then physicalCores = 0
Err.Clear
On Error GoTo 0
If physicalCores > 0 And physicalCores < 4 Then
    MsgBox "MCU Flasher cannot start on this computer." & vbCrLf & vbCrLf & _
           "Detected physical CPU cores: " & physicalCores & vbCrLf & _
           "Detected logical threads: " & logicalCores & vbCrLf & _
           "Minimum required: 4 CPU cores", vbCritical, "MCU Flasher - Incompatible Hardware"
    WScript.Quit 1
End If

' -- Locate the project root directory (supports running from direct\ or project root) --
Dim currentFolder
currentFolder = fso.GetParentFolderName(WScript.ScriptFullName)
If fso.FolderExists(currentFolder & "\src\modules") Then
    scriptDir = currentFolder & "\"
ElseIf fso.FolderExists(fso.GetParentFolderName(currentFolder) & "\src\modules") Then
    scriptDir = fso.GetParentFolderName(currentFolder) & "\"
ElseIf fso.FolderExists(fso.GetParentFolderName(fso.GetParentFolderName(currentFolder)) & "\src\modules") Then
    scriptDir = fso.GetParentFolderName(fso.GetParentFolderName(currentFolder)) & "\"
Else
    scriptDir = currentFolder & "\"
End If

' -- Verify storage drive type (SSD/HDD only; block USB flash drives) --
Dim driveLetter, driveObj
driveLetter = fso.GetDriveName(scriptDir)
If fso.DriveExists(driveLetter) Then
    On Error Resume Next
    Set driveObj = fso.GetDrive(driveLetter)
    If Err.Number = 0 Then
        If driveObj.DriveType = 1 Then ' 1 = Removable media (USB flash drive / SD card)
            MsgBox "MCU Flasher by Naph cannot be run directly from a USB flash drive or removable disk (" & driveLetter & ")." & vbCrLf & vbCrLf & _
                   "High-speed disk access (SSD/HDD) is required for toolchain compilation and workspace storage." & vbCrLf & vbCrLf & _
                   "Please copy the entire MCU Flasher folder to an internal SSD or HDD (e.g. C:\ or D:\ drive) and launch it from there.", _
                   vbCritical, "MCU Flasher by Naph - Storage Location Notice"
            WScript.Quit 1
        End If
    End If
    Err.Clear
    On Error GoTo 0
End If

' -- Find the launcher script --
Dim bootstrapFile
bootstrapFile = scriptDir & "src\modules\launcher.py"
If Not fso.FileExists(bootstrapFile) Then
    MsgBox "launcher.py not found in:" & vbCrLf & scriptDir & "src\modules\" & vbCrLf & vbCrLf & _
           "Please make sure launcher.py is in the src\modules folder.", _
           vbCritical, "MCU Flasher by Naph"
    WScript.Quit 1
End If


' ---------------------------------------------
'  FIND WINDOWS PRIVATE RUNTIME - src\_python\python.exe ONLY
'  No fallbacks. No system Python: a missing runtime is restored only into that
'  folder, from the bundled installer or winget. Linux uses .venv-linux.
' ---------------------------------------------
Dim hostPython, systemPython
hostPython   = ""
systemPython = ""

' Resolve private Python path (relative to project root)
Dim portablePython, envPython, envFolder
portablePython = scriptDir & "src\_python\python.exe"
envFolder      = scriptDir & "env"
envPython      = envFolder & "\Scripts\python.exe"

' -- Handle scheduled force rebuild --
Dim forceRebuildFile
forceRebuildFile = scriptDir & ".force_rebuild"
If fso.FileExists(forceRebuildFile) Then
    On Error Resume Next
    fso.DeleteFile forceRebuildFile, True
    If fso.FolderExists(envFolder) Then
        fso.DeleteFolder envFolder, True
    End If
    On Error GoTo 0
End If

' 1. Validate private Python runtime exists and is functional; auto-heal if missing or broken
NormalizeEmbeddedPython scriptDir & "src\_python"
If (Not fso.FileExists(portablePython)) Or (Not IsPythonExeValid(portablePython)) Then
    If AutoHealPrivatePython(scriptDir) Then
        If Not IsPythonExeValid(portablePython) Then
            MsgBox "MCU Flasher attempted to auto-heal the private Python runtime, but verification failed." & vbCrLf & vbCrLf & _
                   "Affected file:" & vbCrLf & _
                   "  " & portablePython & vbCrLf & vbCrLf & _
                   "Please reinstall the MCU Flasher application to restore the bundled Python runtime.", _
                   vbCritical, "MCU Flasher by Naph - Runtime Invalid"
            WScript.Quit 1
        End If
    Else
        If Not fso.FileExists(portablePython) Then
            MsgBox "MCU Flasher private Python runtime not found and could not be auto-healed." & vbCrLf & vbCrLf & _
                   "Expected location:" & vbCrLf & _
                   "  " & portablePython & vbCrLf & vbCrLf & _
                   "The bundled Python runtime at src\_python\ is required to run MCU Flasher." & vbCrLf & _
                   "Please ensure the full project folder is intact (not missing src\_python\)." & vbCrLf & vbCrLf & _
                   "Do NOT install a system Python - this application uses its own isolated runtime.", _
                   vbCritical, "MCU Flasher by Naph - Runtime Missing"
            WScript.Quit 1
        Else
            MsgBox "MCU Flasher private Python runtime appears corrupt or incompatible." & vbCrLf & vbCrLf & _
                   "Affected file:" & vbCrLf & _
                   "  " & portablePython & vbCrLf & vbCrLf & _
                   "Please reinstall the MCU Flasher application to restore the bundled Python runtime.", _
                   vbCritical, "MCU Flasher by Naph - Runtime Invalid"
            WScript.Quit 1
        End If
    End If
End If

hostPython   = portablePython
systemPython = portablePython

' -- Check and in-place repair existing virtual environment (`env`) --
If fso.FolderExists(envFolder) And fso.FileExists(envPython) Then
    RepairVenvInPlace envFolder, portablePython
End If


' ---------------------------------------------
'  LAUNCH - always via private Python runtime (src\_python)
' ---------------------------------------------
' Strictly uses the bundled runtime at src\_python\ - never user PC Python.
Dim launchPython, pythonwCandidate, runCmd
launchPython = portablePython

pythonwCandidate = scriptDir & "src\_python\pythonw.exe"
If fso.FileExists(pythonwCandidate) Then
    launchPython = pythonwCandidate
End If

Dim argIdx, allArgs
allArgs = ""
For argIdx = 0 To UBound(launchArguments)
    allArgs = allArgs & " " & QuoteWindowsArgument(launchArguments(argIdx))
Next

If InStr(launchPython, "\") > 0 Then
    runCmd = """" & launchPython & """ """ & bootstrapFile & """ --hidden" & allArgs
Else
    runCmd = launchPython & " """ & bootstrapFile & """ --hidden" & allArgs
End If

On Error Resume Next
' Shield literal percent signs from WScript.Shell.Run environment expansion.
setupEnvironment("MCU_FLASHER_LITERAL_PERCENT") = "%"
runCmd = Replace(runCmd, "%", "%MCU_FLASHER_LITERAL_PERCENT%")
shell.Run runCmd, 1, False
If Err.Number <> 0 Then
    Dim launchErr
    launchErr = Err.Description
    Err.Clear
    MsgBox "MCU Flasher could not start its setup program." & vbCrLf & vbCrLf & _
           "Python: " & launchPython & vbCrLf & _
           "Bootstrap: " & bootstrapFile & vbCrLf & vbCrLf & _
           "Details: " & launchErr, _
           vbCritical, "MCU Flasher by Naph"
End If
On Error GoTo 0


' ---------------------------------------------
'  HELPERS
' ---------------------------------------------

' -- Detect a self-referential/corrupt venv before executing it --
Function VenvConfigNeedsRepair(venvDir)
    VenvConfigNeedsRepair = False
    Dim cfgPath, ts, cfgText, cfgLower, venvLower, cfgLines, cfgLine, cfgEq, homePath, executablePath, idx
    cfgPath = venvDir & "\pyvenv.cfg"
    If Not fso.FileExists(cfgPath) Then Exit Function

    On Error Resume Next
    Set ts = fso.OpenTextFile(cfgPath, 1)
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    cfgText = ts.ReadAll
    ts.Close
    On Error GoTo 0

    cfgLower = LCase(Replace(cfgText, "/", "\"))
    venvLower = LCase(Replace(fso.GetAbsolutePathName(venvDir), "/", "\"))
    If InStr(cfgLower, venvLower & "\scripts") > 0 Then
        VenvConfigNeedsRepair = True
        Exit Function
    End If

    ' A copied venv may still reference a Python installation from another
    ' Windows user or another PC. Detect that before executing the venv so the
    ' normal host-Python discovery can repair it first.
    cfgLines = Split(cfgText, vbCrLf)
    homePath = ""
    executablePath = ""
    For idx = 0 To UBound(cfgLines)
        cfgLine = Trim(cfgLines(idx))
        If InStr(LCase(cfgLine), "home =") = 1 Or InStr(LCase(cfgLine), "home=") = 1 Then
            cfgEq = InStr(cfgLine, "=")
            If cfgEq > 0 Then homePath = Trim(Mid(cfgLine, cfgEq + 1))
        ElseIf InStr(LCase(cfgLine), "executable =") = 1 Or InStr(LCase(cfgLine), "executable=") = 1 Then
            cfgEq = InStr(cfgLine, "=")
            If cfgEq > 0 Then executablePath = Trim(Mid(cfgLine, cfgEq + 1))
        End If
    Next
    If homePath = "" Or Not fso.FolderExists(homePath) Then
        VenvConfigNeedsRepair = True
    ElseIf executablePath = "" Or Not fso.FileExists(executablePath) Then
        VenvConfigNeedsRepair = True
    End If
End Function

' -- Check if a Python executable is valid and working --
Function IsPythonExeValid(exePath)
    IsPythonExeValid = False
    If Not fso.FileExists(exePath) Then Exit Function

    ' Ignore Windows Store App Execution Alias 0-byte stubs
    If InStr(LCase(exePath), "\windowsapps\") > 0 Then Exit Function
    On Error Resume Next
    If fso.GetFile(exePath).Size < 4096 Then Exit Function
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0

    ' Test if the Python executable is actually functional by importing core modules
    Dim runCmd, exitCode
    On Error Resume Next
    If InStr(LCase(exePath), "\env\") > 0 Then
        runCmd = """" & exePath & """ -I -B -c ""import sys, encodings, pip; sys.exit(0 if sys.version_info[:2] >= (3, 8) else 1)"""
    Else
        runCmd = """" & exePath & """ -I -B -c ""import sys, encodings; sys.exit(0 if sys.version_info[:2] >= (3, 8) else 1)"""
    End If
    runCmd = Replace(runCmd, "%", "%MCU_FLASHER_LITERAL_PERCENT%")
    exitCode = shell.Run(runCmd, 0, True)
    If Err.Number <> 0 Or exitCode <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0

    Dim venvDir, cfgPath, actBatPath, tsBat, batContent, lines, i, line, eqPos, oldPath, foundVenv, absVenvDir, ts, homePath
    venvDir = fso.GetParentFolderName(fso.GetParentFolderName(exePath))
    cfgPath = venvDir & "\pyvenv.cfg"

    If fso.FileExists(cfgPath) Then
        actBatPath = venvDir & "\Scripts\activate.bat"
        If fso.FileExists(actBatPath) Then
            foundVenv = False
            absVenvDir = fso.GetAbsolutePathName(venvDir)
            On Error Resume Next
            Set tsBat = fso.OpenTextFile(actBatPath, 1)
            If Err.Number = 0 Then
                batContent = tsBat.ReadAll
                tsBat.Close

                lines = Split(batContent, vbCrLf)
                For i = 0 To UBound(lines)
                    line = Trim(lines(i))
                    If InStr(LCase(line), "set ""virtual_env=") = 1 Then
                        eqPos = InStr(line, "=")
                        If eqPos > 0 Then
                            oldPath = Mid(line, eqPos + 1)
                        Else
                            oldPath = ""
                        End If
                        If Right(oldPath, 1) = """" Then oldPath = Left(oldPath, Len(oldPath) - 1)

                        If LCase(oldPath) = LCase(absVenvDir) Then
                            foundVenv = True
                        Else
                            lines(i) = "set ""VIRTUAL_ENV=" & absVenvDir & """"
                            Dim newContent, tsWrite
                            newContent = Join(lines, vbCrLf)
                            Set tsWrite = fso.OpenTextFile(actBatPath, 2, True)
                            If Err.Number = 0 Then
                                tsWrite.Write newContent
                                tsWrite.Close
                                foundVenv = True
                            End If
                        End If
                        Exit For
                    End If
                Next
            End If
            On Error GoTo 0
            If Not foundVenv Then Exit Function
        Else
            Exit Function
        End If

        On Error Resume Next
        Set ts = fso.OpenTextFile(cfgPath, 1)
        If Err.Number = 0 Then
            Do Until ts.AtEndOfStream
                line = Trim(ts.ReadLine)
                If InStr(LCase(line), "home =") = 1 Or InStr(LCase(line), "home=") = 1 Then
                    eqPos = InStr(line, "=")
                    If eqPos > 0 Then
                        homePath = Trim(Mid(line, eqPos + 1))
                    Else
                        homePath = ""
                    End If
                    If Right(homePath, 1) <> "\" Then homePath = homePath & "\"
                    If fso.FolderExists(homePath) Then
                        If fso.FileExists(homePath & "python.exe") Or fso.FileExists(homePath & "pythonw.exe") Then
                            IsPythonExeValid = True
                        End If
                    End If
                    Exit Do
                End If
            Loop
            ts.Close
        End If
        On Error GoTo 0
    Else
        IsPythonExeValid = True
    End If
End Function


' -- Resolve command string to absolute executable path (never queries system Python) --
Function ResolvePythonExePath(pyCmd)
    ResolvePythonExePath = pyCmd
End Function


' -- Repair virtual environment pyvenv.cfg and activate.bat in-place --
Sub RepairVenvInPlace(venvDir, basePyExe)
    On Error Resume Next
    If Not fso.FolderExists(venvDir) Then Exit Sub
    If Not fso.FileExists(basePyExe) Then Exit Sub

    Dim cfgPath, actBatPath, basePyDir, absVenvDir
    cfgPath = venvDir & "\pyvenv.cfg"
    actBatPath = venvDir & "\Scripts\activate.bat"
    basePyDir = fso.GetParentFolderName(basePyExe)
    absVenvDir = fso.GetAbsolutePathName(venvDir)

    ' 1. Repair pyvenv.cfg
    If fso.FileExists(cfgPath) Then
        Dim ts, cfgText, lines, i, line, updatedCfg
        Set ts = fso.OpenTextFile(cfgPath, 1)
        If Err.Number = 0 Then
            cfgText = ts.ReadAll
            ts.Close
            lines = Split(cfgText, vbCrLf)
            For i = 0 To UBound(lines)
                line = Trim(lines(i))
                If InStr(LCase(line), "home =") = 1 Or InStr(LCase(line), "home=") = 1 Then
                    lines(i) = "home = " & basePyDir
                ElseIf InStr(LCase(line), "executable =") = 1 Or InStr(LCase(line), "executable=") = 1 Then
                    lines(i) = "executable = " & basePyExe
                ElseIf InStr(LCase(line), "base-prefix =") = 1 Or InStr(LCase(line), "base-prefix=") = 1 Then
                    lines(i) = "base-prefix = " & basePyDir
                ElseIf InStr(LCase(line), "base-exec-prefix =") = 1 Or InStr(LCase(line), "base-exec-prefix=") = 1 Then
                    lines(i) = "base-exec-prefix = " & basePyDir
                ElseIf InStr(LCase(line), "base-executable =") = 1 Or InStr(LCase(line), "base-executable=") = 1 Then
                    lines(i) = "base-executable = " & basePyExe
                End If
            Next
            updatedCfg = Join(lines, vbCrLf)
            Dim tsWrite
            Set tsWrite = fso.OpenTextFile(cfgPath, 2, True)
            If Err.Number = 0 Then
                tsWrite.Write updatedCfg
                tsWrite.Close
            End If
        End If
        Err.Clear
    End If

    ' 2. Repair activate.bat
    If fso.FileExists(actBatPath) Then
        Dim tsBat, batContent, batLines, j, bLine, updatedBat
        Set tsBat = fso.OpenTextFile(actBatPath, 1)
        If Err.Number = 0 Then
            batContent = tsBat.ReadAll
            tsBat.Close
            batLines = Split(batContent, vbCrLf)
            For j = 0 To UBound(batLines)
                bLine = Trim(batLines(j))
                If InStr(LCase(bLine), "set ""virtual_env=") = 1 Or InStr(LCase(bLine), "set virtual_env=") = 1 Then
                    batLines(j) = "set ""VIRTUAL_ENV=" & absVenvDir & """"
                    Exit For
                End If
            Next
            updatedBat = Join(batLines, vbCrLf)
            Dim tsBatWrite
            Set tsBatWrite = fso.OpenTextFile(actBatPath, 2, True)
            If Err.Number = 0 Then
                tsBatWrite.Write updatedBat
                tsBatWrite.Close
            End If
        End If
        Err.Clear
    End If
    On Error GoTo 0
End Sub



' -- Dynamically resolve the highest Python 3 version ID from winget --
Function GetLatestPythonId()
    ' Default fallback
    GetLatestPythonId = "Python.Python.3.14"

    Dim tempFile
    tempFile = shell.ExpandEnvironmentStrings("%TEMP%\winget_py_search.txt")

    On Error Resume Next
    shell.Run "cmd.exe /c winget search Python.Python > """ & tempFile & """", 0, True
    If Err.Number = 0 And fso.FileExists(tempFile) Then
        Dim ts, line, parts, part, verStr, verVal, highestVer, highestId
        highestVer = 0
        highestId = ""
        Set ts = fso.OpenTextFile(tempFile, 1)
        Do Until ts.AtEndOfStream
            line = Trim(ts.ReadLine)
            If InStr(line, "Python.Python.3.") > 0 Then
                parts = Split(line, " ")
                For Each part In parts
                    part = Trim(part)
                    If InStr(part, "Python.Python.3.") = 1 Then
                        verStr = Mid(part, 17)
                        If IsNumeric(verStr) Then
                            verVal = CInt(verStr)
                            If verVal >= 8 And verVal > highestVer Then
                                highestVer = verVal
                                highestId = part
                            End If
                        End If
                    End If
                Next
            End If
        Loop
        ts.Close
        fso.DeleteFile tempFile

        If highestId <> "" Then
            GetLatestPythonId = highestId
        End If
    End If
    On Error GoTo 0
End Function


' -- Search registry database for registered Python 3 installations --
Function FindPythonFromRegistry()
    FindPythonFromRegistry = ""
    Dim regVersion, regPath, checkKey
    For regVersion = 25 To 8 Step -1
        checkKey = "HKCU\SOFTWARE\Python\PythonCore\3." & regVersion & "\InstallPath\ExecutablePath"
        On Error Resume Next
        regPath = shell.RegRead(checkKey)
        On Error GoTo 0
        If regPath <> "" Then
            If fso.FileExists(regPath) Then
                If IsPythonExeValid(regPath) Then
                    FindPythonFromRegistry = regPath
                    Exit Function
                End If
            End If
        End If

        checkKey = "HKLM\SOFTWARE\Python\PythonCore\3." & regVersion & "\InstallPath\ExecutablePath"
        On Error Resume Next
        regPath = shell.RegRead(checkKey)
        On Error GoTo 0
        If regPath <> "" Then
            If fso.FileExists(regPath) Then
                If IsPythonExeValid(regPath) Then
                    FindPythonFromRegistry = regPath
                    Exit Function
                End If
            End If
        End If
    Next
End Function


' Keep incompatible app environments recoverable; never modify a user's
' system Python registration or uninstall records.
' Move an unusable environment out of the active path instead of deleting it.
' This keeps the previous environment recoverable until the new setup works.
Sub QuarantineFolder(folderPath)
    If Not fso.FolderExists(folderPath) Then Exit Sub
    Dim stamp, backupPath, attempt
    stamp = Year(Now) & Right("0" & Month(Now), 2) & Right("0" & Day(Now), 2) & _
            "-" & Right("0" & Hour(Now), 2) & Right("0" & Minute(Now), 2) & Right("0" & Second(Now), 2)
    backupPath = folderPath & ".incompatible-" & stamp
    On Error Resume Next
    For attempt = 1 To 5
        fso.MoveFolder folderPath, backupPath
        If Err.Number = 0 Then Exit For
        Err.Clear
        WScript.Sleep 200
    Next
    On Error GoTo 0
End Sub


' -- An embeddable runtime finds its standard library only through pythonXY._pth. Keep it at Lib
'    (the folder an unpacked pythonXY.zip becomes, or the zip itself) with site imported, so
'    pip packages load and virtualenv environments find the same standard library. --
Sub NormalizeEmbeddedPython(runtimeDir)
    Dim f, pthFile, stem, wanted, current, ts
    If Not fso.FolderExists(runtimeDir) Then Exit Sub
    pthFile = ""
    On Error Resume Next
    For Each f In fso.GetFolder(runtimeDir).Files
        If LCase(fso.GetExtensionName(f.Name)) = "_pth" And InStr(LCase(f.Name), "python3") = 1 Then
            pthFile = f.Path
            Exit For
        End If
    Next
    If pthFile = "" Then Exit Sub
    stem = fso.GetBaseName(pthFile)
    If fso.FolderExists(runtimeDir & "\" & stem) And Not fso.FolderExists(runtimeDir & "\Lib") Then
        fso.MoveFolder runtimeDir & "\" & stem, runtimeDir & "\Lib"
    End If
    Err.Clear
    wanted = stem & ".zip" & vbCrLf & "Lib" & vbCrLf & "." & vbCrLf & "import site" & vbCrLf
    current = ""
    Set ts = fso.OpenTextFile(pthFile, 1)
    If Err.Number = 0 Then
        current = ts.ReadAll
        ts.Close
    End If
    Err.Clear
    If current <> wanted Then
        Set ts = fso.OpenTextFile(pthFile, 2, True)
        If Err.Number = 0 Then
            ts.Write wanted
            ts.Close
        End If
    End If
    Err.Clear
    On Error GoTo 0
End Sub


' -- Auto-heal private Python runtime from the bundled installer, or winget without one --
Function AutoHealPrivatePython(rootDir)
    AutoHealPrivatePython = False
    Dim handsoffCandidates, hDir, candidate, installerExe, f, subF, targetDir, logDir, logFile, runCmd, exitCode
    handsoffCandidates = Array( _
        rootDir & "installers\.handsoff", _
        fso.GetParentFolderName(rootDir) & "\installers\.handsoff" _
    )

    installerExe = ""
    For Each hDir In handsoffCandidates
        If fso.FolderExists(hDir) Then
            Set subF = fso.GetFolder(hDir)
            For Each f In subF.Files
                If LCase(fso.GetExtensionName(f.Name)) = "exe" And InStr(LCase(f.Name), "python-") = 1 Then
                    installerExe = f.Path
                    Exit For
                End If
            Next
            If installerExe <> "" Then Exit For
        End If
    Next

    ' Without a bundled installer winget supplies the same Python; with neither,
    ' a damaged runtime stays where it is.
    Dim wingetExe
    wingetExe = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Microsoft\WindowsApps\winget.exe"
    If installerExe = "" And Not fso.FileExists(wingetExe) Then Exit Function

    targetDir = rootDir & "src\_python"
    logDir = rootDir & "logs"
    If Not fso.FolderExists(logDir) Then
        On Error Resume Next
        fso.CreateFolder logDir
        On Error GoTo 0
    End If
    logFile = logDir & "\python_heal_vbs.log"

    ' Remove hidden attribute and clean target directory if partially broken
    If fso.FolderExists(targetDir) Then
        On Error Resume Next
        shell.Run Replace("attrib -h """ & targetDir & """", "%", "%MCU_FLASHER_LITERAL_PERCENT%"), 0, True
        fso.DeleteFolder targetDir, True
        On Error GoTo 0
    End If

    If installerExe <> "" Then
        runCmd = """" & installerExe & """ /quiet TargetDir=""" & targetDir & """ InstallAllUsers=0 PrependPath=0 Include_test=0 Include_doc=0 Include_launcher=0 /log """ & logFile & """"
    Else
        ' winget downloads, verifies and installs it only into this folder, for this account.
        runCmd = """" & wingetExe & """ install --exact --id Python.Python.3.14 --source winget --scope user --silent" & _
                 " --accept-source-agreements --accept-package-agreements --disable-interactivity" & _
                 " --override ""/quiet TargetDir=\""" & targetDir & "\"" InstallAllUsers=0 PrependPath=0" & _
                 " Include_test=0 Include_doc=0 Include_launcher=0 /log \""" & logFile & "\"""""
    End If
    On Error Resume Next
    runCmd = Replace(runCmd, "%", "%MCU_FLASHER_LITERAL_PERCENT%")
    exitCode = shell.Run(runCmd, 0, True)
    If Err.Number = 0 And exitCode = 0 Then
        shell.Run Replace("attrib +h """ & targetDir & """", "%", "%MCU_FLASHER_LITERAL_PERCENT%"), 0, True
        If IsPythonExeValid(targetDir & "\python.exe") Then
            AutoHealPrivatePython = True
        End If
    End If
    On Error GoTo 0
End Function

Function ReadLauncherArguments(arguments, environment)
    Dim values, countText, count, index, units, value, invalid
    values = Array()
    invalid = False
    If arguments.Count > 0 Then
        If arguments(0) = "--mcu-flasher-wsh-arguments" Then
            countText = environment("MCU_FLASHER_WSH_ARG_COUNT")
            ' Check decimal spelling before conversion; no numeric coercion or
            ' enormous allocation is allowed for an inherited malformed payload.
            invalid = (arguments.Count <> 1 Or Len(countText) = 0 Or Len(countText) > 4)
            If Not invalid Then
                For index = 1 To Len(countText)
                    If Mid(countText, index, 1) < "0" Or Mid(countText, index, 1) > "9" Then invalid = True
                Next
            End If
            If Not invalid Then
                count = CLng(countText)
                invalid = (count > 1024 Or CStr(count) <> countText)
            End If
            units = 0
            If Not invalid Then
                If count > 0 Then ReDim values(count - 1)
                For index = 0 To count - 1
                    value = environment("MCU_FLASHER_WSH_ARG_" & CStr(index))
                    If Left(value, 3) <> "v1:" Or Len(value) > 32766 Then
                        invalid = True
                        Exit For
                    End If
                    values(index) = Mid(value, 4)
                    units = units + Len(values(index)) + 1
                    If units > 32767 Then
                        invalid = True
                        Exit For
                    End If
                Next
            End If
            ClearLauncherArgumentPayload environment
            If invalid Then Err.Raise vbObjectError + 71, "MCU Flasher", "Invalid or oversized forwarded argument payload."
            ReadLauncherArguments = values
            Exit Function
        End If
    End If
    If arguments.Count > 0 Then ReDim values(arguments.Count - 1)
    For index = 0 To arguments.Count - 1
        values(index) = arguments(index)
    Next
    ClearLauncherArgumentPayload environment
    ReadLauncherArguments = values
End Function

Sub ClearLauncherArgumentPayload(environment)
    Dim entry, separator, name, names(), count, index
    count = 0
    ReDim names(environment.Count)
    For Each entry In environment
        separator = InStr(entry, "=")
        If separator > 1 Then
            name = Left(entry, separator - 1)
            If Left(UCase(name), 20) = "MCU_FLASHER_WSH_ARG_" Then
                names(count) = name
                count = count + 1
            End If
        End If
    Next
    For index = 0 To count - 1
        environment.Remove names(index)
    Next
End Sub

' Python uses the CRT convention, unlike the WSH-to-WSH forwarding above.
Function QuoteWindowsArgument(value)
    Dim quoted, slashes, index, character
    quoted = Chr(34)
    slashes = 0
    For index = 1 To Len(value)
        character = Mid(value, index, 1)
        If character = "\" Then
            slashes = slashes + 1
        ElseIf character = Chr(34) Then
            quoted = quoted & String(slashes * 2 + 1, "\") & Chr(34)
            slashes = 0
        Else
            quoted = quoted & String(slashes, "\") & character
            slashes = 0
        End If
    Next
    QuoteWindowsArgument = quoted & String(slashes * 2, "\") & Chr(34)
End Function
