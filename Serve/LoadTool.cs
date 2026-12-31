using System.ComponentModel;
using System.Text.Json.Nodes;
using ModelContextProtocol;
using ModelContextProtocol.Server;

namespace KontaktKompass.Serve;

/// <summary>Only offered when loading into Live was switched on in the guided window.</summary>
[McpServerToolType]
internal sealed class LoadTool(Store store)
{
    static readonly SemaphoreSlim One = new(1);

    [McpServerTool(Name = "load_sound", ReadOnly = false, Destructive = false, Idempotent = false)]
    [Description("Load an instrument or snapshot into the open Ableton Live set, on a new MIDI track, in Kontakt 8. Only when the user asks for it. Live must not be playing.")]
    public async Task<JsonObject> LoadSound([Description("The sound's 'file' from a search result")] string file)
    {
        string path;
        using (var db = store.Open())
        {
            var s = Store.Find(db, file);
            if (s.Type == "nkm") throw new McpException("multis can't be loaded, only instruments and snapshots");
            path = s.Path;
        }
        if (!await One.WaitAsync(0)) throw new McpException("another sound is still being loaded; wait for it");
        try
        {
            var (code, output) = await Loader.Capture(path);
            if (code != 0) throw new McpException("not loaded:\n" + output);
            return new JsonObject { ["loaded"] = path, ["log"] = output };
        }
        finally { One.Release(); }
    }
}
