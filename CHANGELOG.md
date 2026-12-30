# Changelog

Each release gets a section `## <version>`; the release workflow publishes it as the release notes.

## 0.5.1

- **The ordering set in Plex is a pill** – at the top of the details panel (import and library check) and in the ordering dialog you see which episode ordering the show is set to in Plex, and whether that is only the library default.
- **Clearer dialog for the release ordering** – each choice says what happens to the numbers (“episode 02 becomes episode 03”), with the title behind it and a warning if the library already has the episode. The likelier choice comes first.

## 0.5.0

- **Choose the ordering of a whole release** – e.g. Doctor Who (2023) set to DVD order in Plex, but a season 2 release numbered in aired order: every episode is off by one. Right-click a yellow row (or use the button in the details) and choose which episodes the files hold; all files of the release are renumbered at once, or only the rows you selected. A title in the file name still decides, and numbers you set by hand stay.
- **The show's ordering in Plex is shown** – in the note and in the details panel, so you can see what the numbers are checked against.
- Fixed: a “same target” conflict stayed after the other file had been given another number.
- Fixed: the match dialog started with the number from the file name even if ShelfSort had already corrected it, and confirming it brought the wrong number back.

## 0.4.1

- **Obfuscated release files** – files like `tvs-mr-selfridge-dd51-ded-dl-18p-ithd-avc-301.mkv` were taken for movies with no TMDB match. Now a file that names no season and episode takes them from its release folder (`Mr.Selfridge.S03E01.Folge.1…`); in a season folder the `-301` code at the end gives the episode.
- **Take a manual match over** – after picking a match by hand for one file, ShelfSort offers it for the other files of the same name or release folder. Each file keeps its own season and episode.
- An episode Plex knows but has no title for (“Folge 21”) is no longer marked as unknown; the file is simply named without a title.

## 0.4.0

- **Files numbered by another episode ordering** – e.g. a Disney+ release of Bluey season 3: Disney+ numbers it differently than TheTVDB, which Plex uses, so the episodes played under the wrong titles.
  - *Import*: an episode title in the release name decides the number; a streaming tag (`DSNP` for Disney+, `iP` for BBC iPlayer) translates it through the ordering Plex has for that service. A number that means another episode in some other ordering is marked for review, with the alternatives in the note.
  - *Check library* (with Plex sync): the file lengths Plex measured are compared with every ordering the show offers. A season that clearly fits another ordering gets a hint row and the new numbers (never preselected). If several orderings fit but place the files differently, double-click the hint row and choose – after watching one of the episodes where they differ. Only works where episode lengths differ; adds a few seconds per show.
- **Specials check** – shows of the same name are told apart by their year (“Doctor Who (2005)”, “Doctor Who (2023)”), with the folder in the details and the confirmation. Specials without a file in the show's folder are marked “(no file)”. The hint and the confirmation say plainly that switching the ordering copies and moves nothing.

## 0.3.1

- **Calmer look** – status columns are rounded badges instead of coloured cells, the main action of each screen is an accent-coloured button, and a selected row is one tinted row (Windows 11 drew a small bar in front of every cell). Long paths are shortened in the middle so the file name stays visible, empty lists say what to do, the log area starts small and the transfer panel takes less room.
- **More useful log file** – it now records the setup (versions, languages, naming template, libraries, whether a TMDB key and Plex sign-in exist – never the key or token themselves), every scan result with duration, and every run with its outcome. Problems that used to be handled silently, such as a Plex episode list that could not be loaded or an unreadable settings file, are now noted as warnings. Attach it to bug reports: *History → Open log file*.

## 0.3.0

- **Upgrades** – if an imported movie is already in your library, ShelfSort compares the two copies (resolution, then source – e.g. 2160p over 1080p, Blu-ray over WEB, remux over rip) and offers to replace the old file with a better one. A worse or equal copy is marked as a conflict. Never preselected; the confirmation lists every movie that will be replaced, and the old file is deleted only after the new one is completely copied and verified. If the existing file's name says nothing about its quality, the note shows both file sizes so you can decide.
- **High-DPI screens** – at 150–200 % display scaling, the main window and dialogs could be larger than the screen. They now open at most 90 % of the screen size.
- **Keyboard** – in the lists, Space ticks or unticks the selected rows, Enter opens the match dialog.

## 0.2.1

- **Leftovers of interrupted transfers** – *Check library* with “Empty folders and leftovers” now also finds incomplete `*.partial` copies (offered for deletion – the original was never deleted) and files left under a temporary `*.shelfsort-tmp` name (they get their name back). Never preselected; a `.partial` younger than 15 minutes is left alone in case a transfer is still running.
- **Clearer English texts** – consistent terms (“episode ordering”, specials moving “into the regular seasons”), “sign-in” instead of “token”, and a number of awkward phrasings reworded.

## 0.2.0

- **Naming templates for Plex, Jellyfin and Kodi** – *Settings → Names* chooses how new folders and files are named: Plex (`{tmdb-…}`, the default as before), Jellyfin (`[tmdbid-…]`, year in show folders), Kodi (no ID in the name) – or each part by hand: ID style, year in show folders, `Season`/`Staffel`, episode titles.
- **.nfo files for Kodi** – with the Kodi template, new movies get a `.nfo` and new shows a `tvshow.nfo` with the TMDB link, so Kodi knows exactly which title it is. Existing `.nfo` files are never overwritten; undo removes the ones ShelfSort created.
- **Existing folders in any format** – `{tmdb-…}`, `[tmdbid-…]` and folders without an ID are all recognised, so new episodes join their show whatever named it. After switching templates, *Check library* suggests renaming the existing folders (nothing happens without asking).
- **Movie editions and 3D** – Director's Cut, Extended, Final Cut, Unrated, IMAX, 3D and others get their own file next to the regular version (`Aliens (1986) {edition-Director's Cut}.mkv`) instead of being reported as a duplicate.
- **Extras** – folders like `Bonus`, `Special Features` or `Making of` and Plex extras such as `Arrival (2016)-trailer.mkv` are no longer taken for the movie itself.
- Fixed: `Blade.Runner.1982.The.Final.Cut…` was recognised as a TV episode.

## 0.1.1

- **Cancel during scans** – the import scan, the library check and the specials check now have a Cancel button. Import and library check keep what they found so far.
- **Checks before a run** – write access and free space on the target drive are checked first; if something is missing, nothing is touched and you see why (e.g. “Not enough space on X:\Media: 48.3 GB needed, 12.1 GB free”).
- **Network share lost during a transfer** – the run stops right away instead of failing every remaining file; originals stay untouched.
- **Original in use** (e.g. still open in a player) – the verified copy counts as done, with a note to delete the original by hand.
- **Paths over 260 characters** – on Windows without long path support, such targets are marked as conflicts in the list instead of failing during the transfer.

## 0.1.0

First public version.

- Import from download folders: movies and episodes are recognised from their file names, matched on TMDB, renamed the way Plex expects and moved into the library (copied safely across drives, with progress and cancel).
- Library check: wrong folder and file names, episodes in the wrong season folder, missing episode titles, duplicates and empty folders.
- Plex sync: episode numbers follow the episode order set for the show in Plex (e.g. TheTVDB DVD or BBC iPlayer order).
- Specials check: shows which episode order puts a show's specials into the regular seasons and switches it in Plex.
- Several movie and show libraries, each with its own title language; Plex login in the browser, server and folders found automatically.
- History with undo for every run, log file for bug reports.
- German and English user interface.
