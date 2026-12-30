using Microsoft.Data.Sqlite;
using ModelContextProtocol;

namespace KontaktKompass.Serve;

internal sealed record Sound(long Id, string Name, string Type, string Library, string Folder, string Path, string? Instrument, string? Preview,
    string? Vendor, string? MakerTags, string? GuessedTags, string? Key, long? Bpm, string? Inside);

/// <summary>A result. Missing: words of the request that nothing in this sound matched. Loose: words matched only through a tag, "flute (as woodwind)". Inside: names in the instrument that match.</summary>
internal sealed record Hit(Sound Sound, double Score, List<string> Missing, List<string> Loose, List<string> Inside);

internal sealed record Filters(string? Type = null, string? Library = null, string[]? Tags = null, string? Vendor = null, string? Instrument = null, string? Key = null,
    bool CompatibleKeys = false, double? Bpm = null, double BpmTolerance = 2, bool? HasPreview = null)
{
    public (List<string> where, List<object?> args) Build()
    {
        var (where, args) = (new List<string> { "1 = 1" }, new List<object?>());
        string Arg(object? v) { args.Add(v); return "$p" + (args.Count - 1); }
        string Part(string v) => Arg("%" + v.Replace("!", "!!").Replace("%", "!%").Replace("_", "!_") + "%") + " escape '!'";
        if (!string.IsNullOrWhiteSpace(Type))
        {
            var t = Type.Trim().ToLowerInvariant().TrimStart('.').TrimEnd('s') switch
            {
                "nki" or "instrument" => "nki", "nksn" or "snapshot" => "nksn", "nkm" or "multi" => "nkm",
                _ => throw new McpException("type must be instrument (nki), snapshot (nksn) or multi (nkm)"),
            };
            where.Add($"s.type = {Arg(t)}");
        }
        if (!string.IsNullOrWhiteSpace(Library)) { var p = Part(Library.Trim()); where.Add($"(l.name like {p} or l.product like {p})"); }
        if (!string.IsNullOrWhiteSpace(Vendor)) { var p = Part(Vendor.Trim()); where.Add($"(s.vendor like {p} or s.author like {p} or l.company like {p})"); }
        if (!string.IsNullOrWhiteSpace(Instrument)) where.Add($"s.instrument like {Part(Instrument.Trim())}");
        foreach (var tag in Tags ?? [])
        {
            if (string.IsNullOrWhiteSpace(tag)) continue;
            var any = Words.TagsOf(tag.Trim().ToLowerInvariant()).Append(tag.Trim().ToLowerInvariant()).Distinct().Select(t => Arg(t));
            where.Add($"s.id in (select sound_id from tags where tag in ({string.Join(", ", any)}))");
        }
        if (!string.IsNullOrWhiteSpace(Key))
        {
            var k = Keys.Parse(Key) ?? throw new McpException($"'{Key}' is not a key; use e.g. 'Am', 'F# minor', 'Eb major' or '8A'");
            where.Add($"s.key in ({string.Join(", ", Keys.Accepted(k, CompatibleKeys).Select(a => Arg(a)))})");
        }
        if (Bpm is { } bpm) where.Add($"s.bpm between {Arg(bpm - BpmTolerance)} and {Arg(bpm + BpmTolerance)}");
        if (HasPreview is { } has) where.Add($"s.preview is {(has ? "not " : "")}null");
        return (where, args);
    }
}

/// <summary>Read-only access to the index. Every call opens the file briefly, so 'index' can swap in a new one while the server runs.</summary>
internal sealed class Store(string path)
{
    public string DbPath => path;

    public SqliteConnection Open() => File.Exists(path) ? OpenFile(path) : throw new McpException($"no index yet: {path} (build it with: KontaktKompass index --root PATH)");

    public static SqliteConnection OpenFile(string file)
    {
        var db = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = file, Mode = SqliteOpenMode.ReadOnly, Pooling = false }.ToString());
        db.Open();
        return db;
    }

    public static SqliteCommand Command(SqliteConnection db, string sql, IReadOnlyList<object?> args)
    {
        var c = db.CreateCommand();
        c.CommandText = sql;
        for (int i = 0; i < args.Count; i++) c.Parameters.AddWithValue("$p" + i, args[i] ?? DBNull.Value);
        return c;
    }

    public const string Columns = "s.id, s.name, s.type, l.name, s.folder, s.path, s.instrument, s.preview, coalesce(s.vendor, s.author, l.company), s.maker_tags, s.guessed_tags, s.key, s.bpm, case when s.inside_shared then null else s.inside end";
    public const string From = "sounds s join libraries l on l.id = s.library_id";

    public static Sound Read(SqliteDataReader r)
    {
        string? T(int i) => r.IsDBNull(i) ? null : r.GetString(i);
        return new(r.GetInt64(0), r.GetString(1), r.GetString(2), r.GetString(3), r.GetString(4), r.GetString(5), T(6), T(7), T(8), T(9), T(10), T(11), r.IsDBNull(12) ? null : r.GetInt64(12), T(13));
    }

    static string Stem(string plain) => plain.Length > 3 && plain[^1] == 's' ? plain[..^1] : plain;

    /// <summary>The names inside an instrument that have the most of these words.</summary>
    static List<string> InsideWith(string? inside, List<string> words)
    {
        var l = (inside ?? "").Split("; ").Select(p => (p, n: words.Count(w => (" " + p).Contains(" " + w, StringComparison.Ordinal)))).Where(p => p.n > 0).ToList();
        return [.. l.Where(p => p.n == l.Max(x => x.n)).Select(p => p.p).Take(5)];
    }

    // Columns of sounds_fts, and how much a word found there says about the sound.
    static readonly double[] Weight = [1.0, 0.8, 0.5, 0.95, 0.7, 0.35, 0.3, 0.6];
    const int Folder = 1, Maker = 3, Guessed = 4, LibraryGuessed = 5, InsideNames = 7;

    public sealed record Match(long Id, double Score, List<string> Missing, List<string> Loose, string Name, string Library);

    /// <summary>All sounds that match the filters and at least one of the words, with a score from 0 to 1; not sorted.</summary>
    public static List<Match> Matches(SqliteConnection db, string? text, Filters filters)
    {
        var (where, args) = filters.Build();
        var words = string.IsNullOrWhiteSpace(text) ? [] : Words.Query(text);
        var found = new List<Match>();
        if (words.Count == 0)
        {
            using var c = Command(db, $"select s.id, s.name, l.name from {From} where {string.Join(" and ", where)}", args);
            using var r = c.ExecuteReader();
            while (r.Read()) found.Add(new(r.GetInt64(0), 0, [], [], r.GetString(1), r.GetString(2)));
        }
        else
        {
            var terms = words.Select(w => (word: w, plain: Words.Plain(w), tags: Words.TagsOf(w).Concat(Words.LooseTagsOf(w)).Select(Words.Plain).ToList(), kind: Words.IsKind(w), weight: Words.Importance(w))).ToList();
            var allWeight = terms.Sum(t => t.weight);
            static string Quote(string s) => $"\"{s.Replace("\"", "")}\"";
            var match = string.Join(" OR ", terms.SelectMany(t => t.tags.Select(Quote).Append(Quote(Stem(t.plain)) + (t.plain.Length >= 3 ? "*" : ""))).Distinct());
            where.Add($"sounds_fts match $p{args.Count}");
            args.Add(match);
            using var c = Command(db, $"select s.id, s.name, l.name, sounds_fts.name, sounds_fts.folder, sounds_fts.library, maker, guessed, library_guessed, people, sounds_fts.inside, (select count(*) from tags where sound_id = s.id and source = 'maker') from sounds_fts join sounds s on s.id = sounds_fts.rowid join libraries l on l.id = s.library_id where {string.Join(" and ", where)}", args);
            using var r = c.ExecuteReader();
            var fields = new string[Weight.Length];
            while (r.Read())
            {
                for (int i = 0; i < fields.Length; i++) fields[i] = $" {r.GetString(i + 3)} ";
                double score = 0, covered = 0;
                var weight = (double[])Weight.Clone();
                weight[Maker] *= Math.Min(1, Math.Sqrt(8.0 / Math.Max(1, r.GetInt64(Weight.Length + 3))));
                // One name among hundreds inside says less.
                weight[InsideNames] *= Math.Clamp(Math.Sqrt(20.0 / (1 + fields[InsideNames].Length / 20.0)), 0.4, 1);
                bool otherKind = Words.NamesFamily(fields[Maker]);
                var (missing, loose) = (new List<string>(), new List<string>());
                foreach (var t in terms)
                {
                    double best = 0;
                    // A folder "Leads & Basses" says little when the maker calls the sound a lead.
                    weight[Folder] = otherKind && t.kind && !t.tags.Append(t.plain).Any(k => fields[Maker].Contains($" {k} ", StringComparison.Ordinal)) ? 0.6 * Weight[Folder] : Weight[Folder];
                    for (int i = 0; i < fields.Length; i++)
                        if (fields[i].Contains($" {t.plain} ", StringComparison.Ordinal)) best = Math.Max(best, weight[i]);
                        else if (Stem(t.plain) is var stem && stem != t.plain && fields[i].Contains($" {stem} ", StringComparison.Ordinal)) best = Math.Max(best, 0.95 * weight[i]);
                        else if (t.plain.Length >= 3 && fields[i].Contains(" " + t.plain, StringComparison.Ordinal)) best = Math.Max(best, 0.85 * weight[i]);
                    string? via = null;
                    foreach (var tag in t.tags)
                        foreach (var i in (int[])[Maker, Guessed, LibraryGuessed])
                            if (fields[i].Contains($" {tag} ", StringComparison.Ordinal) && (t.plain == tag + "s" ? 0.95 : 0.5) * weight[i] is var w && w > best)
                                (best, via) = (w, t.plain == tag + "s" ? null : tag);
                    if (via is not null) loose.Add($"{t.word} (as {via})");
                    if (best == 0) missing.Add(t.word); else covered += t.weight;
                    score += best * t.weight;
                }
                if (missing.Count < terms.Count) found.Add(new(r.GetInt64(0), score / allWeight * (0.85 + 0.15 * covered / allWeight), missing, loose, r.GetString(1), r.GetString(2)));
            }
        }
        return found;
    }

    /// <summary>
    /// Sounds matching the filters and any of the words, best first. What counts is where a word was found (the name says more than
    /// the library), what it is (the kind of sound, "bass", more than its character, "warm"), and that every word is there. A
    /// maker's tag counts less in a sound with very many tags.
    /// A word also matches, for less, through its tag ("evil" -> dark, but also "flute" -> woodwind). Copies of a sound within a
    /// library are shown once, and with perLibrary > 0 at most that many per library. total: sounds that match every word; loose: those that need a tag for it.
    /// </summary>
    public (int total, int loose, List<Hit> hits) Search(string? text, Filters filters, string sort, int perLibrary, int limit, int offset)
    {
        using var db = Open();
        var found = Matches(db, text, filters);
        int total = found.Count(f => f.Missing.Count == 0 && f.Loose.Count == 0), looser = found.Count(f => f.Missing.Count == 0) - total;
        found = sort switch
        {
            "relevance" => [.. found.OrderByDescending(f => Math.Round(f.Score, 3)).ThenBy(f => f.Name.Length).ThenBy(f => f.Name, StringComparer.OrdinalIgnoreCase)],
            "name" => [.. found.OrderBy(f => f.Missing.Count).ThenBy(f => f.Name, StringComparer.OrdinalIgnoreCase)],
            "random" => [.. found.OrderBy(f => f.Missing.Count).ThenBy(_ => Random.Shared.Next())],
            _ => throw new McpException("sort must be relevance, name or random"),
        };
        var (seen, count, page) = (new HashSet<string>(StringComparer.OrdinalIgnoreCase), new Dictionary<string, int>(), new List<(long id, double score, List<string> missing, List<string> loose)>());
        foreach (var f in found)
        {
            if (page.Count == offset + limit) break;
            if (!seen.Add(f.Library + "\n" + f.Name)) continue;
            var n = count.GetValueOrDefault(f.Library);
            if (perLibrary > 0 && n >= perLibrary) continue;
            count[f.Library] = n + 1;
            page.Add((f.Id, f.Score, f.Missing, f.Loose));
        }
        page = [.. page.Skip(offset)];
        var rows = ById(db, page.Select(p => p.id));
        var plain = string.IsNullOrWhiteSpace(text) ? [] : Words.Query(text).Select(w => Stem(Words.Plain(w))).Where(w => w.Length > 2).ToList();
        return (total, looser, [.. page.Select(p => new Hit(rows[p.id], Math.Round(p.score, 3), p.missing, p.loose, InsideWith(rows[p.id].Inside, plain)))]);
    }

    public static Dictionary<long, Sound> ById(SqliteConnection db, IEnumerable<long> ids)
    {
        var d = new Dictionary<long, Sound>();
        using var c = Command(db, $"select {Columns} from {From} where s.id in ({string.Join(", ", ids)})", []);
        using var r = c.ExecuteReader();
        while (r.Read()) { var s = Read(r); d[s.Id] = s; }
        return d;
    }

    /// <summary>A sound by path, or by a name that only one sound has.</summary>
    public static Sound Find(SqliteConnection db, string sound)
    {
        sound = sound.Trim().Trim('"');
        foreach (var column in new[] { "path", "name" })
        {
            using var c = Command(db, $"select {Columns} from {From} where s.{column} = $p0 collate nocase limit 2", [sound]);
            using var r = c.ExecuteReader();
            if (!r.Read()) continue;
            var s = Read(r);
            return r.Read() ? throw new McpException($"more than one sound is called '{sound}': use the 'file' path from the search results") : s;
        }
        throw new McpException($"no such sound: {sound}");
    }

    /// <summary>How much the tags of other sounds resemble those of this one, the best being 1. Rare tags count more than common
    /// ones such as "Sample-based"; tags guessed from names count less, except those from the sound's own name, which count most.</summary>
    public static Dictionary<long, double> TagLikeness(SqliteConnection db, Sound source, Filters filters)
    {
        var (where, args) = filters.Build();
        string Arg(object? v) { args.Add(v); return "$p" + (args.Count - 1); }
        where.Add($"s.id <> {Arg(source.Id)}");
        var total = Scalar(db, "select count(*) from sounds");
        var named = Words.Tags(Words.Plain(source.Name)).SelectMany(t => t).ToHashSet();
        var own = new List<string>();
        using (var c = Command(db, "select t.tag, t.source, (select count(*) from tags u where u.tag = t.tag) from tags t where t.sound_id = $p0", [source.Id]))
        using (var r = c.ExecuteReader())
            while (r.Read())
                own.Add($"({Arg(r.GetString(0))}, {Arg(Math.Log((double)total / r.GetInt64(2)) * (named.Contains(r.GetString(0)) ? 2 : r.GetString(1) == "maker" ? 1 : 0.5))})");
        var scores = new Dictionary<long, double>();
        if (own.Count == 0) return scores;
        using (var c = Command(db, $"""
            with own(tag, weight) as (values {string.Join(", ", own)}),
                 shared as (select t.sound_id id, sum(o.weight * case t.source when 'maker' then 1 else 0.8 end) w from own o join tags t on t.tag = o.tag group by 1)
            select s.id, x.w / sqrt((select count(*) from tags where sound_id = s.id) + 3.0)
            from shared x join sounds s on s.id = x.id join libraries l on l.id = s.library_id where {string.Join(" and ", where)}
            """, args))
        using (var r = c.ExecuteReader())
            while (r.Read()) scores[r.GetInt64(0)] = r.GetDouble(1);
        var best = scores.Count == 0 ? 1 : scores.Values.Max();
        return scores.ToDictionary(p => p.Key, p => best > 0 ? p.Value / best : 0);
    }

    /// <summary>The best of these, without copies of a sound within a library or of the source, and at most perLibrary per library (0: no limit).</summary>
    public static List<(Sound sound, double score)> Best(SqliteConnection db, IEnumerable<(long id, double score)> scored, Sound? source, bool otherLibraries, int perLibrary, int limit)
    {
        var (page, seen, count) = (new List<(Sound, double)>(), new HashSet<string>(StringComparer.OrdinalIgnoreCase), new Dictionary<string, int>());
        foreach (var part in scored.OrderByDescending(f => f.score).ThenBy(f => f.id).Chunk(500))
        {
            var rows = ById(db, part.Select(p => p.id));
            foreach (var (id, score) in part)
            {
                var s = rows[id];
                if (source is not null && s.Library == source.Library && (otherLibraries || s.Name == source.Name)) continue;
                if (!seen.Add(s.Library + "\n" + s.Name)) continue;
                var n = count.GetValueOrDefault(s.Library);
                if (perLibrary > 0 && n >= perLibrary) continue;
                count[s.Library] = n + 1;
                page.Add((s, Math.Round(score, 3)));
                if (page.Count == limit) return page;
            }
        }
        return page;
    }

    public static long Scalar(SqliteConnection db, string sql, params object?[] args)
    {
        using var c = Command(db, sql, args);
        return Convert.ToInt64(c.ExecuteScalar());
    }
}
