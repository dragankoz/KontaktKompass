using System.Diagnostics;
using Microsoft.Data.Sqlite;

namespace KontaktKompass;

/// <summary>The 'listen' command: runs listen/listen.py in SampleKompass's Python environment, which has the model that hears.</summary>
internal static class Listen
{
    /// <summary>The vectors are in a file of their own, so a new index doesn't lose them.</summary>
    public static string DbFor(string index) => Path.Combine(Path.GetDirectoryName(index)!, "kontakt-previews.db");

    public static int Run(Options o)
    {
        if (!File.Exists(o.DbPath)) throw new FileNotFoundException($"no index yet: {o.DbPath} (run 'index' first)");
        var file = DbFor(o.DbPath);
        var analyzer = o.Analyzer ?? Setting(file, "analyzer");
        var texts = o.ClapModel ?? Setting(file, "clap_model");
        if (o.Analyzer is null && !Directory.Exists(analyzer) && FindSampleKompass() is { } found)
        {
            o.Analyzer = analyzer = Path.Combine(found, "analyzer");
            o.ClapModel = texts = o.ClapModel ?? Path.Combine(found, "models", "clap-text");
        }
        if (analyzer is null) throw new ArgumentException("SampleKompass was not found; say where its analyzer is: --analyzer PATH");
        var python = o.Python ?? Setting(file, "python") ?? new[] { Path.Combine(analyzer, ".venv", "Scripts", "python.exe"), Path.Combine(analyzer, ".venv", "bin", "python") }.FirstOrDefault(File.Exists)
            ?? throw new FileNotFoundException($"no Python environment in {analyzer} (SampleKompass's setup makes it)");
        if (texts is not null && !File.Exists(Path.Combine(texts, "clap_text.onnx"))) throw new FileNotFoundException($"no clap_text.onnx in {texts}");
        var p = new ProcessStartInfo(python) { UseShellExecute = false };
        foreach (var a in new[] { "-u", Path.Combine(AppContext.BaseDirectory, "listen", "listen.py"), "--index", o.DbPath, "--out", file, "--analyzer", analyzer }) p.ArgumentList.Add(a);
        if (o.LimitGiven) { p.ArgumentList.Add("--limit"); p.ArgumentList.Add(o.Limit.ToString()); }
        p.Environment["PYTHONUTF8"] = "1";
        p.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
        // An installed SampleKompass keeps its models in its own folder; without this they would be downloaded once more.
        var models = Path.Combine(Path.GetFullPath(analyzer), "..", "downloads", "huggingface");
        if (Environment.GetEnvironmentVariable("HF_HOME") is null && Directory.Exists(Path.Combine(models, "hub", "models--laion--larger_clap_music_and_speech")))
            (p.Environment["HF_HOME"], p.Environment["HF_HUB_OFFLINE"]) = (Path.GetFullPath(models), "1");
        using var process = Process.Start(p)!;
        process.WaitForExit();
        if (process.ExitCode != 0) return process.ExitCode;

        using var db = new SqliteConnection(new SqliteConnectionStringBuilder { DataSource = file, Pooling = false }.ToString());
        db.Open();
        foreach (var (key, value) in new[] { ("analyzer", o.Analyzer), ("clap_model", o.ClapModel), ("python", o.Python) })
            if (value is not null) { using var c = Serve.Store.Command(db, "insert or replace into info values($p0, $p1)", [key, value]); c.ExecuteNonQuery(); }
        if (texts is null) Console.WriteLine("Searching by a description of the sound also needs SampleKompass's CLAP text model: --clap-model PATH");
        return 0;
    }

    /// <summary>The folder of an installed SampleKompass whose setup is finished, or null. Up to version 0.1.6 it was SampleCompass.</summary>
    public static string? FindSampleKompass()
    {
        var folders = new List<string?>();
        if (OperatingSystem.IsWindows())
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0D7B52-6C0B-4B7C-9B1B-5C1F7C0E7A11}_is1");
            folders.Add(key?.GetValue("InstallLocation") as string);
        }
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        folders.AddRange([Path.Combine(local, "Programs", "SampleKompass"), Path.Combine(local, "Programs", "SampleCompass"), Path.Combine(local, "SampleKompass")]);
        return folders.FirstOrDefault(f => !string.IsNullOrEmpty(f) && Directory.Exists(Path.Combine(f, "analyzer", ".venv")) && File.Exists(Path.Combine(f, "models", "clap-text", "clap_text.onnx")));
    }

    static string? Setting(string file, string key)
    {
        if (!File.Exists(file)) return null;
        using var db = Serve.Store.OpenFile(file);
        try { using var c = Serve.Store.Command(db, "select value from info where key = $p0", [key]); return c.ExecuteScalar() as string; }
        catch (SqliteException) { return null; }
    }
}
