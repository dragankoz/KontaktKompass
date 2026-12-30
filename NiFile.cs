using System.Buffers.Binary;
using System.Text;
using System.Text.RegularExpressions;

namespace KontaktKompass;

/// <summary>What the maker of a sound stored in the file. Tags are as written there, such as "Synth Pad", "\:Bass\:Synth" or "\.Dark".</summary>
internal sealed record SoundInfo(string Author, string Vendor, string Description, string[] Tags)
{
    public static readonly SoundInfo None = new("", "", "", []);
}

/// <summary>
/// Reads the sound info block of .nki, .nksn and .nkm files (Kontakt 5 and later). Found by looking at real files, all
/// little-endian; a string is a u32 character count and UTF-16LE text:
///   "DSIN", u32 0x6C, u64 size, u32 1, "hsin", ...    the block
///   "DSIN", 7 x u32 (the first is 1), name, author, vendor, description,
///   u32, u64, 4 x u32, 2 x u32, bank path (u32 count + strings), tags (u32 count + strings), ...
/// Files of older versions have no such block.
/// </summary>
internal static partial class NiFile
{
    const int FirstRead = 4096, LargeRead = 256 * 1024;

    static readonly byte[] Block = [.. "DSIN"u8, 0x6C, 0, 0, 0];
    static readonly byte[] Item = [.. "DSIN"u8, 1, 0, 0, 0];

    // Written by Kontakt itself when the maker chose nothing.
    static readonly string[] Placeholders = ["Kontakt", "KontaktInstrument"];

    public static SoundInfo Read(string path)
    {
        using var f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete, 1);
        var head = ReadUpTo(f, FirstRead);
        if (head.Length < 16 || !head.AsSpan(12, 4).SequenceEqual("hsin"u8)) return SoundInfo.None;
        if (Parse(head) is { } info) return info;
        f.Position = 0;
        return Parse(ReadUpTo(f, LargeRead)) ?? SoundInfo.None;
    }

    static byte[] ReadUpTo(FileStream f, int n)
    {
        var b = new byte[(int)Math.Min(n, f.Length)];
        return b[..f.ReadAtLeast(b, b.Length, throwOnEndOfStream: false)];
    }

    /// <summary>Null when there is no complete sound info in these bytes.</summary>
    internal static SoundInfo? Parse(byte[] b)
    {
        int block = b.AsSpan().IndexOf(Block);
        if (block < 0) return null;
        int item = b.AsSpan(block + Block.Length).IndexOf(Item);
        if (item is < 0 or > 200) return null;
        var r = new Reader(b, block + Block.Length + item + 4 + 7 * 4);
        try
        {
            r.Text();  // the name; the file name is what Kontakt shows
            var (author, vendor, description) = (r.Text(), r.Text(), r.Text());
            r.Skip(4 + 8 + 4 * 4 + 2 * 4);
            r.Texts();  // bank path
            var tags = r.Texts().Where(t => t != "" && !Placeholders.Contains(t)).ToArray();
            return new SoundInfo(Tidy(author), Tidy(vendor), description.Trim(), tags);
        }
        catch (InvalidDataException) { return null; }
    }

    static string Tidy(string s) => s.Trim().Replace("Naitve Instruments", "Native Instruments");

    ref struct Reader(ReadOnlySpan<byte> data, int at)
    {
        readonly ReadOnlySpan<byte> _data = data;
        int _at = at;

        public void Skip(int n) => _at = n <= _data.Length - _at ? _at + n : throw new InvalidDataException();

        uint Number()
        {
            int p = _at;
            Skip(4);
            return BinaryPrimitives.ReadUInt32LittleEndian(_data[p..]);
        }

        public string Text()
        {
            var n = Number();
            if (n > 100_000) throw new InvalidDataException();
            int p = _at;
            Skip((int)n * 2);
            return Encoding.Unicode.GetString(_data.Slice(p, (int)n * 2)).TrimEnd('\0');
        }

        public List<string> Texts()
        {
            var n = Number();
            if (n > 1000) throw new InvalidDataException();
            var l = new List<string>();
            for (int i = 0; i < n; i++) l.Add(Text());
            return l;
        }
    }

    /// <summary>"\:Bass\:Synth" -> "Bass: Synth", "\.Dark" -> "Dark"; other tags stay as they are.</summary>
    public static string Readable(string tag) => tag.StartsWith(@"\:") ? string.Join(": ", tag.Split(@"\:", StringSplitOptions.RemoveEmptyEntries))
        : tag.StartsWith(@"\.") ? tag[2..] : tag;

    /// <summary>Name and company of a library from its .nicnt file. The file also has registration codes; those are never read out.</summary>
    public static (string? name, string? company) Product(string nicnt)
    {
        using var f = new FileStream(nicnt, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        var text = Encoding.UTF8.GetString(ReadUpTo(f, LargeRead));
        string? Get(Regex r) => r.Match(text) is { Success: true } m ? System.Net.WebUtility.HtmlDecode(m.Groups[1].Value).Trim() : null;
        return (Get(NameTag()), Get(CompanyTag()));
    }

    [GeneratedRegex(@"<Name>([^<]{1,200})</Name>")] private static partial Regex NameTag();
    [GeneratedRegex(@"<Company>([^<]{1,200})</Company>")] private static partial Regex CompanyTag();
}
