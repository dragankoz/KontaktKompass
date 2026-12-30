# KontaktKompass

Finds sounds in your Kontakt libraries from Claude. It is the Kontakt sibling of
[SampleCompass](https://github.com/dragankoz/SampleCompass): one program builds an index, and an MCP server lets Claude
search it in plain words.

Things you can ask:

- "Find a dark felt piano in my Kontakt libraries."
- "Show me evolving metallic pads that have a preview."
- "Which snapshots are similar to this one, but from other libraries?"
- "What do I have from Heavyocity?"
- "Which libraries have the most choir sounds?"

It covers instruments (`.nki`), snapshots (`.nksn`) and multis (`.nkm`). Your Kontakt files are only read, never changed.

## What it knows about a sound

| What | Where it comes from |
|---|---|
| Name, folder, library | the files and folders |
| `maker_tags`, maker | stored in the file by the people who made the sound, such as "Synth Pad", "Dark" or "Bowed Strings"; not every file has them |
| `guessed_tags`, `key`, `bpm` | guessed from names, so they can be wrong |
| `instrument` | the instrument a snapshot belongs to |
| `preview` | the short `.ogg` recording that many libraries bring for each sound |

It does not listen to the sounds, and it can't load them into Kontakt.

## Quick start (Windows)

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

To search without Claude: `KontaktKompass.exe search dark felt piano --type nksn`

Details for developers: [AGENTS.md](AGENTS.md).
