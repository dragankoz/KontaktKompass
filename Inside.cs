using System.Buffers.Binary;
using System.IO.Compression;
using System.Text;
using System.Text.RegularExpressions;

namespace KontaktKompass;

/// <summary>
/// Names of the groups and samples inside an instrument (.nki), for packs that say little in their file names. Works for
/// unprotected files; an encrypted one is recognized and left alone. Found by looking at real files, all little-endian:
/// <code>
/// Kontakt 5 and later: "DSIN" 73 00 00 00, then the next "DSIN" 01 00 00 00; 20 bytes after its start: u8 1 = compressed,
///   u32 unpacked size, u32 packed size, FastLZ data. Unpacked: "DSIN" 6D 00 00 00 01 00 00 00, then the next "DSIN" 01 00 00 00;
///   28 bytes after its start: u32 size of the chunks, which begin 8 bytes further on.
/// Older (12 90 A8 7F, u16 version at 8): 0x0110: FastLZ at 222, u32 packed size at 4, gives the chunks; 0x0100: zlib at 170, gives XML.
/// Chunk: u16 id, u32 length, data. Object: u8 1, u16 version, 3 x (u32 length, data): private, public, children.
///   0x28 program (children are chunks); in it 0x33: u32 count, group objects whose public data starts with the name.
///   0x4B files: u16 version; 2: list of special files, list of samples; 3: one list. 0x3D, older files: as version 2, without the u16.
///   File: (version 3: 8 bytes,) u32 count, parts (u8 type, and text for types 1 drive, 2 folder, 4 file, 8 container) (, version 3: 20 bytes).
/// </code>
/// </summary>
internal static partial class Inside
{
    const long LargestFile = 200 << 20;
    const int LargestUnpacked = 512 << 20, MostPhrases = 150, MostText = 4000;

    /// <summary>What is inside, briefly: "classic hit (52); sub drop (3)". Null if it can't be read or says nothing.</summary>
    public static string? Read(string path)
    {
        if (new FileInfo(path).Length is < 200 or > LargestFile) return null;
        var names = new List<string>();
        try { Names(File.ReadAllBytes(path), names); }
        catch (Exception e) when (e is InvalidDataException or ArgumentOutOfRangeException or IndexOutOfRangeException or OverflowException) { }  // keep what was found before
        return Summary(names);
    }

    static void Names(byte[] b, List<string> names)
    {
        if (b.AsSpan(12, 4).SequenceEqual("hsin"u8))
        {
            int at = Find(b, [.. "DSIN"u8, 0x73, 0, 0, 0], 0);
            int f = at < 0 ? -1 : Find(b, [.. "DSIN"u8, 1, 0, 0, 0], at + 8);
            if (f < 0) return;
            f += 20;
            int unpacked = Size(b, f + 1), packed = Size(b, f + 5);
            var data = b.AsSpan(f + 9, packed);
            if (b[f] == 1)
            {
                // An encrypted file has no valid start here.
                if (data[0] >= 0x40 || BinaryPrimitives.ReadUInt16LittleEndian(data[1..]) != (ushort)unpacked) return;
                data = FastLz(data, unpacked);
            }
            var inner = data.ToArray();
            at = Find(inner, [.. "DSIN"u8, 0x6D, 0, 0, 0, 1, 0, 0, 0], 0);
            int r = at < 0 ? -1 : Find(inner, [.. "DSIN"u8, 1, 0, 0, 0], at + 12);
            if (r >= 0) Chunks(inner.AsSpan(r + 36, Size(inner, r + 28)), names);
        }
        else if (b.AsSpan(0, 4).SequenceEqual((byte[])[0x12, 0x90, 0xA8, 0x7F]))
        {
            var version = BinaryPrimitives.ReadUInt16LittleEndian(b.AsSpan(8));
            if (version == 0x0110) Chunks(FastLz(b.AsSpan(222, Size(b, 4)), LargestUnpacked), names);
            if (version == 0x0100)
            {
                using var z = new ZLibStream(new MemoryStream(b, 170, b.Length - 170), CompressionMode.Decompress);
                using var text = new StreamReader(z, Encoding.Latin1);
                var buffer = new char[LargestUnpacked / 8];
                var xml = new string(buffer, 0, text.ReadBlock(buffer));
                foreach (Match m in XmlGroup().Matches(xml)) names.Add(System.Net.WebUtility.HtmlDecode(m.Groups[1].Value));
                foreach (Match m in XmlSample().Matches(xml)) names.Add(XmlFolders().Replace(System.Net.WebUtility.HtmlDecode(m.Groups[1].Value), ""));
            }
        }
    }

    static int Find(byte[] b, ReadOnlySpan<byte> what, int from)
    {
        int i = b.AsSpan(from).IndexOf(what);
        return i < 0 ? -1 : from + i;
    }

    static int Size(ReadOnlySpan<byte> b, int at) => checked((int)BinaryPrimitives.ReadUInt32LittleEndian(b[at..]));

    static byte[] FastLz(ReadOnlySpan<byte> s, int limit)
    {
        if (limit > LargestUnpacked) throw new InvalidDataException();
        var o = new List<byte>(Math.Min(limit, s.Length * 8));
        bool two = s[0] >> 5 == 1;
        int c = s[0] & 31, i = 1;
        while (true)
        {
            if (c < 32)
            {
                o.AddRange(s.Slice(i, c + 1));
                i += c + 1;
            }
            else
            {
                int n = (c >> 5) - 1, back = (c & 31) << 8, x;
                if (n == 6)
                    do { x = s[i++]; n += x; } while (two && x == 255);
                x = s[i++];
                back += x;
                if (two && x == 255 && (c & 31) == 31)
                {
                    back = 8191 + BinaryPrimitives.ReadUInt16BigEndian(s[i..]);
                    i += 2;
                }
                if (back >= o.Count) throw new InvalidDataException();
                for (n += 3; n > 0; n--) o.Add(o[o.Count - 1 - back]);
            }
            if (o.Count > limit) throw new InvalidDataException();
            if (i >= s.Length) return [.. o];
            c = s[i++];
        }
    }

    static void Chunks(ReadOnlySpan<byte> s, List<string> names)
    {
        while (s.Length >= 6)
        {
            int id = BinaryPrimitives.ReadUInt16LittleEndian(s), n = Size(s, 2);
            var data = s.Slice(6, n);
            if (id == 0x28) Chunks(Part(data, 2, out _), names);
            if (id == 0x33)
                for (int left = Size(data, 0), at = 4; left > 0; left--)
                {
                    var name = Part(data[at..], 1, out _);
                    names.Add(Text(name, 0, out _));
                    Part(data[at..], 2, out int end);
                    at += end;
                }
            if (id == 0x3D) Files(data, 2, names);
            if (id == 0x4B && BinaryPrimitives.ReadUInt16LittleEndian(data) is (2 or 3) and var version) Files(data[2..], version, names);
            s = s[(6 + n)..];
        }
    }

    /// <summary>Block 0 to 2 (private, public, children) of an object, and where that block ends.</summary>
    static ReadOnlySpan<byte> Part(ReadOnlySpan<byte> o, int which, out int end)
    {
        int at = 3;
        for (; which > 0; which--) at += 4 + Size(o, at);
        end = at + 4 + Size(o, at);
        return o[(at + 4)..end];
    }

    static string Text(ReadOnlySpan<byte> s, int at, out int end)
    {
        int n = Size(s, at);
        if (n > 5000) throw new InvalidDataException();
        end = at + 4 + 2 * n;
        return Encoding.Unicode.GetString(s[(at + 4)..end]);
    }

    static void Files(ReadOnlySpan<byte> s, int version, List<string> names)
    {
        int at = 0;
        for (int list = version == 2 ? 0 : 1; list < 2; list++)
        {
            int count = Size(s, at);
            at += 4;
            for (; count > 0; count--)
            {
                if (version == 3) at += 8;
                int parts = Size(s, at);
                at += 4;
                for (; parts > 0; parts--)
                {
                    int type = s[at++];
                    if (type is not (1 or 2 or 4 or 8)) continue;
                    var text = Text(s, at, out at);
                    if (type == 4 && SampleFile().IsMatch(text)) names.Add(text);
                }
                if (version == 3) at += 20;
            }
        }
    }

    /// <summary>Names that differ only in numbers, note names, velocities and the like are one phrase, with how many there are.</summary>
    static string? Summary(List<string> names)
    {
        var count = new Dictionary<string, HashSet<string>>();
        foreach (var name in names)
        {
            var plain = Words.Plain(SampleFile().Replace(name, ""));
            var words = plain.Split(' ');
            // A tempo is worth keeping: "big hits 100 bpm".
            var phrase = string.Join(' ', words.Select((w, i) => i + 1 < words.Length && words[i + 1] == "bpm" ? w + " bpm" : w == "bpm" && i > 0 ? "" : Counting().Replace(w, ""))
                .Where(w => w.Length > 1 && !Filler().IsMatch(w)));
            if (phrase == "" || phrase.Contains("click to scan")) continue;
            if (!count.TryGetValue(phrase, out var l)) count[phrase] = l = [];
            l.Add(plain);
        }
        // "kfdt classic hit" says no more than "classic hit": a maker's mark in front has no vowels.
        foreach (var phrase in count.Keys.ToList())
        {
            var rest = MakersMark().Replace(phrase, "");
            if (rest == phrase || !count.TryGetValue(rest, out var l)) continue;
            if (count[phrase].Count > l.Count) count[rest] = count[phrase];
            count.Remove(phrase);
        }
        var text = new StringBuilder();
        foreach (var (phrase, l) in count.Take(MostPhrases))
        {
            if (text.Length + phrase.Length > MostText) break;
            if (text.Length > 0) text.Append("; ");
            text.Append(phrase);
            if (l.Count > 1) text.Append($" ({l.Count})");
        }
        return text.Length == 0 ? null : text.ToString();
    }

    /// <summary>The phrases of a summary, without the numbers.</summary>
    public static IEnumerable<string> Phrases(string? summary) =>
        summary is null ? [] : summary.Split("; ").Select(p => p.EndsWith(')') ? p[..p.LastIndexOf(" (", StringComparison.Ordinal)] : p);

    [GeneratedRegex(@"\.(wav|ncw|aiff?)$", RegexOptions.IgnoreCase)] private static partial Regex SampleFile();
    [GeneratedRegex(@"^([a-g]#?-?\d+|\d+([a-z]{0,2}|sec|bars?)|(v|rr|ms|vel|mic|st|ch|c|k|n|r|l)\d+)$|\d+$")] private static partial Regex Counting();
    [GeneratedRegex(@"^([b-df-hj-np-tv-xz]{2,6} )+(?=\w+ )")] private static partial Regex MakersMark();
    [GeneratedRegex(@"^(off|layer|synced|dbl|group|groups|grp|new|default|copy|vel|velocity|rr|mic|ms|bpm|wav|untitled|zone|sample|samples|[a-g]#)$")] private static partial Regex Filler();
    [GeneratedRegex(@"<K2_Group\b[^>]*?\bname=""([^""]{1,200})""")] private static partial Regex XmlGroup();
    [GeneratedRegex(@"""([^""<>]{1,1000}\.(?:wav|ncw|aiff?))""", RegexOptions.IgnoreCase)] private static partial Regex XmlSample();
    // "@d007SamplesF-0123456789Name.wav": folders, then F and 11 characters, then the name.
    [GeneratedRegex(@"^@.*?F[-\d]\d{10}|^.*[\\/]", RegexOptions.Singleline)] private static partial Regex XmlFolders();
}
