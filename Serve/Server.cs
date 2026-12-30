using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using ModelContextProtocol.Protocol;

namespace KontaktKompass.Serve;

/// <summary>The 'serve' command: an MCP server (stdio) over the index.</summary>
internal static class Server
{
    const string Instructions = """
        Search the user's Native Instruments Kontakt libraries: instruments (.nki), snapshots (.nksn: a saved sound of an
        instrument) and multis (.nkm: several instruments together).

        - search_sounds: words in plain language, optionally with filters. The first thing to try. Results that lack some of the
          words say so in 'no_match_for', and 'loose_match_for' means only a broader tag fits, e.g. flute (as woodwind) may be an
          oboe. Tell the user when a result is only a partial or loose match.
        - similar_sounds: sounds whose tags resemble those of a given one.
        - get_sound: everything known about one sound, with the snapshots of an instrument.
        - library_overview, list_libraries: what there is, and the tags that filters accept.
        - run_sql: read-only SQL on the index, for anything else.

        'maker_tags' were stored in the file by the people who made the sound. 'guessed_tags', 'key' and 'bpm' are only guesses
        from file and folder names. Nothing here has listened to the sounds, so do not claim how one sounds beyond its tags and
        name. 'preview' is a short .ogg recording of the sound, if it has one. When a search finds little, try fewer or more
        general words, or a tag from library_overview.

        'file' is the full path. To use a snapshot, its 'instrument' must be loaded in Kontakt first, and then the snapshot is
        chosen in Kontakt's snapshot menu. This server only searches; it can't load anything itself.
        """;

    public static int Run(Options o)
    {
        var builder = Host.CreateEmptyApplicationBuilder(settings: null);
        // stdout carries the protocol: all logging goes to stderr.
        builder.Logging.AddConsole(c => c.LogToStandardErrorThreshold = LogLevel.Trace).SetMinimumLevel(LogLevel.Warning);
        builder.Services.AddSingleton(new Store(o.DbPath));
        builder.Services
            .AddMcpServer(s =>
            {
                s.ServerInfo = new Implementation { Name = "kontakt-library", Version = Program.Version };
                s.ServerInstructions = Instructions;
            })
            .WithStdioServerTransport()
            .WithTools<KontaktTools>();
        builder.Build().Run();
        return 0;
    }
}
