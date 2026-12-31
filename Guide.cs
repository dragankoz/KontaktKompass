using System.Text.RegularExpressions;

namespace KontaktKompass;

/// <summary>What the Start menu shortcut or, on a Mac, the app opens: questions instead of commands. First the folders, the
/// index and the connection to Claude; after that a small menu.</summary>
internal static class Guide
{
    static readonly bool Mac = OperatingSystem.IsMacOS();

    sealed class Closed : Exception;  // end of input: the window is being closed

    static string Db => new Options().DbPath;

    public static int Run()
    {
        var title = $"KontaktKompass {Program.Version}";
        try
        {
            Console.Title = title;
            // Windows' own setting would turn letters outside its old code page into "?", so that such a folder is not found.
            if (OperatingSystem.IsWindows()) Console.InputEncoding = Console.IsInputRedirected ? new System.Text.UTF8Encoding(false) : System.Text.Encoding.Unicode;
            Console.WriteLine($"{title}\n{new string('=', title.Length)}");
            if (Indexer.Summary(Db) is null) Try(FirstStart);
            while (true)
            {
                var index = Indexer.Summary(Db);
                Console.WriteLine($"""

                    {(index is { } i ? $"{i.sounds} sounds, index of {i.built}" : "No index yet")}
                    Kontakt folders: {(index?.roots is { Count: > 0 } r ? string.Join(", ", r) : "none yet")}

                      1  Refresh the index (after adding or removing libraries)
                      2  Add a folder
                      3  Remove a folder from the index
                      4  Connect to Claude
                      5  Search by sound: listen to the previews
                    {(Loader.Available ? $"  6  Loading sounds into Ableton Live (experimental): {(Loader.On ? "on" : "off")}\n" : "")}{(Mac ? "  7  Uninstall KontaktKompass\n" : "")}  0  Close
                    """);
                switch (Ask("Your choice:"))
                {
                    case "1": Try(() => { if (index is null) AddFolders(); else Index([]); }); break;
                    case "2": Try(() => AddFolders()); break;
                    case "3": Try(RemoveFolder); break;
                    case "4": Try(Connect); break;
                    case "5": Try(Hear); break;
                    case "6" when Loader.Available: Try(Loading); break;
                    case "7" when Mac:
                        bool gone = false;
                        Try(() => gone = Yes("Remove KontaktKompass and its index? Your Kontakt libraries stay as they are.", false) && Installed.UninstallMac() == 0);
                        if (gone) return 0;
                        break;
                    case "0" or "q": return 0;
                }
            }
        }
        catch (Closed) { return 0; }
    }

    static void Try(Action a)
    {
        try { a(); }
        catch (Exception e) when (e is not Closed) { Console.WriteLine($"\nThat didn't work: {e.Message}"); }
    }

    static string Ask(string question)
    {
        Console.Write($"{question} ");
        return (Console.ReadLine() ?? throw new Closed()).Trim();
    }

    static bool Yes(string question, bool byDefault)
    {
        while (true)
        {
            var a = Ask($"{question} [{(byDefault ? "Y/n" : "y/N")}]").ToLowerInvariant();
            if (a == "") return byDefault;
            if (a is "y" or "yes") return true;
            if (a is "n" or "no") return false;
        }
    }

    static void FirstStart()
    {
        if (!AddFolders()) return;
        if (Listen.FindSampleKompass() is not null) Hear();
        if (Yes("\nConnect KontaktKompass to Claude now?", true)) Connect();
    }

    static bool AddFolders()
    {
        Console.WriteLine($"""

            Which folders hold your Kontakt libraries? Choose the folder that contains the libraries, not a single library.
            Libraries installed with Native Access are often in {(Mac ? "/Users/Shared" : @"C:\Users\Public\Documents")}.
            Your Kontakt files are only read, never changed.{(Mac ? "\nIf macOS asks whether Terminal may open the folder, allow it." : "")}
            """);
        var known = Indexer.Summary(Db)?.roots ?? [];
        var chosen = new List<string>();
        while (true)
        {
            var a = Clean(Ask(chosen.Count == 0 ? "Type the path, or drag the folder into this window (empty = not now):" : "Another folder (empty = that's all):"));
            if (a == "") break;
            if (Problem(a) is { } problem) { Console.WriteLine(problem); continue; }
            var root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(a));
            if (Indexer.Overlap(root, known.Concat(chosen)) is { } other) { Console.WriteLine($"It overlaps with {other}, which is already in the list."); continue; }
            if (Directory.EnumerateFiles(root, "*.nicnt").Any()
                && !Yes($"This looks like a single library. It is better to choose {Path.GetDirectoryName(root)}. Use this one anyway?", false)) continue;
            chosen.Add(root);
        }
        if (chosen.Count == 0) return false;
        Console.WriteLine("\nReading the libraries. With many of them on a slow drive, this can take several minutes.");
        return Index([.. chosen.SelectMany(c => new[] { "--root", c })]);
    }

    static string Clean(string path)
    {
        path = path.Trim('"', '\'', ' ');
        if (!Mac) return path;
        // Terminal writes a dragged folder like in a command: My\ Sounds. "~" is the home folder.
        if (path == "~" || path.StartsWith("~/")) path = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) + path[1..];
        return Directory.Exists(path) ? path : Regex.Replace(path, @"\\(.)", "$1");
    }

    static string? Problem(string path)
    {
        if (!Path.IsPathFullyQualified(path)) return $"Please give the full path, starting with {(Mac ? "/" : "the drive letter")}.";
        path = Path.GetFullPath(path);
        if (!Directory.Exists(path)) return "There is no such folder.";
        var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        string[] notThese = Mac
            ? ["/", "/Applications", "/Library", "/System", "/Users", "/Volumes", home, Path.Combine(home, "Library")]
            : [Path.GetPathRoot(windows)!, windows, home, Path.GetDirectoryName(home)!];
        return notThese.Contains(Path.TrimEndingDirectorySeparator(path), StringComparer.OrdinalIgnoreCase) || notThese.Contains(path, StringComparer.OrdinalIgnoreCase)
            ? "That folder holds much more than Kontakt libraries. Please choose the folder with your libraries." : null;
    }

    static bool Index(string[] args)
    {
        int rc = Indexer.Run(Options.Parse(args));
        Console.WriteLine(rc == 0 ? "\nDone." : "\nDone, but something was not available (see above). Choice 1 tries again.");
        return true;
    }

    static void RemoveFolder()
    {
        var roots = Indexer.Summary(Db)?.roots ?? [];
        if (roots.Count == 0) { Console.WriteLine("There is no folder yet."); return; }
        Console.WriteLine();
        for (int n = 0; n < roots.Count; n++) Console.WriteLine($"  {n + 1}  {roots[n]}");
        if (!int.TryParse(Ask("Which one should Claude no longer search? (empty = back)"), out var k) || k < 1 || k > roots.Count) return;
        Index(["--remove", roots[k - 1]]);
    }

    static void Connect()
    {
        if (Indexer.Summary(Db) is null) Console.WriteLine("There is no index yet, so Claude finds sounds only after you add a folder.");
        ClaudeConfig.Connect(q => Yes(q, false));
        if (ClaudeConfig.ClaudeCode() is { } code && Yes("Claude Code is installed too. Connect it?", false)) ClaudeConfig.ConnectClaudeCode(code);
    }

    static void Hear()
    {
        if (Indexer.Summary(Db) is null) { Console.WriteLine("Add a folder first."); return; }
        if (Listen.FindSampleKompass() is not { } found)
        {
            Console.WriteLine("""

                Many libraries bring a short recording of each sound. SampleKompass can listen to them, so that Claude finds sounds by how
                they sound. It was not found on this computer, or its setup isn't finished: https://github.com/dragankoz/SampleKompass
                Without it, everything else works.
                """);
            return;
        }
        Console.WriteLine($"""

            SampleKompass was found in {found}.
            Its model can listen to the preview recordings of your libraries, so that Claude finds sounds by how they sound.
            Without an NVIDIA card this can take hours for a large collection. You can close this window at any time and go on later.
            """);
        if (Yes("Listen to the new previews now?", true) && Listen.Run(Options.Parse([])) == 0) Console.WriteLine("\nDone.");
    }

    static void Loading()
    {
        if (Loader.On && Yes("It is on. Switch it off?", false)) { Loader.SwitchOff(); Console.WriteLine("Switched off. Restart Claude to apply it."); return; }
        Console.WriteLine("""

            With this, Claude can put a sound it found on a new track in Ableton Live, in Kontakt 8. It is experimental. It needs:

            - Ableton Live 12 with LiveBridge installed and connected: https://github.com/valentijnh/livebridge-ableton-mcp
            - Kontakt 8, the full version, as VST3 and as standalone program, and a default multi saved in it
            - in the standalone Kontakt 8: "Developer Options" switched on, and the audio driver set to WASAPI (Shared Mode), so that
              it doesn't take the sound device away from Live. Developer Options let Kontakt scripts change files and start programs,
              so run only scripts you trust.

            While a sound is loading, the standalone Kontakt opens for a moment, and Kontakt's default multi is exchanged and put back.
            """);
        if (!Yes("Switch it on?", false)) return;
        var bridge = Loader.FindLiveBridge();
        while (bridge is null)
        {
            bridge = Clean(Ask("Where is LiveBridge's folder, livebridge-ableton-mcp? (empty = back)"));
            if (bridge == "") return;
            if (!Loader.IsLiveBridge(bridge)) { Console.WriteLine("LiveBridge is not in there."); bridge = null; }
        }
        Loader.SwitchOn(bridge, null);
        Console.WriteLine();
        if (Loader.Run("--check") != 0)
        {
            var kontakt = Clean(Ask("Something is missing (see above). If Kontakt 8 is in another place, give the path of \"Kontakt 8.exe\" (empty = go on):"));
            if (kontakt != "") { Loader.SwitchOn(bridge, kontakt); Loader.Run("--check"); }
        }
        Console.WriteLine("\nSwitched on. Quit Claude completely and start it again, then ask it to load a sound into Live.");
    }
}
