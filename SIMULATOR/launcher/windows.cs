// WINDOWS.exe: the program to double-click on Windows. Built by build.sh.
// It copies MCU Flasher's bundled Python to this computer's own disk, because Windows does not load programs
// from a network folder reliably. Setup (mcu_simulator\bootstrap.py) then gets Qt and opens its own window.
// Until that window is there, a small one shows what happens. No console ever opens.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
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
    private static Label status;
    private static Form window;
    private static string icon;
    private static volatile bool closed;

    [DllImport("kernel32.dll")]
    private static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string id);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();

    [STAThread]
    private static int Main(string[] arguments)
    {
        try
        {
            Admit();
            string folder = AppDomain.CurrentDomain.BaseDirectory;
            string seed = Path.GetFullPath(Path.Combine(folder, @"..\src\python-runtime"));
            string setup = Path.Combine(folder, @"mcu_simulator\bootstrap.py");
            icon = Path.GetFullPath(Path.Combine(folder, @"..\src\assets\simulator_icon.ico"));
            if (!File.Exists(setup) || !File.Exists(icon) || !File.Exists(Path.Combine(seed, "python.exe")))
                throw new InvalidOperationException("Keep WINDOWS.exe inside MCU Flasher's SIMULATOR folder, "
                    + "and keep the complete MCU Flasher folder together.");
            SetCurrentProcessExplicitAppUserModelID("naph.mcusimulator.gui");
            SetProcessDPIAware();
            Exception problem = null;
            BuildWindow();
            Thread work = new Thread(delegate()
            {
                try { Start(seed, setup, arguments); }
                catch (Exception error) { problem = error; }
                closed = true;
                window.Invoke((MethodInvoker)delegate { window.Close(); });
            });
            work.IsBackground = true;
            window.Shown += delegate { work.Start(); };
            Application.Run(window);
            if (problem != null) throw problem;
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

    // The colors and the trace of the setup window that follows (mcu_simulator\bootstrap_window.py).
    private static void BuildWindow()
    {
        Color mask = Color.FromArgb(0x1d, 0x25, 0x33), copper = Color.FromArgb(0xe3, 0xb0, 0x4b);
        window = new Board();
        window.Text = Title;
        // From the icon file: Icon.ExtractAssociatedIcon fails for a program in a network folder.
        window.Icon = new Icon(icon);
        window.FormBorderStyle = FormBorderStyle.FixedDialog;
        window.MaximizeBox = false;
        window.StartPosition = FormStartPosition.CenterScreen;
        window.AutoScaleMode = AutoScaleMode.Dpi;
        window.AutoScaleDimensions = new SizeF(96, 96);
        window.ClientSize = new Size(480, 112);
        window.Font = new Font("Segoe UI", 9.5f);
        window.BackColor = mask;
        status = new Label();
        status.SetBounds(88, 22, 368, 38);
        status.AutoEllipsis = true;
        status.ForeColor = Color.FromArgb(0xee, 0xf2, 0xf8);
        status.Text = "Starting…";
        window.Controls.Add(status);
        int phase = 0;
        window.Paint += delegate(object sender, PaintEventArgs e)
        {
            float scale = window.ClientSize.Width / 480f;
            Graphics g = e.Graphics;
            g.ScaleTransform(scale, scale);
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            using (Icon chip = new Icon(window.Icon, (int)(48 * scale), (int)(48 * scale)))
                g.DrawIcon(chip, new Rectangle(20, 32, 48, 48));
            using (Pen trace = new Pen(Color.FromArgb(0x3a, 0x46, 0x60), 3f)) g.DrawLine(trace, 68, 80, 440, 80);
            using (Pen flow = new Pen(copper, 3f))
            {
                flow.DashPattern = new float[] { 6, 8 };
                flow.DashOffset = -phase * 1.2f % 14;
                g.DrawLine(flow, 68, 80, 440, 80);
                flow.DashStyle = System.Drawing.Drawing2D.DashStyle.Solid;
                g.DrawEllipse(flow, 441.5f, 73.5f, 13, 13);
            }
        };
        System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
        clock.Interval = 33;
        clock.Tick += delegate { phase++; window.Invalidate(); };
        clock.Start();
        // Closing this window stops the start. Setup continues where it was the next time.
        window.FormClosing += delegate { if (!closed) Environment.Exit(0); };
    }

    private sealed class Board : Form
    {
        public Board() { DoubleBuffered = true; }
    }

    private static void Tell(string text)
    {
        window.BeginInvoke((MethodInvoker)delegate { status.Text = text; });
    }

    private static void Start(string seed, string setup, string[] arguments)
    {
        string home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            @"Naph\MCU Simulator\windows-amd64");
        string python = Path.Combine(home, "python");
        PreparePython(seed, home, python);

        // First step: Qt. Its last line names the folder that has it.
        string site = null, last = "", error = "";
        ProcessStartInfo first = Command(Path.Combine(python, "python.exe"), setup, "--runtime", new string[0]);
        first.RedirectStandardOutput = first.RedirectStandardError = true;
        first.StandardOutputEncoding = first.StandardErrorEncoding = Encoding.UTF8;
        using (Process process = Process.Start(first))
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
        }

        // Second step: the setup window, which then opens the simulator.
        Tell("Opening setup…");
        ProcessStartInfo second = Command(Path.Combine(python, "pythonw.exe"), setup, "--window", arguments);
        second.EnvironmentVariables[SiteVariable] = site;
        using (Process process = Process.Start(second))
        {
            try { process.WaitForInputIdle(60000); }
            catch (InvalidOperationException) { }  // It ended before it had a window.
            if (process.HasExited && process.ExitCode != 0)
                throw new InvalidOperationException("The setup window could not open.\n\nLog: " + Path.Combine(home, "setup.log"));
        }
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

    private static void PreparePython(string seed, string home, string python)
    {
        const string marker = "mcu-runtime.txt";
        string wanted = File.ReadAllText(Path.Combine(seed, marker)), current = Path.Combine(python, marker);
        if (File.Exists(current) && File.ReadAllText(current) == wanted && File.Exists(Path.Combine(python, "pythonw.exe"))) return;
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
