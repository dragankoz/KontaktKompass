using System.Numerics.Tensors;
using System.Runtime.InteropServices;
using Microsoft.Data.Sqlite;
using ModelContextProtocol;

namespace KontaktKompass.Serve;

/// <summary>What 'listen' heard in the previews: one vector per preview, compared with each other or with a description.</summary>
internal sealed class Ears(Store store)
{
    static readonly string NotYet = $"the previews have not been listened to yet ({Installed.How("listen")})";

    sealed record Heard(string Stamp, Dictionary<string, int> Index, float[] Data, int Dim, string? ModelDir, float[]? Probe, string? ProbeText);

    readonly Lock _lock = new();
    Heard? _heard;
    ClapText? _clap;
    string? _clapDir;

    /// <summary>Loaded on first use, and again after a new 'listen'.</summary>
    Heard Load()
    {
        var file = Listen.DbFor(store.DbPath);
        lock (_lock)
        {
            if (!File.Exists(file)) throw new McpException(NotYet);
            var f = new FileInfo(file);
            var stamp = $"{f.LastWriteTimeUtc.Ticks} {f.Length}";
            if (_heard?.Stamp == stamp) return _heard;
            using var db = Store.OpenFile(file);
            object? Info(string key) { using var c = Store.Command(db, "select value from info where key = $p0", [key]); return c.ExecuteScalar(); }
            var (index, data, dim) = (new Dictionary<string, int>(OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal), new List<float>(), 0);
            using (var c = Store.Command(db, "select preview, vector from vectors where vector is not null", []))
            using (var r = c.ExecuteReader())
                while (r.Read())
                {
                    var v = Unit((byte[])r.GetValue(1));
                    dim = v.Length;
                    index[r.GetString(0)] = index.Count;
                    data.AddRange(v);
                }
            if (index.Count == 0) throw new McpException(NotYet);
            return _heard = new(stamp, index, [.. data], dim, Info("clap_model") as string, Info("probe") is byte[] b ? Unit(b) : null, Info("probe_text") as string);
        }
    }

    static float[] Unit(byte[] halves)
    {
        var v = new float[halves.Length / 2];
        TensorPrimitives.ConvertToSingle(MemoryMarshal.Cast<byte, Half>(halves), v);
        var n = TensorPrimitives.Norm<float>(v);
        if (n > 0) TensorPrimitives.Divide(v, n, v);
        return v;
    }

    float[] Embed(Heard h, string text)
    {
        var dir = h.ModelDir ?? throw new McpException("searching by description needs the CLAP text model of SampleKompass (run: KontaktKompass listen --clap-model PATH)");
        lock (_lock)
        {
            if (_clapDir != dir)
            {
                ClapText clap;
                try { clap = new ClapText(dir); }
                catch (FileNotFoundException e) { throw new McpException(e.Message); }
                if (h.Probe is not null && TensorPrimitives.Dot<float>(h.Probe, clap.Embed(h.ProbeText!)) < 0.99f)
                {
                    clap.Dispose();
                    throw new McpException("the CLAP text model does not belong to the model that listened to the previews");
                }
                _clap?.Dispose();
                (_clap, _clapDir) = (clap, dir);
            }
            return _clap!.Embed(text);
        }
    }

    /// <summary>How much words found in names and tags add to the likeness of the recording (both 0 to 1). The model hears character
    /// and texture well, but often not which instrument it is.</summary>
    const double NameWeight = 0.25, TagWeight = 0.3;

    public List<(Sound sound, double score)> Describe(string text, Filters filters, int perLibrary, int limit)
    {
        if (string.IsNullOrWhiteSpace(text)) throw new McpException("description is empty");
        var h = Load();
        var q = Embed(h, text.Trim());
        using var db = store.Open();
        var named = Store.Matches(db, text, filters).ToDictionary(m => m.Id, m => m.Score);
        return Store.Best(db, Likeness(db, h, q, filters).Select(l => (l.id, l.score + NameWeight * named.GetValueOrDefault(l.id))), null, false, perLibrary, limit);
    }

    /// <summary>Sounds like this one, by recording and, unless audioOnly, tags. Null when it has no preview that was listened to.</summary>
    public List<(Sound sound, double score)>? Similar(SqliteConnection db, Sound source, Filters filters, bool audioOnly, bool otherLibraries, int limit)
    {
        if (source.Preview is null || !File.Exists(Listen.DbFor(store.DbPath))) return null;
        var h = Load();
        if (!h.Index.TryGetValue(source.Preview, out var i)) return null;
        var tags = audioOnly ? [] : Store.TagLikeness(db, source, filters);
        return Store.Best(db, Likeness(db, h, h.Data.AsSpan(i * h.Dim, h.Dim).ToArray(), filters).Select(l => (l.id, l.score + TagWeight * tags.GetValueOrDefault(l.id))), source, otherLibraries, 3, limit);
    }

    static List<(long id, double score)> Likeness(SqliteConnection db, Heard h, float[] q, Filters filters)
    {
        if (q.Length != h.Dim) throw new McpException($"the model gives {q.Length} numbers, the previews have {h.Dim}");
        var (where, args) = filters.Build();
        var found = new List<(long, double)>();
        using var c = Store.Command(db, $"select s.id, s.preview from {Store.From} where s.preview is not null and {string.Join(" and ", where)}", args);
        using var r = c.ExecuteReader();
        while (r.Read())
            if (h.Index.TryGetValue(r.GetString(1), out var i)) found.Add((r.GetInt64(0), TensorPrimitives.Dot<float>(h.Data.AsSpan(i * h.Dim, h.Dim), q)));
        return found;
    }
}
