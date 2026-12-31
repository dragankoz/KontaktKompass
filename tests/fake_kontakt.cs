// Stand-in for the standalone Kontakt 8 in tests/installed_test.py: does what the loader's Lua script asks for, without any sound.
using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

static class FakeKontakt
{
    static string Argument(string script, string call)
    {
        return Regex.Match(script, Regex.Escape(call) + @"\(\[====\[(.*?)\]====\]").Groups[1].Value;
    }

    static int Main(string[] args)
    {
        string script = File.ReadAllText(args[0], Encoding.UTF8);
        File.WriteAllText(Argument(script, "Kontakt.save_multi"), "multi of " + Argument(script, "Kontakt.load_instrument"), new UTF8Encoding(false));
        File.WriteAllText(Argument(script, "io.open"), "instrument 0 test\nfinished true nil\n", new UTF8Encoding(false));
        System.Threading.Thread.Sleep(1000);
        return 0;
    }
}
