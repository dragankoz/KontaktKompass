using System.ComponentModel;
using System.Text.Json.Nodes;
using Microsoft.Data.Sqlite;
using ModelContextProtocol;
using ModelContextProtocol.Server;
using SQLitePCL;

namespace KontaktKompass.Serve;

// Parameter names are snake_case on purpose: they are the tool's argument names on the wire.
#pragma warning disable IDE1006

[McpServerToolType]
internal sealed class KontaktTools(Store store, Ears ears)
{
    const string D_Type = "instrument (nki), snapshot (nksn) or multi (nkm)";
    const string D_Library = "Part of a library name";
    const string D_Tags = "Only sounds with all of these tags, e.g. [\"pad\", \"dark\"] or the maker's own such as \"Bowed Strings\" (see library_overview)";
    const string D_Vendor = "Part of the maker's name, e.g. 'Heavyocity'";
    const string D_Preview = "true: only sounds with a preview recording; false: only those without";
    const string D_Sound = "The 'file' path of a sound, or its exact name if only one has it";

    static int Limit(int n, int max = 100) => n >= 1 && n <= max ? n : throw new McpException($"limit must be 1-{max}");

    [McpServerTool(Name = "search_sounds", ReadOnly = true, Idempotent = true)]
    [Description("Find Kontakt instruments, snapshots and multis by words and/or filters. Best matches first.")]
    public JsonObject SearchSounds(
        [Description("What to look for, e.g. 'dark felt piano', 'evolving metallic pad'. Looks in names, folders, libraries, tags and makers, and in the names of the samples inside instruments")] string? text = null,
        [Description(D_Type)] string? type = null, [Description(D_Library)] string? library = null, [Description(D_Tags)] string[]? tags = null,
        [Description(D_Vendor)] string? vendor = null, [Description("Only snapshots of the instrument with this in its path or name")] string? instrument = null,
        [Description("Key in the name, e.g. 'Am', 'F# minor', '8A'. Few sounds have one")] string? key = null,
        [Description("Also accept keys that mix well with it")] bool compatible_keys = false,
        [Description("Tempo in the name. Few sounds have one")] double? bpm = null, [Description("Allowed difference in BPM")] double bpm_tolerance = 2,
        [Description(D_Preview)] bool? has_preview = null, [Description("relevance, name or random")] string sort = "relevance",
        [Description("At most this many results from one library, for variety; 0 = no limit. Default 3, or no limit when library or instrument is given")] int? max_per_library = null,
        [Description("1-100")] int limit = 20, [Description("Skip this many results")] int offset = 0)
    {
        var filters = new Filters(type, library, tags, vendor, instrument, key, compatible_keys, bpm, bpm_tolerance, has_preview);
        var (total, loose, hits) = store.Search(text, filters, sort, max_per_library ?? (library is null && instrument is null ? 3 : 0), Limit(limit), Math.Max(0, offset));
        return new JsonObject
        {
            ["total_matches"] = total, ["total_loose_matches"] = loose,
            ["results"] = new JsonArray([.. hits.Select(h =>
            {
                var o = Compact(h.Sound);
                if (h.Missing.Count > 0) o["no_match_for"] = string.Join(", ", h.Missing);
                if (h.Loose.Count > 0) o["loose_match_for"] = string.Join(", ", h.Loose);
                if (h.Inside.Count > 0) o["inside"] = string.Join("; ", h.Inside);
                return (JsonNode)o;
            })]),
        };
    }

    [McpServerTool(Name = "similar_sounds", ReadOnly = true, Idempotent = true)]
    [Description("Sounds like a given sound: by its preview recording and tags, or only by tags if it has no preview.")]
    public JsonObject SimilarSounds(
        [Description(D_Sound)] string sound, [Description(D_Type)] string? type = null, [Description(D_Library)] string? library = null,
        [Description(D_Tags)] string[]? tags = null, [Description(D_Preview)] bool? has_preview = null,
        [Description("Leave out the sound's own library")] bool other_libraries = false,
        [Description("auto (preview recording and tags), audio or tags")] string compare = "auto", [Description("1-100")] int limit = 15)
    {
        if (compare is not ("auto" or "audio" or "tags")) throw new McpException("compare must be auto, audio or tags");
        var filters = new Filters(type, library, tags, HasPreview: has_preview);
        Sound source;
        List<(Sound sound, double score)>? similar = null;
        using (var db = store.Open())
        {
            source = Store.Find(db, sound);
            if (compare != "tags") similar = ears.Similar(db, source, filters, compare == "audio", other_libraries, Limit(limit));
        }
        if (similar is null && compare == "audio") throw new McpException("this sound has no preview that was listened to; compare by tags instead");
        var compared = similar is null ? "tags" : compare == "audio" ? "audio" : "audio and tags";
        if (similar is null)
        {
            using var db = store.Open();
            if (source.MakerTags is null && source.GuessedTags is null) throw new McpException("this sound has no tags or preview to compare; search by words instead");
            similar = Store.Best(db, Store.TagLikeness(db, source, filters).Select(p => (p.Key, p.Value)), source, other_libraries, 3, Limit(limit));
        }
        return new JsonObject
        {
            ["source"] = Compact(source), ["compared"] = compared,
            ["results"] = new JsonArray([.. similar.Select(s => { var o = Compact(s.sound); o["score"] = s.score; return (JsonNode)o; })]),
        };
    }

    [McpServerTool(Name = "describe_sound", ReadOnly = true, Idempotent = true)]
    [Description("Find sounds by what they sound like, by comparing a description with their preview recordings; words found in names and tags count too.")]
    public JsonObject DescribeSound(
        [Description("What it should sound like, in English, e.g. 'a warm analog bass', 'distant metallic drone'")] string description,
        [Description(D_Type)] string? type = null, [Description(D_Library)] string? library = null, [Description(D_Tags)] string[]? tags = null, [Description(D_Vendor)] string? vendor = null,
        [Description("At most this many results from one library; 0 = no limit. Default 3, or no limit when library is given")] int? max_per_library = null,
        [Description("1-100")] int limit = 15)
    {
        var found = ears.Describe(description, new Filters(type, library, tags, vendor), max_per_library ?? (library is null ? 3 : 0), Limit(limit));
        return new JsonObject { ["results"] = new JsonArray([.. found.Select(s => { var o = Compact(s.sound); o["score"] = s.score; return (JsonNode)o; })]) };
    }

    [McpServerTool(Name = "get_sound", ReadOnly = true, Idempotent = true)]
    [Description("Everything known about one sound. For an instrument also its snapshots, by folder.")]
    public JsonObject GetSound([Description(D_Sound)] string sound)
    {
        using var db = store.Open();
        var s = Store.Find(db, sound);
        var o = Compact(s);
        foreach (var row in Rows(db, "select s.author, s.vendor, s.description, case when not s.inside_shared then s.inside end as inside, case when s.inside_shared then substr(s.inside, 1, 1000) end as inside_shared_by_many_instruments, s.size, s.modified, l.path as library_folder, l.product, l.company from sounds s join libraries l on l.id = s.library_id where s.id = $p0", s.Id))
            foreach (var (k, v) in row!.AsObject().ToList())
                if (v is not null) o[k] = v.DeepClone();
        if (s.Type == "nki")
        {
            var n = Store.Scalar(db, "select count(*) from sounds where instrument = $p0", s.Path);
            o["snapshots"] = n;
            if (n > 0) o["snapshot_folders"] = Rows(db, "select folder, count(*) as snapshots from sounds where instrument = $p0 group by 1 order by 1 limit 100", s.Path);
        }
        return o;
    }

    [McpServerTool(Name = "list_libraries", ReadOnly = true, Idempotent = true)]
    [Description("Libraries with their maker, number of sounds and most common tags.")]
    public JsonObject ListLibraries(
        [Description("Part of a library, product or company name")] string? query = null,
        [Description("1-100")] int limit = 50, [Description("Skip this many")] int offset = 0)
    {
        using var db = store.Open();
        const string where = "where $p0 is null or l.name like '%' || $p0 || '%' or l.product like '%' || $p0 || '%' or l.company like '%' || $p0 || '%'";
        query = string.IsNullOrWhiteSpace(query) ? null : query.Trim();
        var rows = Rows(db, $"""
            select l.name, l.product, l.company, l.path as folder, sum(s.type = 'nki') as instruments, sum(s.type = 'nksn') as snapshots, sum(s.type = 'nkm') as multis,
                sum(s.maker_tags is not null) as with_maker_tags, sum(s.preview is not null) as with_preview,
                (select group_concat(tag, ', ') from (select t.tag from tags t join sounds x on x.id = t.sound_id where x.library_id = l.id group by 1 order by count(*) desc limit 8)) as top_tags
            from libraries l join sounds s on s.library_id = l.id {where} group by l.id order by l.name collate nocase limit $p1 offset $p2
            """, query, Limit(limit), Math.Max(0, offset));
        return new JsonObject { ["total"] = Store.Scalar(db, $"select count(*) from libraries l {where}", query), ["libraries"] = rows };
    }

    [McpServerTool(Name = "library_overview", ReadOnly = true, Idempotent = true)]
    [Description("Totals, and the tags that the filters accept with how many sounds have them.")]
    public JsonObject LibraryOverview()
    {
        using var db = store.Open();
        JsonObject Tags(string source, int n)
        {
            var o = new JsonObject();
            using var c = Store.Command(db, "select tag, count(*) from tags where source = $p0 group by 1 order by 2 desc limit $p1", [source, n]);
            using var r = c.ExecuteReader();
            while (r.Read()) o[r.GetString(0)] = r.GetInt64(1);
            return o;
        }
        return new JsonObject
        {
            ["totals"] = Rows(db, "select count(*) as sounds, sum(type = 'nki') as instruments, sum(type = 'nksn') as snapshots, sum(type = 'nkm') as multis, count(distinct library_id) as libraries, sum(maker_tags is not null) as with_maker_tags, sum(preview is not null) as with_preview, sum(key is not null) as with_key, sum(bpm is not null) as with_bpm from sounds")[0]!.DeepClone(),
            ["maker_tags"] = Tags("maker", 150), ["guessed_tags"] = Tags("guessed", 80),
            ["index"] = Rows(db, "select key, value from info"),
        };
    }

    // SQLite authorizer action codes that a plain SELECT needs.
    static readonly HashSet<int> AllowedSql = [raw.SQLITE_SELECT, raw.SQLITE_READ, raw.SQLITE_FUNCTION, raw.SQLITE_RECURSIVE];

    [McpServerTool(Name = "run_sql", ReadOnly = true, Idempotent = true)]
    [Description("One read-only SELECT on the index. Tables: sounds(id, library_id, name, type, folder, path, instrument, preview, author, vendor, description, maker_tags, guessed_tags, inside, inside_shared, key, bpm, size, modified), libraries(id, name, path, root, product, company), tags(sound_id, tag, source = maker or guessed), sounds_fts, info.")]
    public JsonObject RunSql([Description("SELECT or WITH ... SELECT")] string sql, [Description("1-500")] int max_rows = 100)
    {
        Limit(max_rows, 500);
        using var db = store.Open();
        raw.sqlite3_set_authorizer(db.Handle, (strdelegate_authorizer)((_, action, _, _, _, _) => AllowedSql.Contains(action) ? raw.SQLITE_OK : raw.SQLITE_DENY), null);
        try
        {
            using var c = Store.Command(db, sql, []);
            using var r = c.ExecuteReader();
            var rows = new JsonArray();
            bool more = false;
            while (r.Read())
            {
                if (rows.Count == max_rows) { more = true; break; }
                rows.Add(new JsonArray([.. Enumerable.Range(0, r.FieldCount).Select(i => Node(r, i))]));
            }
            return new JsonObject { ["columns"] = new JsonArray([.. Enumerable.Range(0, r.FieldCount).Select(i => (JsonNode)r.GetName(i))]), ["rows"] = rows, ["truncated"] = more };
        }
        catch (Exception e) when (e is SqliteException or InvalidOperationException)
        {
            throw new McpException($"SQL error: {e.Message} (only one read-only SELECT is allowed)");
        }
    }

    // ------------------------------------------------------------ helpers

    static JsonObject Compact(Sound s)
    {
        var o = new JsonObject { ["name"] = s.Name, ["type"] = s.Type, ["library"] = s.Library };
        void Add(string k, JsonNode? v) { if (v is not null && v.ToString() != "") o[k] = v; }
        Add("folder", s.Folder);
        Add("maker", s.Vendor);
        Add("maker_tags", s.MakerTags);
        Add("guessed_tags", s.GuessedTags);
        Add("key", s.Key);
        Add("bpm", s.Bpm);
        o["file"] = s.Path;
        Add("instrument", s.Instrument);
        Add("preview", s.Preview);
        return o;
    }

    static JsonArray Rows(SqliteConnection db, string sql, params object?[] args)
    {
        var l = new JsonArray();
        using var c = Store.Command(db, sql, args);
        using var r = c.ExecuteReader();
        while (r.Read())
        {
            var o = new JsonObject();
            for (int i = 0; i < r.FieldCount; i++) o[r.GetName(i)] = Node(r, i);
            l.Add(o);
        }
        return l;
    }

    static JsonNode? Node(SqliteDataReader r, int i) => r.IsDBNull(i) ? null : r.GetValue(i) switch
    {
        long n => n,
        double d => d,
        byte[] b => $"<{b.Length} bytes>",
        var v => v.ToString() is { Length: > 2000 } s ? s[..2000] : v.ToString(),
    };
}
