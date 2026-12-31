using System.Diagnostics;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace KontaktKompass;

/// <summary>'connect' and 'disconnect': the kontakt-library entry in the Claude desktop app's settings file.</summary>
internal static class ClaudeConfig
{
    public const string Name = "kontakt-library";
    const string FileName = "claude_desktop_config.json";
    static readonly JsonSerializerOptions Indented = new() { WriteIndented = true, Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    static string Exe => Environment.ProcessPath!;

    /// <summary>The settings folders of the Claude app that exist: on Windows there can be more than one.</summary>
    static List<string> Folders()
    {
        var found = new List<string>();
        if (OperatingSystem.IsWindows())
        {
            var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            IEnumerable<string> Sub(string folder) => Directory.Exists(folder) ? Directory.EnumerateDirectories(folder, "claude_*") : [];
            found.AddRange(Sub(Path.Combine(local, "Packages")).Select(d => Path.Combine(d, "LocalCache", "Roaming", "Claude")));  // Microsoft Store style
            found.AddRange(Sub(Path.Combine(local, "Claude-Data")));
        }
        found.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Claude"));  // on a Mac: Library/Application Support
        return found.Where(Directory.Exists).ToList();
    }

    static JsonObject? Load(string file)
    {
        if (!File.Exists(file) || new FileInfo(file).Length == 0) return [];
        try { return JsonNode.Parse(File.ReadAllText(file)) as JsonObject; }
        catch (JsonException) { return null; }
    }

    static void Save(string file, JsonObject o)
    {
        if (File.Exists(file)) File.Copy(file, file + ".before-kontaktkompass", overwrite: true);
        File.WriteAllText(file, o.ToJsonString(Indented));
    }

    static bool IsOurs(JsonNode? entry) => string.Equals((entry as JsonObject)?["command"]?.ToString(), Exe, StringComparison.OrdinalIgnoreCase);

    /// <summary>Adds the server to the Claude app. confirmReplace is asked before an entry of another program is replaced.</summary>
    public static int Connect(Func<string, bool> confirmReplace)
    {
        var folders = Folders();
        if (folders.Count == 0)
        {
            Console.WriteLine("The Claude desktop app was not found. Install it from https://claude.com/download, start it once, then connect again.");
            return 1;
        }
        foreach (var folder in folders)
        {
            var file = Path.Combine(folder, FileName);
            var config = Load(file);
            if (config is null || config["mcpServers"] is not (null or JsonObject))
                throw new InvalidDataException($"{file} is not a settings file this program understands, so it was left alone");
            var servers = config["mcpServers"] as JsonObject ?? [];
            if (servers[Name] is { } old && !IsOurs(old)
                && !confirmReplace($"Claude already has a \"{Name}\" that starts {(old as JsonObject)?["command"]}. Replace it?"))
            {
                Console.WriteLine("Left as it is.");
                return 1;
            }
            servers[Name] = new JsonObject { ["command"] = Exe, ["args"] = new JsonArray("serve") };
            config["mcpServers"] ??= servers;
            Save(file, config);
            Console.WriteLine($"Added to {file}");
        }
        Console.WriteLine("Quit the Claude app completely (" + (OperatingSystem.IsMacOS() ? "Command-Q" : "right-click its icon near the clock, then Quit") + ") and start it again to use it.");
        return 0;
    }

    /// <summary>Removes the entry again if it starts this program.</summary>
    public static int Disconnect()
    {
        foreach (var folder in Folders())
        {
            var file = Path.Combine(folder, FileName);
            if (Load(file) is not { } config || config["mcpServers"] is not JsonObject servers || !IsOurs(servers[Name])) continue;
            servers.Remove(Name);
            Save(file, config);
            Console.WriteLine($"Removed from {file}");
        }
        return 0;
    }

    /// <summary>The program of Claude Code, or null. On Windows, an npm installation (claude.cmd) gets the command to run by hand.</summary>
    public static string? ClaudeCode()
    {
        var dirs = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
            .Append(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".local", "bin"));
        return dirs.SelectMany(d => (OperatingSystem.IsWindows() ? new[] { "claude.exe", "claude.cmd" } : ["claude"]).Select(n => Path.Combine(d.Trim('"'), n)))
            .FirstOrDefault(File.Exists);
    }

    public static void ConnectClaudeCode(string claude)
    {
        string[] args = ["mcp", "add", "--scope", "user", Name, "--", Exe, "serve"];
        if (claude.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase))
        {
            Console.WriteLine("For Claude Code, run this in a terminal:\n  claude " + string.Join(' ', args.Select(a => a.Contains(' ') || a.Contains('\\') ? $"\"{a}\"" : a)));
            return;
        }
        using var p = Process.Start(new ProcessStartInfo(claude, args) { UseShellExecute = false })!;
        p.WaitForExit();
        if (p.ExitCode != 0) Console.WriteLine($"Claude Code refused (see above). If it already has a {Name}, remove that first: claude mcp remove --scope user {Name}");
    }
}
