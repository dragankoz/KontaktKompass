<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/logo-dark.svg">
    <img alt="KontaktKompass" src="docs/logo/logo-light.svg" width="480">
  </picture>
</h1>

Finds sounds in your Kontakt libraries from Claude. It is the Kontakt sibling of
[SampleKompass](https://github.com/dragankoz/SampleKompass): one program builds an index, and an MCP server lets Claude
search it in plain words.

Things you can ask:

- "Find a dark felt piano in my Kontakt libraries."
- "Show me evolving metallic pads that have a preview."
- "Find something that sounds like a breathy flute over a dark drone." ¹
- "Which snapshots are similar to this one, but from other libraries?"
- "What do I have from Heavyocity?"
- "Which libraries have the most choir sounds?"

¹ Needs [listening](#listening-to-the-previews).

It covers instruments (`.nki`), snapshots (`.nksn`) and multis (`.nkm`). Your Kontakt files are only read, never changed.

## What it knows about a sound

| What | Where it comes from |
|---|---|
| Name, folder, library | the files and folders |
| `maker_tags`, maker | stored in the file by the people who made the sound, such as "Synth Pad", "Dark" or "Bowed Strings"; not every file has them |
| `guessed_tags`, `key`, `bpm` | guessed from names, so they can be wrong |
| `inside` | names of the samples and groups in an instrument, such as "classic hit (52)"; helps with packs that Kontakt's own library list doesn't show and that say little in their file names. Not readable in protected instruments |
| `instrument` | the instrument a snapshot belongs to |
| `preview` | the short `.ogg` recording that many libraries bring for each sound |

The app only finds sounds. How Claude can also load them into Ableton Live is described under
[Loading a sound into Live](#loading-a-sound-into-live-experimental).

## Install

Download the installer for Windows (10 or later, 64-bit) or Mac (macOS 14 or later, Apple Silicon or Intel) from the
[releases](https://github.com/dragankoz/KontaktKompass/releases). They are test versions so far. The installer needs no administrator
rights and nothing else installed. Then open **KontaktKompass** from the Start menu, or on a Mac from the Applications folder in
your home folder. It asks which folders hold your Kontakt libraries, builds the index and connects the Claude app. Open it again to
refresh the index, add or remove folders, or, on Windows, switch on [loading into Live](#loading-a-sound-into-live-experimental).

The installers are not signed yet, so the first start gets a warning. Windows: *More info*, then *Run anyway*. Mac: try to open the
package once, then allow it in *System Settings > Privacy & Security > Open Anyway*.

To remove it: in Windows' settings under *Apps*, or on a Mac with *Uninstall* in its menu. That also removes the index, the settings and
the connection to the Claude app, never your libraries. An update keeps the index.

To build the installers yourself: `installer/build.ps1` on Windows, `installer/build-mac.sh` on a Mac.

## From source (Windows)

Needs the [.NET 11 SDK](https://dotnet.microsoft.com/download/dotnet/11.0). Each library must be a folder directly inside
the folder given as `--root`. In PowerShell:

```powershell
git clone https://github.com/dragankoz/KontaktKompass
cd KontaktKompass
dotnet publish -c Release -o bin\publish
bin\publish\KontaktKompass.exe index --root D:\Kontakt --root E:\Kontakt
claude mcp add --scope user kontakt-library -- "$PWD\bin\publish\KontaktKompass.exe" serve
```

For the Claude desktop app, add this to `%APPDATA%\Claude\claude_desktop_config.json`, then restart it:

```json
{ "mcpServers": { "kontakt-library": {
    "command": "C:\\path\\to\\KontaktKompass\\bin\\publish\\KontaktKompass.exe", "args": ["serve"] } } }
```

**New, changed or removed libraries:** run `KontaktKompass.exe index` again, without anything else. It remembers the folders
and reads only what changed. Libraries on a drive that is offline keep their entries.

## Listening to the previews

Many libraries bring a short recording of each sound. SampleKompass's CLAP model can listen to them, so that Claude finds sounds
by how they sound and not only by their names. It needs a SampleKompass that is set up on the same
computer, with its CLAP text model. The installed program finds it by itself: choose *Search by sound* in its menu. From source:

```powershell
bin\publish\KontaktKompass.exe listen --analyzer C:\path\to\SampleKompass\analyzer --clap-model C:\path\to\SampleKompass\app\models\clap-text
```

It can be stopped and continued. For new libraries, run `index` and then `listen`, without the paths. Sounds without a preview are
still found by name and tags.

## Loading a sound into Live (experimental)

The Python scripts in [`loader/`](loader) do this. They have been used on one PC only, so expect to have to adjust something.

The Windows installer brings them with a Python of its own. Switch them on in the program's menu; then Claude has a tool `load_sound`.
Their settings are in `%LOCALAPPDATA%\KontaktKompass\loader\settings.json`. From source:

```
python loader\load_sound.py "<full path of an .nki or .nksn, as KontaktKompass shows it>"
```

The problem: Claude controls Ableton Live through [LiveBridge](https://github.com/valentijnh/livebridge-ableton-mcp), which can put
Kontakt 8 on a track, but can't tell it to open a certain instrument (`.nki`) or snapshot (`.nksn`). There are two ways around that.
Both start with the path that KontaktKompass found, need no clicks, and end with the sound in a new Kontakt on a new MIDI track.

### Way 1: make a preset

For instruments that are not protected. A script puts the instrument's settings and its list of samples, with full paths, into a
copy of a Kontakt 8 preset (`.vstpreset`) that was saved once by hand. For a snapshot, it first merges in the snapshot's settings.
The preset goes to Live's User Library, where LiveBridge finds and loads it by name.

### Way 2: let Kontakt open the sound itself

For everything that way 1 can't read, such as protected instruments. Kontakt 8 can run Lua scripts, with an
[official API](https://native-instruments.com/ni-tech-manuals/kontakt-api-reference-manual/en/introduction-and-setup), and a new
Kontakt opens with its *default multi*. Together, that is enough:

1. The standalone Kontakt 8 is started with a small Lua script, which opens the sound and saves it as a multi:

   ```lua
   local i = Kontakt.load_instrument("<path>.nki")
   Kontakt.load_snapshot(i, "<path>.nksn")        -- only for a snapshot
   Kontakt.save_multi("<path>.nkm", { mode = "patch", absolute_paths = true })
   ```

   "Patch" means settings only, without the samples. Then the standalone Kontakt is closed.
2. A MIDI track is added in Live. Kontakt's own default multi is backed up, and the saved multi takes its place.
3. Live creates a new Kontakt 8 on that track. It opens with the default multi, which is now the sound.
4. The original default multi is put back, and its checksum is compared. The temporary multi is deleted.

**Protection stays as it is.** Kontakt opens the library itself, so it must be able to open it normally. Nothing is decrypted, and if
the saved multi of a protected sound is not marked as protected too, it is deleted and the loading stops.

**If it is interrupted** between steps 2 and 4, for example by a crash, the sound stays Kontakt's default until the loader is
started again, which puts the original back first.

### What it needs

- Windows, Kontakt 8 as standalone program and VST3, and Python 3 without extra packages. Tried with Kontakt 8.13.1 and Live 12.4.
- Ableton Live open, not playing or recording, with LiveBridge connected.
- For way 1, a Kontakt 8 preset saved once by hand, as the template.
- For way 2, in the standalone Kontakt: *Developer Options* switched on, and the audio driver set to *WASAPI (Shared Mode)*, so that
  it doesn't take the sound device away from Live. Developer Options let Kontakt scripts change files and start programs on the PC,
  so run only scripts you trust.

### Settings

Copy `loader\settings.example.json` to `loader\settings.json` and put in your folders. What you leave out is looked for in the usual
place.

| Setting | What it is |
|---|---|
| `livebridge` | The folder with LiveBridge; not needed if its Python package is installed |
| `kontakt` | `Kontakt 8.exe`, the standalone program. A portable Kontakt works too |
| `template` | For way 1: a preset of Kontakt 8 that you saved in Live, with exactly one, unprotected instrument in it |
| `presets` | For way 1: where the presets go, a folder in Live's User Library. They stay there and are used again |
| `index` | The index, if it isn't `bin\publish\kontakt-kompass.db` |
| `default_multi` | Kontakt's default multi, `kontakt_def.nkm`, if it isn't found |
| `kontakt_settings` | `Settings.cfg` of a portable Kontakt, if it isn't found. Only used to see if Developer Options are on |
| `work` | Where temporary files and the backup of the default multi go |

Without `template` and `presets`, everything is loaded in way 2. To choose the way yourself, add `--route preset` or
`--route scripted`.

### Limits

- Way 2 has loaded protected instruments and a protected snapshot. In the latest tests they took about 10 seconds,
  and Live's sound stayed on, with two different ASIO drivers. One was also checked by ear and sounded right.
- Way 1 took about 12 seconds with a new preset, most of it waiting until Live noticed the file. Not checked by ear yet.
- One sound at a time, always on a new track. Don't add a Kontakt by hand while a sound is loading: it could open with that sound.
- Only Kontakt 8 is supported. Way 1 has worked in Kontakt 7 and 6 in a trial, but these scripts don't offer it. Way 2 is
  for Kontakt 8 only: in the one try with Kontakt 7, its plug-in crashed Live, and Kontakt 6 and older have no Lua scripting.
- Multis (`.nkm`) can't be loaded, nor snapshots whose instrument is unknown.
- A message in Kontakt, such as one about missing samples, probably stops the loading after two minutes.

## Without Claude

To search without Claude: `KontaktKompass.exe search dark felt piano --type nksn`

Details for developers: [AGENTS.md](AGENTS.md).
