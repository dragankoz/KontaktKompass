using System.Text;
using System.Text.RegularExpressions;

namespace KontaktKompass;

/// <summary>
/// What names say about a sound: normalised words, tags by whole-word match against synonym lists, key and tempo.
/// Left out on purpose, because in real libraries they mostly mean something else: processed, long, short, low, classic, sd, b3, world,
/// rise, strike, man, hat, black, leg, palm, fm, glide, motion.
/// The same lists widen a search ("evil" also finds sounds tagged dark). All of it is a guess from names.
/// </summary>
internal static partial class Words
{
    public static readonly string[] Groups = ["family", "sound", "mood", "articulation"];

    // tag: other words that mean it. A tag always matches itself, and plurals match too.
    static readonly string[][] Lists =
    [
        [   // family
            "drums: drum drumkit kit kick snare hihat hats tom toms breakbeat beat beats",
            "percussion: perc percussive conga bongo djembe taiko tabla tambourine shaker clap clave cajon timpani frame dhol darbuka udu",
            "cymbal: crash ride splash china gong tamtam",
            "bass: sub subbass 808 contrabass doublebass",
            "piano: grand upright pianoforte klavier", "keys: rhodes wurlitzer wurli epiano clavinet clav harpsichord celesta keyboard",
            "organ: hammond harmonium accordion", "synth: synthesizer analogue moog juno prophet modular wavetable supersaw",
            "guitar: gtr strat telecaster ukulele banjo mandolin bouzouki",
            "plucked: harp zither koto dulcimer kalimba lute kora", "strings: string violin viola cello celli violins",
            "brass: trumpet trombone horn horns tuba flugelhorn", "woodwind: woodwinds flute clarinet oboe bassoon sax saxophone piccolo recorder",
            "vocal: vocals vox voice voices singer sung vocalise acapella", "choir: chorus choral boychoir",
            "mallet: marimba vibraphone vibes xylophone glockenspiel", "bell: bells chime chimes tubular carillon musicbox",
            "ethnic: duduk erhu sitar oud ney shakuhachi bansuri didgeridoo bagpipe tribal",
            "orchestra: orchestral symphonic philharmonic tutti",
        ],
        [   // sound
            "pad: pads", "lead: leads", "pluck: plucks", "arp: arpeggio arpeggiator arpeggiated arps", "sequence: sequencer seq sequenced",
            "pulse: pulsing pulses ostinato throb", "drone: drones", "texture: textures textural granular grain", "ambience: ambient atmosphere atmo atmos soundscape",
            "riser: risers uplifter buildup", "downer: downlifter downer fall", "hit: hits impact impacts slam boom stab stabs",
            "braam: braams bram", "whoosh: whooshes swoosh", "sweep: sweeps", "swell: swells", "transition: transitions", "reverse: reversed reverses backwards",
            "loop: loops groove grooves", "phrase: phrases lick licks riff riffs", "chord: chords", "sting: stings stinger stingers",
            "fx: sfx effect effects foley", "noise: noises static", "glitch: glitches glitchy stutter",
        ],
        [   // mood and character
            "dark: evil sinister doom shadow ominous gloomy", "bright: shiny glossy brilliant sparkling", "warm: warmth cozy",
            "cold: icy frozen ice", "soft: gentle tender delicate mellow quiet", "aggressive: angry brutal hard rage violent savage",
            "tense: tension suspense nervous uneasy anxious", "scary: horror creepy haunted fear nightmare terror", "sad: melancholy melancholic sorrow lonely tears",
            "happy: joyful cheerful playful uplifting", "ethereal: dreamy heavenly angelic celestial airy dream",
            "cinematic: epic trailer film score movie", "big: huge massive giant colossal", "deep: ",
            "metallic: metal steel iron", "distorted: distortion dirty overdrive overdriven crushed gritty grit fuzz saturated",
            "clean: pure pristine", "lofi: dusty vinyl tape cassette lo-fi worn", "vintage: retro antique", "analog: analogue",
            "hybrid: ", "organic: natural", "felt: ", "wide: stereo", "evolving: morph morphs morphing",
            "solo: soloist", "female: woman girl soprano alto", "male: baritone tenor",
        ],
        [   // articulation
            "sustain: sustains sustained sus", "legato: legatos", "staccato: stacc stac", "spiccato: spicc spic", "pizzicato: pizz pizzicati",
            "tremolo: trem tremolos", "trill: trills", "marcato: marc", "muted: mute sordino", "harmonics: harmonic flageolet",
            "glissando: gliss", "roll: rolls", "one-shot: oneshot oneshots", "bowed: bow arco", "vibrato: vib",
        ],
    ];

    /// <summary>word -> (group index, tag). A word can mean more than one tag.</summary>
    static readonly Dictionary<string, List<(int group, string tag)>> Meaning = Load();
    static readonly HashSet<string> Stop = ["a", "an", "the", "with", "and", "for", "in", "of", "or", "some", "me", "sound", "sounds", "kontakt", "find", "to", "bpm"];

    static Dictionary<string, List<(int, string)>> Load()
    {
        var d = new Dictionary<string, List<(int, string)>>();
        for (int g = 0; g < Lists.Length; g++)
            foreach (var line in Lists[g])
            {
                var (tag, others) = (line[..line.IndexOf(':')], line[(line.IndexOf(':') + 1)..]);
                foreach (var w in others.Split(' ', StringSplitOptions.RemoveEmptyEntries).Append(tag).Distinct())
                {
                    if (!d.TryGetValue(w, out var l)) d[w] = l = [];
                    if (!l.Contains((g, tag))) l.Add((g, tag));
                }
            }
        return d;
    }

    /// <summary>"FeltPiano_01 (Soft)" -> "felt piano 01 soft": lower-case words separated by one space.</summary>
    public static string Plain(string s)
    {
        s = Tempo().Replace(Camel().Replace(s, " "), " bpm");
        var b = new StringBuilder(s.Length);
        foreach (var c in s) b.Append(char.IsLetterOrDigit(c) || c == '#' ? char.ToLowerInvariant(c) : c == '\'' ? '\0' : ' ');
        return Spaces().Replace(b.ToString().Replace("\0", ""), " ").Trim();
    }

    /// <summary>Whether a word names a kind of sound (piano, pad) and not its character (dark, legato).</summary>
    public static bool IsKind(string word) => Lookup(word).Any(t => t.group <= 1);

    /// <summary>How much a word of a request matters: a word that is in no list ("nylon") is the most specific, then the kind of sound.</summary>
    public static double Importance(string word) => !Lookup(word).Any() ? 1.75 : IsKind(word) ? 1.5 : 1;

    /// <summary>Whether already normalised text names an instrument family.</summary>
    public static bool NamesFamily(string plain) => plain.Split(' ').Any(w => Lookup(w).Any(t => t.group == 0));

    /// <summary>The words of a request, without filler such as "a" and "with". Joined pairs that are one term stay together.</summary>
    public static List<string> Query(string text)
    {
        var words = Join(Plain(text).Replace("bowed string", "string").Split(' ', StringSplitOptions.RemoveEmptyEntries));
        var kept = words.Where(w => !Stop.Contains(w)).Distinct().ToList();
        return kept.Count > 0 ? kept : words.Distinct().ToList();
    }

    static List<string> Join(string[] w)
    {
        var l = new List<string>();
        for (int i = 0; i < w.Length; i++)
        {
            var two = i + 1 < w.Length ? w[i] + " " + w[i + 1] : "";
            var one = two switch { "one shot" or "one shots" => "one-shot", "lo fi" => "lofi", "hi hat" or "hi hats" => "hihat", "low fi" => "lofi", "music box" => "musicbox", "e piano" => "epiano",
                "construction kit" or "construction kits" => "construction-kit", _ => null };
            if (one is null) { l.Add(w[i]); continue; }
            l.Add(one);
            i++;
        }
        return l;
    }

    static IEnumerable<(int group, string tag)> Lookup(string w)
    {
        if (Meaning.TryGetValue(w, out var m)) return m;
        if (w.Length > 3 && w[^1] == 's' && Meaning.TryGetValue(w[..^1], out m)) return m;
        return [];
    }

    /// <summary>The tags a word stands for: "evil" -> dark.</summary>
    public static List<string> TagsOf(string word) => Lookup(word).Select(t => t.tag).Distinct().ToList();

    /// <summary>Tags that probably fit a request for this word, although they do not mean the same.</summary>
    public static List<string> LooseTagsOf(string word) => word == "one-shot" ? ["hit"] : [];

    /// <summary>Tags by group (see Groups) found in already normalised text.</summary>
    public static List<string>[] Tags(string plain)
    {
        var found = Lists.Select(_ => new List<string>()).ToArray();
        foreach (var w in Join(plain.Split(' ', StringSplitOptions.RemoveEmptyEntries)))
            foreach (var (g, tag) in Lookup(w))
                if (!found[g].Contains(tag)) found[g].Add(tag);
        return found;
    }

    /// <summary>An explicit key such as "A minor", "F#m" or "Cmaj". Single letters are too often something else.</summary>
    public static string? KeyIn(string s)
    {
        var m = KeyPattern.Match(s);
        if (!m.Success) return null;
        return Keys.Name(Keys.Pitch(m.Groups[1].Value + m.Groups[2].Value.Replace('♯', '#').Replace('♭', 'b')), m.Groups[3].Value is "m" || m.Groups[3].Value.StartsWith("min", StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>"85 bpm" in a name; bracketed: also "[100]".</summary>
    public static int? BpmIn(string s, bool bracketed)
    {
        var m = BpmPattern().Match(s);
        if (m.Success && int.Parse(m.Groups[1].Value) is >= 40 and <= 240 and var v) return v;
        m = bracketed ? BracketPattern().Match(s) : Match.Empty;
        return m.Success && int.Parse(m.Groups[1].Value) is >= 60 and <= 200 and var b ? b : null;
    }

    [GeneratedRegex(@"(?<=\p{Ll})(?=\p{Lu})|(?<=\p{Lu})(?=\p{Lu}\p{Ll}{2})")] private static partial Regex Camel();
    [GeneratedRegex(@"(?<=\d)bpm(?!\p{L})", RegexOptions.IgnoreCase)] private static partial Regex Tempo();
    [GeneratedRegex(@"\s+")] private static partial Regex Spaces();
    [GeneratedRegex(@"(?<!\d)(\d{2,3})[ _-]?bpm", RegexOptions.IgnoreCase)] private static partial Regex BpmPattern();
    [GeneratedRegex(@"[\[(](\d{2,3})[\])]")] private static partial Regex BracketPattern();
    static readonly Regex KeyPattern = new(@"(?<![\p{L}#]|\bI )([A-G])([#b♯♭]?)(?:[ _-]?(?=[Mm]a|[Mm]i|MA|MI))?([Mm]ajor|[Mm]aj|[Mm]inor|[Mm]in|MAJOR|MINOR|MAJ|MIN|m)(?![\p{L}])", RegexOptions.Compiled);
}

/// <summary>Keys written one way ("F# minor"), and which ones mix well.</summary>
internal static class Keys
{
    static readonly string[] Notes = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

    public static int Pitch(string note)
    {
        int p = "C D EF G A B".IndexOf(char.ToUpperInvariant(note[0]));
        return ((note.Length > 1 ? note[1] == '#' ? p + 1 : p - 1 : p) + 12) % 12;
    }

    public static string Name(int pitch, bool minor) => $"{Notes[pitch]} {(minor ? "minor" : "major")}";

    /// <summary>"Am", "Bb major", "f# min" or Camelot "8A" -> pitch and mode; null if it is no key.</summary>
    public static (int pitch, bool minor)? Parse(string s)
    {
        s = s.Trim();
        var c = Regex.Match(s, @"^(1[0-2]|[1-9])([ABab])$");
        if (c.Success)
        {
            bool minor = c.Groups[2].Value is "A" or "a";
            return ((int.Parse(c.Groups[1].Value) * 7 + (minor ? 1 : 4)) % 12, minor);
        }
        var m = Regex.Match(s, @"^([A-Ga-g])([#b]?)\s*(m|min|minor|maj|major|)$", RegexOptions.IgnoreCase);
        if (!m.Success) return null;
        var mode = m.Groups[3].Value;
        return (Pitch(m.Groups[1].Value + m.Groups[2].Value.ToLowerInvariant()), mode == "m" || mode.StartsWith("min", StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>The key itself, or with its relative key and both neighbours on the circle of fifths.</summary>
    public static List<string> Accepted((int pitch, bool minor) k, bool compatible)
    {
        var l = new List<string> { Name(k.pitch, k.minor) };
        if (compatible) l.AddRange([Name((k.pitch + 7) % 12, k.minor), Name((k.pitch + 5) % 12, k.minor), Name((k.pitch + (k.minor ? 3 : 9)) % 12, !k.minor)]);
        return l;
    }
}
