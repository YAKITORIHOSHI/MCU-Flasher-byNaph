// WINDOWS.exe: the program to double-click on Windows. Built by build.sh.
// It runs on the Python that MCU Flasher runs on. Without that one, or from a network folder, which Windows does
// not load programs from reliably, it copies MCU Flasher's bundled Python to this computer's own disk. Setup (mcu_simulator\bootstrap.py) then gets Qt and opens its own window.
// Until that window is there, a small one shows what happens. No console ever opens.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("MCU Simulator")]
[assembly: AssemblyDescription("MCU Simulator BETA")]
[assembly: AssemblyCompany("Naph")]
[assembly: AssemblyProduct("MCU Simulator by Naph")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: ComVisible(false)]

internal static class SimulatorLauncher
{
    private const string Title = "MCU Simulator BETA";
    private const string SiteVariable = "MCU_SIM_SITE";
    private const string KeepTogether = "Keep WINDOWS.exe inside MCU Flasher's SIMULATOR folder, "
        + "and keep the complete MCU Flasher folder together.";
    private const string ArchiveUrl = "https://codeload.github.com/YAKITORIHOSHI/MCU-Flasher-byNaph/tar.gz/refs/heads/main";
    private const string RestoreFailed = "MCU Flasher could not be downloaded again. Check the internet connection, then start again.";
    private static readonly object childLock = new object();
    private static Form window;
    private static string icon;
    private static Process child;
    private static bool finished;
    private static volatile bool cancelled;

    [DllImport("kernel32.dll")]
    private static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string id);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateDirectory(string path, IntPtr securityAttributes);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool MoveFileEx(string source, string target, int flags);

    [STAThread]
    private static int Main(string[] arguments)
    {
        try
        {
            Admit();
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            string root = Path.GetFullPath(Path.Combine(folder, ".."));
            string seed = Path.Combine(root, @"src\python-runtime");
            string setup = Path.Combine(folder, @"mcu_simulator\bootstrap.py");
            icon = Path.Combine(root, @"src\assets\simulator_icon.ico");
            if (!File.Exists(setup)) throw new InvalidOperationException(KeepTogether);
            SetCurrentProcessExplicitAppUserModelID("naph.mcusimulator.gui");
            SetProcessDPIAware();
            Exception problem = null;
            BuildWindow();
            Thread work = new Thread(delegate()
            {
                try
                {
                    if (MainMissing(seed)) RestoreMain(root);
                    if (MainMissing(seed)) throw new InvalidOperationException(KeepTogether);
                    Start(seed, setup, arguments);
                }
                catch (Exception error) { problem = error; }
                window.BeginInvoke((MethodInvoker)delegate { finished = true; window.Close(); });
            });
            work.IsBackground = true;
            window.Shown += delegate { work.Start(); };
            Application.Run(window);
            work.Join();
            if (!cancelled && problem != null) throw problem;
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static void Admit()
    {
        ushort process, native = 0;
        try { IsWow64Process2(Process.GetCurrentProcess().Handle, out process, out native); }
        catch (EntryPointNotFoundException) { throw new InvalidOperationException("MCU Simulator requires Windows 10 or Windows 11."); }
        if (native != 0x8664)
            throw new InvalidOperationException("MCU Simulator runs on 64-bit AMD and Intel computers (AMD64). ARM is not supported.");
    }

    private static Icon WindowIcon()
    {
        if (File.Exists(icon)) return new Icon(icon);
        try { return Icon.ExtractAssociatedIcon(Application.ExecutablePath) ?? SystemIcons.Application; }
        catch (Exception) { return SystemIcons.Application; }
    }

    private static void BuildWindow()
    {
        window = new Board(WindowIcon());
        window.FormClosing += delegate(object sender, FormClosingEventArgs close)
        {
            if (finished) return;
            close.Cancel = true;
            lock (childLock)
            {
                cancelled = true;
                if (child != null) StopChild(child);
            }
        };
    }

    // The colors and the trace of the setup window that follows (mcu_simulator\bootstrap_window.py). Windows 11 leaves
    // corners square in a virtual machine and Windows 10 never rounds them, so the window's own picture has the shape.
    private sealed class Board : Form
    {
        private static readonly Color mask = Color.FromArgb(0x1d, 0x25, 0x33);
        private readonly System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
        private readonly float scale;
        private readonly Bitmap chip;
        private int phase;

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")]
        private static extern IntPtr GetDC(IntPtr window);
        [DllImport("user32.dll")]
        private static extern int ReleaseDC(IntPtr window, IntPtr context);
        [DllImport("user32.dll")]
        private static extern bool UpdateLayeredWindow(IntPtr window, IntPtr screen, IntPtr place, ref Size size,
            IntPtr source, ref Point start, int key, ref int blend, int flags);
        [DllImport("gdi32.dll")]
        private static extern IntPtr CreateCompatibleDC(IntPtr context);
        [DllImport("gdi32.dll")]
        private static extern IntPtr SelectObject(IntPtr context, IntPtr item);
        [DllImport("gdi32.dll")]
        private static extern bool DeleteObject(IntPtr item);
        [DllImport("gdi32.dll")]
        private static extern bool DeleteDC(IntPtr context);

        public Board(Icon picture)
        {
            using (Graphics screen = Graphics.FromHwnd(IntPtr.Zero)) scale = screen.DpiX / 96f;
            Text = Title;
            Icon = picture;
            // Through the handle, which Windows decoded: .NET itself turns a PNG picture into noise.
            int side = (int)(48 * scale);
            using (Icon sized = new Icon(picture, side, side))
            using (Icon decoded = Icon.FromHandle(sized.Handle)) chip = decoded.ToBitmap();
            AccessibleDescription = "Starting…";
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.None;
            ClientSize = new Size((int)(480 * scale), (int)(112 * scale));
            clock.Interval = 33;
            clock.Tick += delegate { phase++; Draw(); };
            clock.Start();
        }

        protected override CreateParams CreateParams
        {
            get { CreateParams with = base.CreateParams; with.ExStyle |= 0x80000; return with; }  // WS_EX_LAYERED
        }

        protected override void OnShown(EventArgs e) { Draw(); base.OnShown(e); }

        protected override void OnFormClosed(FormClosedEventArgs e) { clock.Dispose(); base.OnFormClosed(e); }

        protected override void OnMouseDown(MouseEventArgs mouse)
        {
            if (mouse.Button != MouseButtons.Left) return;
            Point point = PointToScreen(mouse.Location);
            ReleaseCapture();
            SendMessage(Handle, 0x00a1, new IntPtr(2), new IntPtr((point.Y << 16) | (point.X & 0xffff)));
        }

        private void Draw()
        {
            using (Bitmap picture = new Bitmap(Width, Height))
            {
                using (Graphics g = Graphics.FromImage(picture)) Fill(g);
                IntPtr screen = GetDC(IntPtr.Zero), source = CreateCompatibleDC(screen);
                IntPtr bitmap = picture.GetHbitmap(Color.FromArgb(0)), before = SelectObject(source, bitmap);
                Size size = Size;
                Point start = Point.Empty;
                int blend = 0x01ff0000;  // BLENDFUNCTION: over, fully opaque, with the picture's own alpha.
                UpdateLayeredWindow(Handle, screen, IntPtr.Zero, ref size, source, ref start, 0, ref blend, 2);
                SelectObject(source, before);
                DeleteObject(bitmap);
                DeleteDC(source);
                ReleaseDC(IntPtr.Zero, screen);
            }
        }

        private void Fill(Graphics g)
        {
            const int corner = 36;
            g.ScaleTransform(scale, scale);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            using (GraphicsPath shape = new GraphicsPath())
            using (Brush fill = new SolidBrush(mask))
            {
                shape.AddArc(0, 0, corner, corner, 180, 90);
                shape.AddArc(480 - corner, 0, corner, corner, 270, 90);
                shape.AddArc(480 - corner, 112 - corner, corner, corner, 0, 90);
                shape.AddArc(0, 112 - corner, corner, corner, 90, 90);
                shape.CloseFigure();
                g.FillPath(fill, shape);
            }
            g.DrawImage(chip, 20, 32, 48, 48);
            using (Font font = new Font("Segoe UI", 12.7f, GraphicsUnit.Pixel))
            using (Brush ink = new SolidBrush(Color.FromArgb(0xee, 0xf2, 0xf8)))
            using (StringFormat line = new StringFormat())
            {
                line.LineAlignment = StringAlignment.Center;
                line.Trimming = StringTrimming.EllipsisCharacter;
                g.DrawString(AccessibleDescription, font, ink, new RectangleF(86, 24, 370, 40), line);
            }
            using (Pen trace = new Pen(Color.FromArgb(0x3a, 0x46, 0x60), 3f)) g.DrawLine(trace, 68, 80, 440, 80);
            using (Pen flow = new Pen(Color.FromArgb(0xe3, 0xb0, 0x4b), 3f))
            {
                flow.DashPattern = new float[] { 6, 8 };
                flow.DashOffset = -phase * 1.2f % 14;
                g.DrawLine(flow, 68, 80, 440, 80);
                flow.DashStyle = DashStyle.Solid;
                g.DrawEllipse(flow, 441.5f, 73.5f, 13, 13);
            }
        }
    }

    private static void Tell(string text)
    {
        window.BeginInvoke((MethodInvoker)delegate { window.AccessibleDescription = text; });
    }

    private static bool MainMissing(string seed)
    {
        return !File.Exists(icon) || !File.Exists(Path.Combine(seed, "python.exe"));
    }

    private static void RestoreMain(string root)
    {
        if (Environment.GetEnvironmentVariable("MCU_FLASH_GUI_SKIP_UPDATES") == "1"
            || RestoreAttributes(Path.Combine(root, ".git")).HasValue)
            throw new InvalidOperationException("MCU Flasher's files are missing next to this program.");

        Tell("MCU Flasher is missing. Downloading it again…");
        try
        {
            CheckCancelled();
            string temp = Path.Combine(root, "temp");
            if (!RestoreFolder(root, temp)) throw new IOException("Could not open the download folder.");
            string stage = Path.Combine(temp, "restore-" + Process.GetCurrentProcess().Id);
            if (!CreateDirectory(stage, IntPtr.Zero)) throw new Win32Exception(Marshal.GetLastWin32Error());
            try
            {
                RunRestoreTool("curl.exe", stage, "--disable --fail --location --silent --show-error "
                    + "--connect-timeout 20 --speed-limit 1 --speed-time 60 --retry 2 --output main.tar.gz " + Quote(ArchiveUrl));
                Tell("Putting the files back…");
                string files = Path.Combine(stage, "files");
                Directory.CreateDirectory(files);
                RunRestoreTool("tar.exe", files, @"-xzf ..\main.tar.gz --strip-components=1 --no-same-owner --no-same-permissions "
                    + "--exclude=*/installers --exclude=*/MCU_Flasher_APK");
                PutFilesBack(new DirectoryInfo(files), root, root);
            }
            finally { Directory.Delete(stage, true); }
        }
        catch (Exception error)
        {
            throw new InvalidOperationException(RestoreFailed + "\n" + error.Message);
        }
    }

    private static void RunRestoreTool(string tool, string folder, string arguments)
    {
        ProcessStartInfo start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, tool), arguments);
        start.WorkingDirectory = folder;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardError = true;
        start.EnvironmentVariables.Remove("TAR_OPTIONS");
        RunChild(start, delegate(Process process)
        {
            string text, last = "";
            while ((text = process.StandardError.ReadLine()) != null)
                if (text.Trim().Length > 0) last = text.Trim();
            process.WaitForExit();
            if (process.ExitCode != 0)
                throw new InvalidOperationException(last.Length > 0 ? last : "The repair program stopped (" + process.ExitCode + ").");
        });
    }

    private static FileAttributes? RestoreAttributes(string path)
    {
        try { return File.GetAttributes(path); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }

    private static bool RestoreFolder(string root, string folder)
    {
        if (folder == root) return true;
        if (!RestoreFolder(root, Path.GetDirectoryName(folder))) return false;
        FileAttributes? attributes = RestoreAttributes(folder);
        if (!attributes.HasValue)
        {
            Directory.CreateDirectory(folder);
            attributes = File.GetAttributes(folder);
        }
        return (attributes.Value & (FileAttributes.Directory | FileAttributes.ReparsePoint)) == FileAttributes.Directory;
    }

    private static void PutFilesBack(DirectoryInfo source, string root, string folder)
    {
        foreach (FileSystemInfo entry in source.GetFileSystemInfos())
        {
            CheckCancelled();
            if ((entry.Attributes & (FileAttributes.ReparsePoint | FileAttributes.Device)) != 0
                || String.Equals(entry.Name, "installers", StringComparison.OrdinalIgnoreCase)
                || String.Equals(entry.Name, "MCU_Flasher_APK", StringComparison.OrdinalIgnoreCase)) continue;

            string target = Path.Combine(folder, entry.Name);
            DirectoryInfo directory = entry as DirectoryInfo;
            if (directory != null) PutFilesBack(directory, root, target);
            else if (RestoreFolder(root, folder) && !RestoreAttributes(target).HasValue)
            {
                // Zero flags only rename a file when its destination is still empty.
                if (MoveFileEx(entry.FullName, target, 0)) continue;
                int error = Marshal.GetLastWin32Error();
                if (!RestoreAttributes(target).HasValue) throw new Win32Exception(error);
            }
        }
    }

    private static void CheckCancelled()
    {
        if (cancelled) throw new OperationCanceledException();
    }

    private static void StopChild(Process process)
    {
        try { if (!process.HasExited) process.Kill(); }
        catch (InvalidOperationException) { }
        catch (Win32Exception) { if (!process.HasExited) throw; }
    }

    private static void RunChild(ProcessStartInfo start, Action<Process> work)
    {
        Process process;
        lock (childLock)
        {
            CheckCancelled();
            child = process = Process.Start(start);
        }
        using (process)
        {
            try { work(process); }
            catch { StopChild(process); process.WaitForExit(); throw; }
            finally { lock (childLock) child = null; }
        }
        CheckCancelled();
    }

    private static void Start(string seed, string setup, string[] arguments)
    {
        string home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"Naph\MCU Simulator\windows-amd64");
        string python = Path.GetFullPath(Path.Combine(seed, @"..\_python"));
        if (OnNetwork(python) || !Matches(seed, python))
        {
            python = Path.Combine(home, "python");
            PreparePython(seed, home, python);
        }

        // First step: Qt. Keep the setup log across an update restart.
        string site = null, last = "", error = "";
        string[] runtimeArguments = arguments.Length > 0 && arguments[0] == "--resume-application-update"
            ? new string[] { arguments[0] } : new string[0];
        ProcessStartInfo first = Command(Path.Combine(python, "python.exe"), setup, "--runtime", runtimeArguments);
        first.RedirectStandardOutput = first.RedirectStandardError = true;
        first.StandardOutputEncoding = first.StandardErrorEncoding = Encoding.UTF8;
        RunChild(first, delegate(Process process)
        {
            process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs line)
            {
                if (!String.IsNullOrEmpty(line.Data)) error = line.Data;
            };
            process.BeginErrorReadLine();
            string text;
            while ((text = process.StandardOutput.ReadLine()) != null)
            {
                if (text.StartsWith(SiteVariable + "=", StringComparison.Ordinal)) site = text.Substring(SiteVariable.Length + 1);
                else if (text.Trim().Length > 0) Tell(last = text.Trim());
            }
            process.WaitForExit();
            if (process.ExitCode != 0 || site == null)
                throw new InvalidOperationException((error.Length > 0 ? error : last) + "\n\nLog: " + Path.Combine(home, "setup.log"));
        });

        // Leave once the setup window opens. It waits for us to exit before replacing WINDOWS.exe.
        Tell("Opening setup…");
        ProcessStartInfo second = Command(Path.Combine(python, "pythonw.exe"), setup, "--window", arguments);
        second.EnvironmentVariables[SiteVariable] = site;
        RunChild(second, delegate(Process process)
        {
            for (int wait = 0; wait < 1200 && !process.HasExited && process.MainWindowHandle == IntPtr.Zero; wait++)
            {
                Thread.Sleep(50);
                process.Refresh();
            }
            if (process.HasExited && process.ExitCode != 0)
                throw new InvalidOperationException("The setup window could not open.\n\nLog: " + Path.Combine(home, "setup.log"));
        });
    }

    private static ProcessStartInfo Command(string python, string script, string mode, string[] arguments)
    {
        StringBuilder line = new StringBuilder("-B -X utf8 " + Quote(script) + " " + mode);
        foreach (string argument in arguments) line.Append(' ').Append(Quote(argument));
        ProcessStartInfo start = new ProcessStartInfo(python, line.ToString());
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.WorkingDirectory = Path.GetDirectoryName(python);
        List<string> foreign = new List<string>();
        foreach (string name in start.EnvironmentVariables.Keys)
            if (name.StartsWith("PYTHON", StringComparison.OrdinalIgnoreCase)) foreign.Add(name);
        foreach (string name in foreign) start.EnvironmentVariables.Remove(name);
        return start;
    }

    // One argument as Windows programs read it back: backslashes count only before a quote.
    private static string Quote(string value)
    {
        StringBuilder text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char letter in value)
        {
            if (letter == '\\') { slashes++; continue; }
            text.Append('\\', letter == '"' ? slashes * 2 + 1 : slashes).Append(letter);
            slashes = 0;
        }
        return text.Append('\\', slashes * 2).Append('"').ToString();
    }

    private const string marker = "mcu-runtime.txt";

    private static bool OnNetwork(string folder)
    {
        return folder.StartsWith(@"\\", StringComparison.Ordinal) || new DriveInfo(folder).DriveType == DriveType.Network;
    }

    // Whether a folder holds a complete copy of the bundled Python.
    private static bool Matches(string seed, string python)
    {
        string current = Path.Combine(python, marker);
        return File.Exists(current) && File.ReadAllText(current) == File.ReadAllText(Path.Combine(seed, marker))
            && File.Exists(Path.Combine(python, "pythonw.exe"));
    }

    private static void PreparePython(string seed, string home, string python)
    {
        if (Matches(seed, python)) return;
        Tell("Preparing Python…");
        Directory.CreateDirectory(home);
        string staged = Path.Combine(home, "python-" + Process.GetCurrentProcess().Id), previous = staged + "-old";
        CopyFolder(new DirectoryInfo(seed), staged, marker);
        File.Copy(Path.Combine(seed, marker), Path.Combine(staged, marker));  // Last, so half a copy never counts.
        try
        {
            if (Directory.Exists(python)) Directory.Move(python, previous);
            Directory.Move(staged, python);
        }
        catch (IOException error)
        {
            if (Directory.Exists(previous) && !Directory.Exists(python)) Directory.Move(previous, python);
            throw new InvalidOperationException("Close MCU Simulator, then start it again.\n\n" + error.Message);
        }
        foreach (string old in Directory.GetDirectories(home, "python-*"))
            try { Directory.Delete(old, true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }

    private static void CopyFolder(DirectoryInfo source, string target, string except)
    {
        Directory.CreateDirectory(target);
        foreach (FileInfo file in source.GetFiles())
            if (file.Name != except) file.CopyTo(Path.Combine(target, file.Name));
        foreach (DirectoryInfo folder in source.GetDirectories())
            CopyFolder(folder, Path.Combine(target, folder.Name), except);
    }
}
