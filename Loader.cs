using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace KontaktKompass;

/// <summary>Starts the scripts in loader/ with the Python that the Windows installer brings. They load a sound into Ableton Live
/// with Kontakt 8. Switched on by its settings file, which the guided window writes.</summary>
internal static class Loader
{
    static readonly string Script = Path.Combine(Installed.Home, "loader", "load_sound.py");
    static readonly string Python = Path.Combine(Installed.Home, "python", "python.exe");

    /// <summary>The index, the settings and the scripts' own files; the same folder as in loader/settings.py.</summary>
    public static readonly string Work = Path.Combine(Installed.Data, "loader");
    static readonly string Settings = Path.Combine(Work, "settings.json");
    public static readonly string Pending = Path.Combine(Work, "swap_pending.json");

    public static bool Available => Installed.Here && OperatingSystem.IsWindows() && File.Exists(Script) && File.Exists(Python);
    public static bool On => Available && File.Exists(Settings);

    public static void SwitchOff()
    {
        if (File.Exists(Pending)) Run("--restore");  // needs the settings
        File.Delete(Settings);
    }

    /// <summary>Keeps what is already set, so that template and presets can be added by hand.</summary>
    public static void SwitchOn(string? liveBridge, string? kontakt)
    {
        JsonObject o = [];
        try { if (File.Exists(Settings)) o = JsonNode.Parse(File.ReadAllText(Settings)) as JsonObject ?? []; }
        catch (JsonException) { }
        if (liveBridge is not null) o["livebridge"] = liveBridge;
        if (kontakt is not null) o["kontakt"] = kontakt;
        o["index"] = new Options().DbPath;
        o["work"] = Work;
        Directory.CreateDirectory(Work);
        File.WriteAllText(Settings, o.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
    }

    /// <summary>LiveBridge's folder: where its instructions put it, or what Claude's settings say.</summary>
    public static bool IsLiveBridge(string folder) => Directory.Exists(Path.Combine(folder, "mcp_server", "livebridge_mcp"));
    public static string? FindLiveBridge()
    {
        var user = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        return new[] { user, Path.Combine(user, "Documents"), Path.Combine(user, "Downloads") }
            .Select(d => Path.Combine(d, "livebridge-ableton-mcp")).FirstOrDefault(IsLiveBridge);
    }

    static ProcessStartInfo Start(string[] args)
    {
        // -E and -s keep it apart from any other Python on the computer
        var p = new ProcessStartInfo(Python, ["-E", "-s", "-B", "-X", "utf8", Script, "--settings", Settings, .. args]) { UseShellExecute = false };
        return p;
    }

    public static int Run(params string[] args)
    {
        using var p = Process.Start(Start(args))!;
        p.WaitForExit();
        return p.ExitCode;
    }

    /// <summary>For the MCP server, whose own output is the protocol. Never killed halfway: the script has time limits of its own,
    /// and it must put Kontakt's default multi back.</summary>
    public static async Task<(int code, string output)> Capture(params string[] args)
    {
        var start = Start(args);
        start.RedirectStandardOutput = start.RedirectStandardError = start.RedirectStandardInput = start.CreateNoWindow = true;
        start.StandardOutputEncoding = start.StandardErrorEncoding = new System.Text.UTF8Encoding(false);
        using var p = Process.Start(start)!;
        p.StandardInput.Close();
        var (o, e) = (p.StandardOutput.ReadToEndAsync(), p.StandardError.ReadToEndAsync());
        await p.WaitForExitAsync();
        return (p.ExitCode, (await o + await e).Trim());
    }
}
