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
        - describe_sound: finds sounds by how their preview recording sounds ("warm analog bass", "breathy flute over a drone").
          Use it when the request is about character, or when names and tags find little. Only sounds with a preview can be
          found. It always returns something: check it against the names and tags. The model hears character better than it
          recognises instruments, so for a certain kind of sound add a tags filter, such as ["bass"].
        - similar_sounds: sounds like a given one, by its preview recording and tags, or only tags if it has no preview;
          'compared' says which.
        - get_sound: everything known about one sound, with the snapshots of an instrument.
        - library_overview, list_libraries: what there is, and the tags that filters accept.
        - run_sql: read-only SQL on the index, for anything else.

        'maker_tags' were stored in the file by the people who made the sound. 'guessed_tags', 'key' and 'bpm' are only guesses
        from file and folder names. search_sounds knows only names and tags. In describe_sound and similar_sounds, 'score' is how
        close a model finds the recordings; compare it only within one answer. You have not heard the sounds yourself. 'preview' is a short .ogg recording of the sound, if it has one. When a search finds little, try fewer or more
        general words, or a tag from library_overview.

        'inside' lists names of samples and groups in an instrument, with how many differ only in number: "classic hit (52)". It is
        read from unprotected instruments only, mostly packs that Kontakt's own library list doesn't show. In a search result it
        has just the names that match. Tell the user which of them to look for after loading the instrument.

        'file' is the full path. To use a snapshot, its 'instrument' must be loaded in Kontakt first, and then the snapshot is
        chosen in Kontakt's snapshot menu. This server only searches; it can't load anything itself.
        """;

    public static int Run(Options o)
    {
        var builder = Host.CreateEmptyApplicationBuilder(settings: null);
        // stdout carries the protocol: all logging goes to stderr.
        builder.Logging.AddConsole(c => c.LogToStandardErrorThreshold = LogLevel.Trace).SetMinimumLevel(LogLevel.Warning);
        builder.Services.AddSingleton(new Store(o.DbPath));
        builder.Services.AddSingleton<Ears>();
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
