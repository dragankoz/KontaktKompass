# KontaktKompass

C# / .NET 11 program: `index` builds `kontakt-kompass.db` (SQLite, next to the exe unless `--db`), `serve` is the MCP server
**kontakt-library** (stdio) over it, `search` does the same from the command line. Modelled on SampleCompass (`app/`).

| File | Role |
|---|---|
| `Program.cs` | Commands and options |
| `NiFile.cs` | Reads the sound info block (maker, tags) of NI files; the layout is described at the top |
| `Inside.cs` | Reads the names of groups and samples inside unprotected instruments; layout and compression are described at the top |
| `Words.cs` | Normalising names, the synonym lists behind guessed tags and searches, keys and tempo |
| `Indexer.cs` | Scans the roots, reuses unchanged entries, writes a new database and swaps it in |
| `Listen.cs`, `listen/listen.py` | `listen`: CLAP vectors of the previews, in `kontakt-previews.db` beside the index. Runs in SampleCompass's analyzer environment |
| `Serve/Ears.cs`, `Serve/ClapText.cs` | Search by those vectors; `ClapText.cs` is SampleCompass's text encoder, and its model files are used from there |
| `Serve/Store.cs` | Filters, search and ranking, similarity by tags. Opens the database per call, so `index` can replace it |
| `Installed.cs`, `Guide.cs`, `ClaudeConfig.cs` | The installed copy: its folders and uninstall, the window with questions, the entry in the Claude app's settings |
| `Loader.cs`, `Serve/LoadTool.cs` | Start `loader/` from an installed copy on Windows; the MCP tool `load_sound`, offered only when switched on |
| `Serve/KontaktTools.cs`, `Serve/Server.cs` | The MCP tools, and the instructions Claude gets |
| `loader/load_sound.py` | Loads a sound into Live through LiveBridge: by preset, or by the standalone Kontakt and its default multi |
| `loader/make_preset.py`, `snaptool.py`, `snapmerge.py`, `snapparse.py` | A preset from an unprotected instrument or snapshot |
| `loader/nicontainer.py`, `fntable.py` | The NI container with its compression, and the list of sample paths |
| `loader/settings.py`, `index.py` | `settings.json` (not in the repository) and looking up sounds in the index |

## Rules

- Never write inside a library folder. Never read registration codes out of `.nicnt` files (only Name and Company).
- This repository is public: no database, no list of the owner's libraries, no sounds and no real NI files in it.
- Registering the MCP server or changing other settings on the owner's PC needs their OK.
- Encrypted instruments are left alone: never add a way around protection.
- The loader must always put Kontakt's default multi back, and must not use a multi that lost the protection mark of its source.

## Installers

- Modelled on SampleKompass. `installer/build.ps1` + `KontaktKompass.iss` (Windows), `installer/build-mac.sh` (one package for Apple Silicon and
  Intel). `.github/workflows/installers.yml` builds and tests both; the files are its artifacts. Raise `<Version>` in the project file. The tag
  `v<version>`, pushed or made with a new release on GitHub's page, publishes both as a pre-release, with `installer/release-notes.md`.
- An installed copy is recognized by `installed.txt` next to the program. Its index and settings are in the user's own folder (`Installed.Data`), not
  beside the program. On a Mac the program is in `program` inside that folder.
- Never change `AppId` in `KontaktKompass.iss` or the package identifiers. Ask the owner before publishing a release.
- The Windows installer runs `stop` before an update, because Claude keeps the exe open, and `cleanup` when uninstalling. `cleanup` never deletes
  the backup of Kontakt's default multi while a swap is unfinished.
- `tests/installed_test.py` tests an installed copy, loading included, with stand-ins for Kontakt and LiveBridge.

## Good to know

- Sound ids change with every index; `path` is the stable key.
- `tags.source` is `maker` for what is in the file and for our own tags derived from it, `guessed` for tags from names.
- Files from before Kontakt 5 have no sound info block. Some newer ones have only the placeholder `KontaktInstrument`.
- After changing a table, raise `SchemaVersion` in `Indexer.cs`: the next `index` then reads everything again.
- A synonym that is also a common word in library names (such as "acoustic" for guitar) does more harm than good.
- The previews' model hears character well, but often not the instrument. So `describe_sound` and `similar_sounds` add a share
  for names and tags (`NameWeight`, `TagWeight` in `Ears.cs`).
- `index` exits with 2 when a drive was offline or files couldn't be read.
- If Claude is running, it holds `bin\publish\KontaktKompass.exe` open and `dotnet publish` fails: quit Claude first.

Test after a change: `python tests/smoke_test.py bin\publish\KontaktKompass.exe` (made-up libraries, about a second).
`tests/listen_test.py` does the same for `listen`, with a stand-in for the model; it needs numpy, soundfile and soxr.
`python tests/loader_test.py` tests the loader with stand-ins for LiveBridge and Kontakt; it needs nothing else.
