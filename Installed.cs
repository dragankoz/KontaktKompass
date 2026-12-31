using System.Diagnostics;

namespace KontaktKompass;

/// <summary>
/// An installed copy (installer/KontaktKompass.iss, installer/build-mac.sh) is recognized by installed.txt next to the program.
/// It keeps the index in a folder of the user, apart from the program: %LOCALAPPDATA%\KontaktKompass or, on a Mac,
/// ~/Library/Application Support/KontaktKompass. A build from source keeps the index next to the program.
/// </summary>
internal static class Installed
{
    public static readonly string Home = Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory);
    public static readonly bool Here = File.Exists(Path.Combine(Home, "installed.txt"));
    public static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "KontaktKompass");
    public static string Folder => Here ? Data : Home;

    static readonly string User = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

    /// <summary>How to do something, for messages that the user gets through Claude.</summary>
    public static string How(string command) => !Here ? $"run: KontaktKompass {command}"
        : OperatingSystem.IsMacOS() ? "the user has to open the KontaktKompass app" : "the user has to open KontaktKompass from the Start menu";

    /// <summary>Ends this program's other processes, which Claude may have started, and finishes an interrupted load.</summary>
    public static int Stop()
    {
        if (!Here) throw new InvalidOperationException("this belongs to the installed program");
        foreach (var p in Process.GetProcesses())
            using (p)
                try
                {
                    if (p.Id != Environment.ProcessId && p.MainModule?.FileName is { } f
                        && f.StartsWith(Home + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
                        && !Path.GetFileName(f).StartsWith("unins", StringComparison.OrdinalIgnoreCase))
                    {
                        p.Kill();
                        p.WaitForExit(5000);
                    }
                }
                catch (Exception e) when (e is System.ComponentModel.Win32Exception or InvalidOperationException) { }  // not ours, or gone
        if (File.Exists(Loader.Pending)) Loader.Run("--restore");
        return 0;
    }

    /// <summary>For the uninstallers: disconnects Claude and deletes the index and settings. Never touches a library.</summary>
    public static int CleanUp()
    {
        Stop();
        ClaudeConfig.Disconnect();
        foreach (var name in new[] { "kontakt-kompass.db", "kontakt-kompass.db.new", "kontakt-previews.db" })
            foreach (var f in new[] { "", "-journal", "-wal", "-shm" })
                File.Delete(Path.Combine(Data, name + f));
        // An unfinished load means that the only copy of Kontakt's own default multi may be in there.
        if (File.Exists(Loader.Pending)) Console.WriteLine($"Kontakt's default multi could not be put back. The original is in {Loader.Work}");
        else if (Directory.Exists(Loader.Work)) Directory.Delete(Loader.Work, true);
        if (Directory.Exists(Data) && !Directory.EnumerateFileSystemEntries(Data).Any()) Directory.Delete(Data);
        return 0;
    }

    /// <summary>macOS has no uninstaller for packages, so the installed program removes itself.</summary>
    public static int UninstallMac()
    {
        // Deletes a whole folder, so only for a copy that is exactly where the installer puts it.
        if (!OperatingSystem.IsMacOS() || !Here || Home != Path.Combine(Data, "program"))
            throw new InvalidOperationException("'uninstall' belongs to the installed program on a Mac");
        CleanUp();
        if (ClaudeConfig.ClaudeCode() is not null)
            Console.WriteLine($"If you connected Claude Code too, disconnect it with: claude mcp remove --scope user {ClaudeConfig.Name}");
        foreach (var part in new[] { "app", $"program.{(System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture == System.Runtime.InteropServices.Architecture.Arm64 ? "arm64" : "x64")}" })
            Exec("/usr/sbin/pkgutil", "--volume", User, "--forget", $"io.github.dragankoz.kontaktkompass.{part}");
        // rm, because this program is in there too, and rm needs nothing more from it.
        int rc = Exec("/bin/rm", "-rf", Path.Combine(User, "Applications", "KontaktKompass.app"), Home);
        Exec("/bin/rmdir", Data);
        Console.WriteLine(rc == 0 ? "KontaktKompass is removed. You can close this window." : "Some files could not be removed (see above).");
        return rc;
    }

    static int Exec(string exe, params string[] args)
    {
        using var p = Process.Start(new ProcessStartInfo(exe, args) { UseShellExecute = false, WorkingDirectory = "/" })!;
        p.WaitForExit();
        return p.ExitCode;
    }
}
