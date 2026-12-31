using System.Diagnostics;
using System.Text.Json;
using Microsoft.Data.Sqlite;

namespace KontaktKompass;

/// <summary>One file, as found on disk; everything else in the index is worked out from these.</summary>
internal sealed record SoundFile(string Path, string Root, string Library, long Size, string Modified, string? Preview, SoundInfo Info, string? Inside = null);

internal sealed record LibraryInfo(string Path, string Root, string Name, string? Product, string? Company);

/// <summary>The 'index' command: every .nki, .nksn and .nkm under the roots -> kontakt-kompass.db.</summary>
internal static partial class Indexer
{
    const int SchemaVersion = 3;
    static readonly string[] Types = [".nki", ".nksn", ".nkm"];

    static readonly EnumerationOptions All = new() { IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint };

    const string Schema = """
        create table info(key text primary key, value text);
        create table libraries(id integer primary key, name text, path text unique, root text, product text, company text);
        create table sounds(id integer primary key, library_id integer references libraries(id), name text, type text, folder text,
            path text unique, instrument text, preview text, author text, vendor text, description text,
            maker_tags text, maker_tags_raw text, guessed_tags text, inside text, inside_shared integer, key text, bpm integer, size integer, modified text);
        create table tags(sound_id integer, tag text, source text, primary key(sound_id, tag)) without rowid;
        create virtual table sounds_fts using fts5(name, folder, library, maker, guessed, library_guessed, people, inside, tokenize = 'unicode61');
        """;

    const string Indexes = """
        create index tags_tag on tags(tag);
        create index sounds_library on sounds(library_id);
        create index sounds_instrument on sounds(instrument);
        analyze;
        """;

    public static int Run(Options o)
    {
        var clock = Stopwatch.StartNew();
        var (oldRoots, oldLibraries, oldSounds) = ReadOld(o.DbPath);
        // Roots given now are added to the ones indexed before, so a plain 'index' refreshes everything.
        if (o.Removed.Except(oldRoots, Paths).FirstOrDefault() is { } unknown) throw new ArgumentException($"{unknown} is not in the index");
        var roots = oldRoots.Except(o.Removed, Paths).ToList();
        foreach (var root in o.Roots.Except(roots, Paths))
        {
            if (Overlap(root, roots) is { } other) throw new ArgumentException($"{root} overlaps with {other}, which is already in the index");
            roots.Add(root);
        }
        if (roots.Count == 0 && o.Removed.Count > 0)
        {
            File.Delete(o.DbPath);
            Console.WriteLine("The index is empty now");
            return 0;
        }
        if (roots.Count == 0) throw new ArgumentException("say where your libraries are: --root PATH");

        var libraries = new List<LibraryInfo>();
        var sounds = new List<SoundFile>();
        int read = 0, failed = 0, offline = 0;
        foreach (var root in roots)
        {
            var before = oldSounds.Values.Where(s => Paths.Equals(s.Root, root)).ToList();
            var (libs, files) = Directory.Exists(root) ? Scan(root) : ([], []);
            if (files.Count == 0)
            {
                // A drive that is offline, or an empty mount point: never throw away what was known.
                if (before.Count == 0) throw new DirectoryNotFoundException($"no Kontakt files in {root}");
                Console.WriteLine($"{root}: not available, keeping {before.Count} earlier entries");
                libraries.AddRange(oldLibraries.Where(l => Paths.Equals(l.Root, root)));
                sounds.AddRange(before);
                offline++;
                continue;
            }
            Console.WriteLine($"{root}: {files.Count} sounds in {libs.Count} libraries");
            var done = new SoundFile[files.Count];
            int n = 0;
            Parallel.For(0, files.Count, new ParallelOptions { MaxDegreeOfParallelism = 8 }, i =>
            {
                var f = files[i];
                if (!o.Full && oldSounds.TryGetValue(f.Path, out var old) && old.Size == f.Size && old.Modified == f.Modified)
                    done[i] = f with { Info = old.Info, Inside = old.Inside };
                else
                {
                    Interlocked.Increment(ref read);
                    try { done[i] = f with { Info = NiFile.Read(f.Path), Inside = f.Path.EndsWith(".nki", StringComparison.OrdinalIgnoreCase) ? Inside.Read(f.Path) : null }; }
                    catch (Exception e) when (e is IOException or UnauthorizedAccessException)
                    {
                        done[i] = f with { Size = -1 };  // so that the next run tries again
                        if (Interlocked.Increment(ref failed) <= 10) Console.WriteLine($"  can't read {f.Path}: {e.Message}");
                    }
                }
                if (Interlocked.Increment(ref n) % 10000 == 0) Console.WriteLine($"  {n} of {files.Count}");
            });
            libraries.AddRange(libs);
            sounds.AddRange(done);
        }

        Write(o.DbPath, roots, libraries, sounds);
        int gone = oldSounds.Keys.Except(sounds.Select(s => s.Path), Paths).Count();
        Console.WriteLine($"""
            {sounds.Count} sounds in {libraries.Count} libraries ({read} files read, {gone} removed since last time, {failed} could not be read)
            {sounds.Count(s => s.Info.Tags.Length > 0)} have tags from their maker, {sounds.Count(s => s.Inside is not null)} show what is inside, {sounds.Count(s => s.Preview is not null)} have a preview sound
            Index: {o.DbPath} ({clock.Elapsed.TotalSeconds:0} s)
            """);
        if (File.Exists(Listen.DbFor(o.DbPath)) && read > 0) Console.WriteLine("Run 'listen' too, for the previews of new sounds");
        return failed > 0 || offline > 0 ? 2 : 0;
    }

    /// <summary>The root that contains this one, or is in it.</summary>
    public static string? Overlap(string root, IEnumerable<string> roots)
    {
        static string Slash(string p) => Path.EndsInDirectorySeparator(p) ? p : p + Path.DirectorySeparatorChar;
        var how = OperatingSystem.IsLinux() ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
        return roots.FirstOrDefault(r => Slash(root).StartsWith(Slash(r), how) || Slash(r).StartsWith(Slash(root), how));
    }

    /// <summary>For the guided window; null without a usable index.</summary>
    public static (List<string> roots, long sounds, string built)? Summary(string path)
    {
        if (!File.Exists(path)) return null;
        try
        {
            using var db = Serve.Store.OpenFile(path);
            object? One(string sql) { using var c = Serve.Store.Command(db, sql, []); return c.ExecuteScalar(); }
            return (JsonSerializer.Deserialize<List<string>>((string)One("select value from info where key = 'roots'")!)!,
                (long)One("select count(*) from sounds")!, (string)One("select value from info where key = 'built'")!);
        }
        catch (SqliteException) { return null; }
    }

    static StringComparer Paths => OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;

    static (List<LibraryInfo>, List<SoundFile>) Scan(string root)
    {
        var libs = new List<LibraryInfo>();
        var sounds = new List<SoundFile>();
        // Files directly in the root belong to a library named after the root.
        foreach (var (dir, deep) in Directory.EnumerateDirectories(root, "*", All).Order(StringComparer.OrdinalIgnoreCase).Select(d => (d, true)).Prepend((root, false)))
        {
            var files = new List<FileInfo>();
            var previews = new HashSet<string>(Paths);
            string? nicnt = null;
            var todo = new Stack<string>([dir]);
            while (todo.TryPop(out var d))
            {
                bool isPreviews = Path.GetFileName(d).Equals(".previews", StringComparison.OrdinalIgnoreCase);
                foreach (var e in new DirectoryInfo(d).EnumerateFileSystemInfos("*", All))
                    if (e is DirectoryInfo) { if (deep) todo.Push(e.FullName); }
                    else if (isPreviews) previews.Add(e.FullName);
                    else if (Types.Contains(e.Extension, StringComparer.OrdinalIgnoreCase)) files.Add((FileInfo)e);
                    else if (e.Extension.Equals(".nicnt", StringComparison.OrdinalIgnoreCase) && (nicnt is null || e.FullName.Length < nicnt.Length)) nicnt = e.FullName;
            }
            if (files.Count == 0) continue;
            string? product = null, company = null;
            if (nicnt is not null)
                try { (product, company) = NiFile.Product(nicnt); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
            var lib = new LibraryInfo(dir, root, Path.GetFileName(dir), product, company);
            libs.Add(lib);
            foreach (var f in files.OrderBy(f => f.FullName, StringComparer.OrdinalIgnoreCase))
            {
                var preview = Path.Combine(f.DirectoryName!, ".previews", f.Name + ".ogg");
                sounds.Add(new SoundFile(f.FullName, root, dir, f.Length, f.LastWriteTimeUtc.ToString("yyyy-MM-dd HH:mm:ss"),
                    previews.TryGetValue(preview, out var p) ? p : null, SoundInfo.None));
            }
        }
        return (libs, sounds);
    }

    static (List<string>, List<LibraryInfo>, Dictionary<string, SoundFile>) ReadOld(string path)
    {
        var (roots, libs, sounds) = (new List<string>(), new List<LibraryInfo>(), new Dictionary<string, SoundFile>(Paths));
        if (!File.Exists(path)) return (roots, libs, sounds);
        using var db = Serve.Store.OpenFile(path);
        string? Info(string key) { using var c = Serve.Store.Command(db, "select value from info where key = $p0", [key]); return c.ExecuteScalar() as string; }
        try
        {
            if (Info("schema") != SchemaVersion.ToString()) return (JsonSerializer.Deserialize<List<string>>(Info("roots") ?? "[]")!, libs, sounds);
        }
        catch (SqliteException) { throw new InvalidDataException($"{path} is not an index made by this program, so it was left alone"); }
        roots = JsonSerializer.Deserialize<List<string>>(Info("roots")!)!;
        static string? Text(SqliteDataReader r, int i) => r.IsDBNull(i) ? null : r.GetString(i);
        using (var c = Serve.Store.Command(db, "select path, root, name, product, company from libraries", []))
        using (var r = c.ExecuteReader())
            while (r.Read()) libs.Add(new(r.GetString(0), r.GetString(1), r.GetString(2), Text(r, 3), Text(r, 4)));
        using (var c = Serve.Store.Command(db, "select s.path, l.root, l.path, s.size, s.modified, s.preview, s.author, s.vendor, s.description, s.maker_tags_raw, s.inside from sounds s join libraries l on l.id = s.library_id", []))
        using (var r = c.ExecuteReader())
            while (r.Read())
                sounds[r.GetString(0)] = new(r.GetString(0), r.GetString(1), r.GetString(2), r.GetInt64(3), r.GetString(4), Text(r, 5),
                    new(Text(r, 6) ?? "", Text(r, 7) ?? "", Text(r, 8) ?? "", JsonSerializer.Deserialize<string[]>(r.GetString(9))!), Text(r, 10));
        return (roots, libs, sounds);
    }

    /// <summary>Written under another name and then swapped in, so a running server never sees half an index.</summary>
    static void Write(string path, List<string> roots, List<LibraryInfo> libraries, List<SoundFile> sounds)
    {
        var temp = path + ".new";
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.Delete(temp);
        using (var db = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = temp, Pooling = false }.ToString()))
        {
            db.Open();
            void Execute(string sql, params object?[] args) { using var c = Serve.Store.Command(db, sql, args); c.ExecuteNonQuery(); }
            Execute("pragma journal_mode = off; pragma synchronous = off;");
            Execute("begin");
            Execute(Schema);
            foreach (var (key, value) in new[] { ("schema", SchemaVersion.ToString()), ("built", DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss")), ("roots", JsonSerializer.Serialize(roots)) })
                Execute("insert into info values($p0, $p1)", key, value);

            using var insertSound = Prepared(db, "sounds", 20);
            using var insertTag = Prepared(db, "tags", 3, "or ignore");
            using var insertFts = Prepared(db, "sounds_fts(rowid, name, folder, library, maker, guessed, library_guessed, people, inside)", 9);
            var byLibrary = sounds.ToLookup(s => s.Library, Paths);
            long id = 0, libraryId = 0;
            foreach (var lib in libraries)
            {
                Execute("insert into libraries values($p0, $p1, $p2, $p3, $p4, $p5)", ++libraryId, lib.Name, lib.Path, lib.Root, lib.Product, lib.Company);
                var instruments = byLibrary[lib.Path].Where(s => Type(s) == "nki").ToLookup(s => Words.Plain(Path.GetFileNameWithoutExtension(s.Path)));
                var libraryText = Words.Plain($"{lib.Name} {lib.Product}");
                var libraryTags = Words.Tags(libraryText).SelectMany(t => t).Distinct().ToList();
                // Some libraries list their whole pool of samples in every instrument: that says nothing about the single one.
                var pools = byLibrary[lib.Path].Where(s => s.Inside is not null).GroupBy(s => s.Inside!).Where(g => g.Count() >= 10).Select(g => g.Key).ToHashSet();
                foreach (var s in byLibrary[lib.Path])
                {
                    bool shared = s.Inside is not null && pools.Contains(s.Inside);
                    id++;
                    var name = Path.GetFileNameWithoutExtension(s.Path);
                    var folder = Path.GetRelativePath(lib.Path, Path.GetDirectoryName(s.Path)!);
                    if (folder == ".") folder = "";
                    var maker = s.Info.Tags.Select(NiFile.Readable).Distinct(StringComparer.OrdinalIgnoreCase).ToList();
                    var fromMaker = Words.Tags(Words.Plain(string.Join(" , ", maker))).SelectMany(t => t).Distinct().ToList();
                    var guessed = Words.Tags(Words.Plain(name + " " + folder)).SelectMany(t => t).Distinct().Except(fromMaker).ToList();
                    var fromLibrary = libraryTags.Except(fromMaker).Except(guessed).ToList();
                    Fill(insertSound, id, libraryId, name, Type(s), folder, s.Path, Type(s) == "nksn" ? Instrument(folder, instruments) : null, s.Preview,
                        None(s.Info.Author), None(s.Info.Vendor), None(s.Info.Description), None(string.Join(", ", maker)), JsonSerializer.Serialize(s.Info.Tags),
                        None(string.Join(", ", guessed)), s.Inside, shared ? 1 : 0, Words.KeyIn(name) ?? Words.KeyIn(folder), Words.BpmIn(name, true) ?? Words.BpmIn(folder, false), s.Size, s.Modified);
                    foreach (var t in maker) Fill(insertTag, id, t.ToLowerInvariant(), "maker");
                    foreach (var t in fromMaker) Fill(insertTag, id, t, "maker");
                    foreach (var t in guessed) Fill(insertTag, id, t, "guessed");
                    Fill(insertFts, id, Words.Plain(name), Words.Plain(folder), libraryText, Words.Plain(string.Join(" , ", maker.Concat(fromMaker))),
                        Words.Plain(string.Join(' ', guessed)), Words.Plain(string.Join(' ', fromLibrary)),
                        Words.Plain($"{s.Info.Author} {s.Info.Vendor} {lib.Company} {s.Info.Description}"), shared ? "" : string.Join(" , ", Inside.Phrases(s.Inside)));
                }
            }
            Execute(Indexes);
            Execute("commit");
        }
        for (int attempt = 1; ; attempt++)
            try { File.Move(temp, path, overwrite: true); break; }
            catch (Exception e) when (attempt < 20 && e is IOException or UnauthorizedAccessException && attempt < 20) { Thread.Sleep(250); }
    }

    static string Type(SoundFile s) => Path.GetExtension(s.Path)[1..].ToLowerInvariant();
    static string? None(string s) => s == "" ? null : s;

    /// <summary>The instrument a snapshot belongs to: Snapshots\NAME\... or "NAME Snapshots" goes with NAME.nki, when
    /// only one instrument has that name. Otherwise the library's only instrument, if it has just one.</summary>
    static string? Instrument(string folder, ILookup<string, SoundFile> instruments)
    {
        var parts = folder.Split(['\\', '/']);
        int from = Array.FindIndex(parts, p => p.Contains("snapshot", StringComparison.OrdinalIgnoreCase));
        if (from >= 0 && instruments[SnapshotWord().Replace(Words.Plain(parts[from]), " ").Trim()].ToList() is [var own]) return own.Path;
        for (int i = from + 1; from >= 0 && i < parts.Length; i++)
            if (instruments[Words.Plain(parts[i])].ToList() is [var only]) return only.Path;
        return instruments.SelectMany(i => i).Take(2).ToList() is [var single] ? single.Path : null;
    }

    [System.Text.RegularExpressions.GeneratedRegex(@"\s*\bsnapshots?\b\s*")] private static partial System.Text.RegularExpressions.Regex SnapshotWord();

    static SqliteCommand Prepared(SqliteConnection db, string target, int columns, string how = "")
    {
        var c = db.CreateCommand();
        c.CommandText = $"insert {how} into {target} values({string.Join(", ", Enumerable.Range(0, columns).Select(i => "$p" + i))})";
        for (int i = 0; i < columns; i++) c.Parameters.Add(new SqliteParameter { ParameterName = "$p" + i });
        return c;
    }

    static void Fill(SqliteCommand c, params object?[] values)
    {
        for (int i = 0; i < values.Length; i++) c.Parameters[i].Value = values[i] ?? DBNull.Value;
        c.ExecuteNonQuery();
    }
}
