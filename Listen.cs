using System.Diagnostics;
using Microsoft.Data.Sqlite;

namespace KontaktKompass;

/// <summary>The 'listen' command: runs listen/listen.py in SampleCompass's Python environment, which has the model that hears.</summary>
internal static class Listen
{
    /// <summary>The vectors are in a file of their own, so a new index doesn't lose them.</summary>
    public static string DbFor(string index) => Path.Combine(Path.GetDirectoryName(index)!, "kontakt-previews.db");

    public static int Run(Options o)
    {
        if (!File.Exists(o.DbPath)) throw new FileNotFoundException($"no index yet: {o.DbPath} (run 'index' first)");
        var file = DbFor(o.DbPath);
        var analyzer = o.Analyzer ?? Setting(file, "analyzer") ?? throw new ArgumentException("say where SampleCompass's analyzer is: --analyzer PATH");
        var texts = o.ClapModel ?? Setting(file, "clap_model");
        var python = o.Python ?? Setting(file, "python") ?? new[] { Path.Combine(analyzer, ".venv", "Scripts", "python.exe"), Path.Combine(analyzer, ".venv", "bin", "python") }.FirstOrDefault(File.Exists)
            ?? throw new FileNotFoundException($"no Python environment in {analyzer} (SampleCompass's scripts\\setup-windows.ps1 makes it)");
        if (texts is not null && !File.Exists(Path.Combine(texts, "clap_text.onnx"))) throw new FileNotFoundException($"no clap_text.onnx in {texts}");
        var p = new ProcessStartInfo(python) { UseShellExecute = false };
        foreach (var a in new[] { "-u", Path.Combine(AppContext.BaseDirectory, "listen", "listen.py"), "--index", o.DbPath, "--out", file, "--analyzer", analyzer }) p.ArgumentList.Add(a);
        if (o.LimitGiven) { p.ArgumentList.Add("--limit"); p.ArgumentList.Add(o.Limit.ToString()); }
        p.Environment["PYTHONUTF8"] = "1";
        p.Environment["PYTHONDONTWRITEBYTECODE"] = "1";
        // An installed SampleCompass keeps its models in its own folder; without this they would be downloaded once more.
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
        if (texts is null) Console.WriteLine("Searching by a description of the sound also needs SampleCompass's CLAP text model: --clap-model PATH");
        return 0;
    }

    static string? Setting(string file, string key)
    {
        if (!File.Exists(file)) return null;
        using var db = Serve.Store.OpenFile(file);
        try { using var c = Serve.Store.Command(db, "select value from info where key = $p0", [key]); return c.ExecuteScalar() as string; }
        catch (SqliteException) { return null; }
    }
}
