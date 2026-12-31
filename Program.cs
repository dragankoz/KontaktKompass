using System.Text;

namespace KontaktKompass;

internal static class Program
{
    public static readonly string Version = typeof(Program).Assembly.GetName().Version!.ToString(3);

    static readonly string Usage = $"""
        KontaktKompass {Version} - index and search your Kontakt instruments, snapshots and multis

        Usage:
          KontaktKompass index  --root PATH [--root PATH]... [--remove PATH] [--db PATH] [--full]
              Build or refresh the index. Each folder directly under a root is a library. Only new and changed files are
              read again, unless --full. Libraries on a drive that is offline keep their old entries. --remove takes a root
              out of the index.
          KontaktKompass listen [--analyzer PATH] [--clap-model PATH] [--python PATH] [--limit N] [--db PATH]
              Listen to the preview recordings, to search by sound. Uses the model and the Python environment of
              SampleKompass. An installed SampleKompass is found by itself; for one built from source, give its folders
              analyzer and app\models\clap-text the first time. Does just the new previews. Can be stopped and continued.
          KontaktKompass search WORDS... [--type nki|nksn|nkm] [--library NAME] [--limit N] [--db PATH]
              Search from the command line.
          KontaktKompass serve  [--db PATH]
              MCP server (stdio), which Claude starts.
          KontaktKompass connect [--force]
              Add the MCP server to the Claude desktop app. --force replaces an entry of another program.
          KontaktKompass disconnect
              Remove it again.

        Only in the installed program; without a command it opens a window that guides you through all of it:
          KontaktKompass uninstall
              Mac only: remove the program and its index. Your Kontakt libraries stay as they are.

        The index is {Path.Combine(Installed.Folder, "kontakt-kompass.db")}, unless --db says otherwise.
        Your Kontakt files are only read, never changed.
        """;

    static int Main(string[] args)
    {
        if (args.Length == 0 && Installed.Here) args = ["guide"];
        if (args.Length == 0 || args[0] is "-h" or "--help" or "help")
        {
            Console.WriteLine(Usage);
            return args.Length == 0 ? 1 : 0;
        }
        try
        {
            if (args[0] != "serve") Console.OutputEncoding = new UTF8Encoding(false);
            var o = Options.Parse(args[1..]);
            return args[0].ToLowerInvariant() switch
            {
                "index" => Indexer.Run(o),
                "search" => SearchCommand(o),
                "listen" => Listen.Run(o),
                "serve" => Serve.Server.Run(o),
                "connect" => ClaudeConfig.Connect(_ => o.Force),
                "disconnect" => ClaudeConfig.Disconnect(),
                "guide" => Guide.Run(),
                "stop" => Installed.Stop(),          // for the Windows installer, before an update
                "cleanup" => Installed.CleanUp(),    // for the Windows uninstaller
                "uninstall" => Installed.UninstallMac(),
                _ => throw new ArgumentException($"unknown command '{args[0]}'\n\n{Usage}"),
            };
        }
        catch (Exception e)
        {
            Console.Error.WriteLine("error: " + e.Message);
            return 1;
        }
    }

    static int SearchCommand(Options o)
    {
        var (total, loose, hits) = new Serve.Store(o.DbPath).Search(string.Join(' ', o.Words), new Serve.Filters(Type: o.Type, Library: o.Library), "relevance", o.Library is null ? 3 : 0, o.Limit, 0);
        foreach (var h in hits)
        {
            Console.WriteLine($"{h.Sound.Name}  [{h.Sound.Type}]  {h.Sound.Library}" + (h.Missing.Count > 0 ? $"  (no match for: {string.Join(", ", h.Missing)})" : "") + (h.Loose.Count > 0 ? $"  (loose: {string.Join(", ", h.Loose)})" : ""));
            Console.WriteLine($"    {h.Sound.Path}");
            if (h.Inside.Count > 0) Console.WriteLine($"    inside: {string.Join("; ", h.Inside)}");
        }
        Console.WriteLine($"{total} match all words, {loose} more loosely; {hits.Count} shown");
        return 0;
    }
}

internal sealed class Options
{
    public List<string> Roots = [], Removed = [], Words = [];
    public string DbPath = Path.Combine(Installed.Folder, "kontakt-kompass.db");
    public string? Type, Library, Analyzer, ClapModel, Python;
    public int Limit = 20;
    public bool Full, Force, LimitGiven;

    public static Options Parse(string[] a)
    {
        var o = new Options();
        for (int i = 0; i < a.Length; i++)
        {
            string Next() => i + 1 < a.Length ? a[++i] : throw new ArgumentException($"{a[i]} needs a value");
            switch (a[i])
            {
                case "--root": o.Roots.Add(Path.TrimEndingDirectorySeparator(Path.GetFullPath(Next()))); break;
                case "--remove": o.Removed.Add(Path.TrimEndingDirectorySeparator(Path.GetFullPath(Next()))); break;
                case "--db": o.DbPath = Path.GetFullPath(Next()); break;
                case "--type": o.Type = Next(); break;
                case "--library": o.Library = Next(); break;
                case "--limit": o.Limit = int.Parse(Next()); o.LimitGiven = true; break;
                case "--analyzer": o.Analyzer = Path.GetFullPath(Next()); break;
                case "--clap-model": o.ClapModel = Path.GetFullPath(Next()); break;
                case "--python": o.Python = Path.GetFullPath(Next()); break;
                case "--full": o.Full = true; break;
                case "--force": o.Force = true; break;
                default:
                    if (a[i].StartsWith("--")) throw new ArgumentException($"unknown option '{a[i]}'");
                    o.Words.Add(a[i]);
                    break;
            }
        }
        return o;
    }
}
