"""Checking the existing Plex library for names that should be fixed."""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from guessit import guessit

from .i18n import tr
from .importer import ProgressFn
from .library import Library, list_dirs, localized
from .matcher import find_movie, find_show, movie_by_id, show_by_id
from .naming import (SEASON_DIR_RE, SHOW_NFO, YEAR_SUFFIX_RE, episode_code, episode_name, movie_file, movie_folder,
                     movie_name, show_folder, strip_ids, title_of, tmdb_id_of, valid_movie_dir, valid_show_dir)
from .parse import (RELEASE_JUNK, current_episode_title, edition_in, episode_numbers, has_video, parse_release,
                    walk_videos)
from .plan import Op, Override, PlanItem, PlexSetting, ScanCancelled, finalize
from .plex_sync import PlexCatalog, PlexEpisode, ProviderError, find_by_title, is_placeholder, season_offsets

log = logging.getLogger("shelfsort")
_LOOSE_CODE = re.compile(r"S\d{1,3}E[\d,.]+(?:-?E\d+)*\s*-\s*", re.IGNORECASE)


@dataclass
class AuditOptions:
    movies: bool = True
    shows: bool = True
    empty: bool = True
    episode_titles: bool = False  # also replace episode titles with the TMDB/Plex ones
    plex_sync: bool = False  # renumber episodes to match the show's ordering in Plex
    libraries: set[Path] | None = None  # library folders to check (None: all)

    def includes(self, root: Path) -> bool:
        return self.libraries is None or str(root).lower() in {str(p).lower() for p in self.libraries}


def build_audit_plan(tmdb, lib: Library, opts: AuditOptions,
                     progress: ProgressFn | None = None, catalog: PlexCatalog | None = None,
                     only_shows: set[Path] | None = None) -> list[PlanItem]:
    """only_shows: check just these show folders (e.g. after changing their ordering in Plex)."""
    movie_roots = [r for r in lib.movie_roots if opts.includes(r)]
    show_roots = [r for r in lib.show_roots if opts.includes(r)]
    plex_shows = {}
    if opts.shows and opts.plex_sync and catalog and show_roots:
        plex_shows = catalog.shows(progress)
    jobs = []
    if (opts.movies or opts.empty) and only_shows is None:
        for root in movie_roots:
            jobs += [(d, audit_movie_dir) for d in list_dirs(root)]
    if opts.shows or opts.empty:
        wanted = {str(p).lower() for p in only_shows} if only_shows is not None else None
        for root in show_roots:
            jobs += [(d, audit_show_dir) for d in list_dirs(root) if wanted is None or str(d).lower() in wanted]
    items: list[PlanItem] = []
    for i, (d, fn) in enumerate(jobs):
        if progress:
            try:
                progress(tr("Prüfe {parent}\\{name}", parent=d.parent.name, name=d.name), i, len(jobs))
            except ScanCancelled:
                break  # keep the folders checked so far
        if opts.empty:
            items += leftover_items(d)
        language = lib.language_of(d)  # each library may use its own title language (e.g. OV)
        t = localized(tmdb, language)
        try:
            if fn is audit_show_dir and str(d).lower() in plex_shows:
                try:
                    eps = catalog.load_episodes(plex_shows[str(d).lower()], language)
                except ProviderError as e:
                    # unofficial service down/changed: say so once, continue without Plex sync
                    items.append(PlanItem("show_dir", lib.tv_root, "plex-provider", status="error",
                                          note=tr("{error} – Plex-Abgleich übersprungen, Serien nur nach Namen geprüft",
                                                   error=e)))
                    plex_shows = {}
                else:
                    hints = {}
                    try:
                        hints = catalog.ordering_hints(plex_shows[str(d).lower()], eps)
                    except Exception as e:  # only an extra check - never let it stop the library check
                        log.warning("Length check for %s failed: %s", d.name, e)
                    items += audit_show_dir(d, t, lib, opts, plex_eps=eps, hints=hints,
                                            setting=plex_shows[str(d).lower()].setting())
                    continue
            items += fn(d, t, lib, opts)
        except Exception as e:
            items.append(PlanItem("movie" if fn is audit_movie_dir else "show_dir", d, str(d),
                                  status="error", note=str(e)))
    return finalize([it for it in items if it.ops or it.status != "ok"])


def _dir_stats(d: Path) -> str:
    count, size = 0, 0
    for dirpath, _, files in os.walk(d):
        for f in files:
            count += 1
            try:
                size += (Path(dirpath) / f).stat().st_size
            except OSError:
                pass
    if count == 0:
        return tr("leer")
    return tr("{count} Datei(en), {size} MB, kein Video", count=count, size=f"{size / 1024 / 1024:.1f}")


PARTIAL, PARKED = ".partial", ".shelfsort-tmp"
STILL_COPYING = 15 * 60  # a .partial younger than this may be a transfer that is still running


def leftover_items(d: Path, now: float | None = None) -> list[PlanItem]:
    """What an interrupted transfer left behind (network gone, crash):

    - "X.mkv.partial": an incomplete copy - the original was never deleted, so this can go.
    - "X.mkv.shelfsort-tmp": a complete file parked during chained renames - gets its name back.
    """
    now = now or time.time()
    items = []
    for dirpath, _, files in os.walk(d):
        for f in sorted(files):
            p = Path(dirpath) / f
            low = f.lower()
            if low.endswith(PARTIAL) and len(f) > len(PARTIAL):
                try:
                    st = p.stat()
                except OSError:
                    continue
                if now - st.st_mtime < STILL_COPYING:
                    continue
                items.append(PlanItem("leftover", p, f"{p}|leftover", status="review",
                                      note=tr("Unvollständige Kopie einer abgebrochenen Übertragung ({size} MB) "
                                              "– das Original wurde nicht gelöscht", size=f"{st.st_size / 1024 / 1024:.0f}"),
                                      ops=[Op("delete_file", p)]))
            elif low.endswith(PARKED) and len(f) > len(PARKED):
                orig = p.with_name(f[:-len(PARKED)])
                item = PlanItem("leftover", p, f"{p}|leftover", target=orig, status="review",
                                note=tr("Zwischenname einer abgebrochenen Umbenennung – bekommt seinen Namen zurück"),
                                ops=[Op("move", p, orig)])
                if orig.exists():
                    item.status = "conflict"
                    item.add_note(tr("{name} ist belegt", name=orig.name))
                items.append(item)
    return items


def empty_item(d: Path, group: str) -> PlanItem:
    return PlanItem("empty", d, group, status="review", note=_dir_stats(d), ops=[Op("delete_dir", d)])


def _guess_title_year(name: str, kind: str = "movie") -> tuple[str, int | None]:
    """Title/year from a library folder name.

    Clean names ('10 Cloverfield Lane', 'Blade Runner 2049 (2017)') are used as they are -
    guessit would read '10' as an episode or '2049' as S20E49. Only release-style names
    ('Some.Movie.2016.German.1080p...') go through guessit.
    """
    clean = strip_ids(name)
    if not RELEASE_JUNK.search(clean.replace(".", " ")) and not ("." in clean and " " not in clean):
        m = YEAR_SUFFIX_RE.search(clean)
        return title_of(clean), (int(m.group(1)) if m else None)
    try:
        info = dict(guessit(clean, {"type": kind}))
    except Exception:
        info = {}
    title = info.get("title") or title_of(clean)
    year = info.get("year")
    return (title[0] if isinstance(title, list) else title), (year[0] if isinstance(year, list) else year)


# --- movies -------------------------------------------------------------------------------

def audit_movie_dir(d: Path, tmdb, lib: Library, opts: AuditOptions,
                    override: Override | None = None) -> list[PlanItem]:
    group = str(d)
    videos = walk_videos(d)
    if not videos:
        return [empty_item(d, group)] if opts.empty and not has_video(d) else []
    if not opts.movies:
        return []

    item = PlanItem("movie", d, group, dialog_kind="movie")
    item.replan = lambda ov: finalize(audit_movie_dir(d, tmdb, lib, opts, ov))
    main = [v for v in videos if v.parent == d] or videos
    parts = {v: parse_release(v).part for v in main}
    editions = {v: edition_in(v) for v in main}
    # several files are fine if each is its own part or edition ("pt1"/"pt2", Theatrical/Director's Cut)
    if len(main) > 1 and len({(editions[v], parts[v]) for v in main}) < len(main):
        item.status, item.note = "review", tr("{count} Videodateien im Ordner – manuell prüfen", count=len(main))
        return [item]

    if valid_movie_dir(d.name) and not override:
        new_dir_name, base = d.name, strip_ids(d.name)
    else:
        fid = tmdb_id_of(d.name)
        if override or fid:
            match = movie_by_id(tmdb, override.tmdb_id if override else fid)
        else:
            title, year = _guess_title_year(d.name)
            if not year:
                p = parse_release(main[0])
                year = p.year
            match = find_movie(tmdb, title, year)
        if not match:
            item.status, item.note = "review", tr("Kein TMDB-Treffer – Doppelklick zum Suchen")
            return [item]
        item.match = match
        new_dir_name = movie_folder(match.title, match.year, match.tmdb_id)
        base = movie_name(match.title, match.year)
        if not (override or fid or match.confident):
            item.status = "review"
            item.add_note(tr("Treffer unsicher – bitte prüfen"))

    new_dir = d.parent / new_dir_name
    if new_dir_name != d.name:
        if new_dir.exists() and new_dir_name.lower() != d.name.lower():
            item.status = "conflict"
            item.add_note(tr("Zielordner existiert bereits: {name}", name=new_dir_name))
        item.ops.append(Op("rename_dir", d, new_dir))
        item.add_note(tr("Ordner umbenennen"))

    final_name = None
    for v in main:
        name = movie_file(base, editions[v], parts[v]) + v.suffix.lower()
        final_name = final_name or name
        before = len(item.ops)
        item.set_video_move(v, d / name)
        if len(item.ops) > before:
            item.add_note(tr("Datei umbenennen"))
    item.target = new_dir / final_name
    if item.match:  # written after the folder rename, so the path is the new one
        item.add_nfo(new_dir / (base + ".nfo"), "movie", item.match.tmdb_id)
    return [item]


# --- shows --------------------------------------------------------------------------------

def audit_show_dir(d: Path, tmdb, lib: Library, opts: AuditOptions,
                   override: Override | None = None, plex_eps: list[PlexEpisode] | None = None,
                   hints: dict | None = None, chosen: dict[int, str] | None = None,
                   setting: PlexSetting | None = None) -> list[PlanItem]:
    """hints: seasons whose file lengths fit other orderings (PlexCatalog.ordering_hints);
    chosen: the ordering picked by hand for such a season; setting: the show's ordering in Plex."""
    group = str(d)
    videos = walk_videos(d)
    if not videos:
        return [empty_item(d, group)] if opts.empty and not has_video(d) else []

    items: list[PlanItem] = []
    if opts.empty:
        for c in sorted(d.iterdir()):
            if c.is_dir() and not c.name.startswith(".") and not has_video(c):
                items.append(empty_item(c, group))
    if not opts.shows:
        return items

    def replan(ov: Override) -> list[PlanItem]:
        if ov.kind == "ordering":
            picked = {**(chosen or {}), ov.season: ov.ordering}
            return finalize(audit_show_dir(d, tmdb, lib, opts, override, plex_eps, hints, picked, setting))
        return finalize(audit_show_dir(d, tmdb, lib, opts, ov, plex_eps, hints, chosen, setting))

    show_id = tmdb_id_of(d.name)
    display = strip_ids(d.name)
    if override or not valid_show_dir(d.name):
        dir_item = PlanItem("show_dir", d, group, replan=replan, dialog_kind="show")
        if override or show_id:
            match = show_by_id(tmdb, override.tmdb_id if override else show_id)
        else:
            match = find_show(tmdb, *_guess_title_year(d.name, "episode"))
        if not match:
            dir_item.status, dir_item.note = "review", tr("Keine Serie bei TMDB – Doppelklick zum Suchen")
        else:
            dir_item.match = match
            show_id = match.tmdb_id
            new_name = show_folder(match.title, match.tmdb_id, match.year)
            dir_item.target = d.parent / new_name
            if new_name != d.name:
                dir_item.ops.append(Op("rename_dir", d, dir_item.target))
                dir_item.note = tr("Serienordner umbenennen")
                if dir_item.target.exists() and new_name.lower() != d.name.lower():
                    dir_item.status = "conflict"
                    dir_item.add_note(tr("Zielordner existiert bereits"))
            if not (override or tmdb_id_of(d.name) or match.confident):
                dir_item.status = "review"
                dir_item.add_note(tr("Treffer unsicher – bitte prüfen"))
            if dir_item.status == "ok":
                display = strip_ids(new_name)
            dir_item.add_nfo(dir_item.target / SHOW_NFO, "show", match.tmdb_id)
        items.append(dir_item)

    if show_id is None:  # folder without ID (e.g. Kodi style): find the show for the episode titles
        found = find_show(tmdb, *_guess_title_year(d.name, "episode"))
        show_id = found.tmdb_id if found and found.confident else None

    season_dirs: dict[int, Path] = {}
    for c in d.iterdir():
        m = SEASON_DIR_RE.match(c.name)
        if c.is_dir() and m:
            season_dirs.setdefault(int(m.group(1)), c)
    plex_by_num = {(e.season, e.episode): e for e in plex_eps or []}
    offsets: dict[int, int] = {}
    if plex_eps:
        known = [(n[0], n[1][0], t) for v in videos
                 if (n := episode_numbers(v.name)) and (t := loose_episode_title(v.stem))]
        offsets = season_offsets(known, plex_eps)
    remap = _ordering_remap(d, videos, season_dirs, plex_eps or [], hints or {}, chosen or {}, group, replan, items)

    for v in videos:
        nums = episode_numbers(v.name)
        it = PlanItem("episode", v, group, replan=replan, dialog_kind="show")
        title = loose_episode_title(v.stem) if plex_eps else current_episode_title(v.stem)
        if title and is_placeholder(title):
            title = None  # "Episode 3" is not a title

        key = (nums[0], nums[1][0]) if nums and len(nums[1]) == 1 else None
        real, label = remap.get(key, (None, ""))
        if real is not None and (real.season, real.episode) != key:
            # numbered by another ordering: the title in the name came with the wrong number too
            it.status = "review"
            it.add_note(tr("Laufzeit passt zu „{ordering}“: das ist {new} „{title}“", ordering=label,
                           new=episode_code(real.season, [real.episode]), title=real.title))
            nums = (real.season, [real.episode])
            title = None if is_placeholder(real.title) else real.title
        # multi-episode files (S01E01-E02) are left to the structural check
        elif plex_eps and not (nums and len(nums[1]) > 1):
            at = plex_by_num.get((nums[0], nums[1][0])) if nums else None
            if title and not (at and at.score(title) >= 0.999):
                near = (nums[0], nums[1][0] + offsets.get(nums[0], 0)) if nums else None
                hit, score = find_by_title(plex_eps, title, near)
                if hit is None and at and at.score(title) >= 0.85:
                    hit, score = at, at.score(title)  # close enough where it is, nothing better
                if hit is not None and nums and hit.season != nums[0] and score < 0.99:
                    hit = None  # jumping to another season needs a practically exact title
                if hit is not None and hit is not at:
                    old = episode_code(*nums) if nums else tr("ohne Nummer")
                    nums = (hit.season, [hit.episode])
                    at = hit
                    it.add_note(tr("Plex-Abgleich: {old} → {new} („{title}“)", old=old, new=episode_code(*nums), title=hit.title))
                    if score < 0.9:
                        it.status = "review"
                # No match anywhere: usually just a different translation of the title - the number
                # is left alone (only a title that clearly belongs to another episode moves a file).
            if nums and at and not is_placeholder(at.title) and (opts.episode_titles or not title):
                title = at.title

        if not nums:
            # no clean SxxEyy (e.g. "S07E05,5") and no Plex hint - flag it, never guess a rename
            it.status, it.note = "review", tr("Keine eindeutige SxxEyy-Nummer – manuell prüfen")
            items.append(it)
            continue
        season, eps = nums
        if not plex_eps and show_id and (opts.episode_titles or not title):
            title = tmdb.episode_title(show_id, season, eps[0]) or title
        season_dir = season_dirs.get(season) or d / Library.season_dir(d, season).name
        it.set_video_move(v, season_dir / (episode_name(display, season, eps, title) + v.suffix.lower()))
        if it.ops:
            if not it.note:
                it.note = tr("Staffelordner falsch") if v.parent != season_dir else tr("Dateiname")
            items.append(it)

    # A target occupied by a file that is not moving away would overwrite nothing - but it can't work either.
    # Plex keys episodes by number, not by file name: two files with S07E07 clash even if titled differently.
    moving = {str(op.src).lower() for it in items for op in it.ops if op.kind == "move"}
    staying: dict[tuple[int, int], Path] = {}
    for v in videos:
        n = episode_numbers(v.name)
        if n and str(v).lower() not in moving:
            staying[(n[0], n[1][0])] = v
    for it in items:
        if it.kind != "episode" or not it.ops or not it.target:
            continue
        n = episode_numbers(it.target.name)
        blocker = staying.get((n[0], n[1][0])) if n else None
        if blocker is not None and blocker != it.source:
            it.status = "conflict"
            it.add_note(tr("{code} ist schon belegt durch „{name}“ (wird nicht verschoben)",
                            code=episode_code(*n), name=blocker.name))
    for it in items:
        it.plex_setting = setting
    return items


def _ordering_remap(d: Path, videos: list[Path], season_dirs: dict[int, Path], plex_eps: list[PlexEpisode],
                    hints: dict, chosen: dict[int, str], group: str, replan, items: list[PlanItem]
                    ) -> dict[tuple[int, int], tuple[PlexEpisode, str]]:
    """Seasons whose file lengths fit another ordering: a hint row each, and for the files the episode they
    really are - {file number: (episode in the show's ordering, ordering label)}."""
    by_guid = {e.guid: e for e in plex_eps if e.guid}
    remap: dict[tuple[int, int], tuple[PlexEpisode, str]] = {}
    for season, candidates in sorted(hints.items()):
        files = {(n[0], n[1][0]) for v in videos
                 if (n := episode_numbers(v.name)) and n[0] == season and len(n[1]) == 1}
        maps = []
        for value, label, eps in candidates:
            by_num = {(e.season, e.episode): e for e in eps}
            maps.append((value, label, {k: by_guid.get(by_num[k].guid) for k in files if k in by_num}))
        pick = next((m for m in maps if m[0] == chosen.get(season)), None)
        if pick is None and all(m[2] == maps[0][2] for m in maps):
            pick = maps[0]  # the candidates agree on these files
        hint = PlanItem("season", season_dirs.get(season, d), group, status="review", dialog_kind="ordering",
                        replan=lambda ov, s=season: replan(Override("ordering", 0, season=s, ordering=ov.ordering)),
                        choices=[(v, label) for v, label, _ in maps])
        hint.note = tr("Staffel {season}: Die Laufzeiten der Dateien passen nicht zur Reihenfolge in Plex, sondern zu "
                       "{orderings} – die Dateien sind vermutlich danach nummeriert.", season=season,
                       orderings=" / ".join(label for _, label, _ in maps))
        if pick:
            hint.add_note(tr("Neue Nummern nach „{ordering}“ stehen unten – vorher eine Folge ansehen.",
                             ordering=pick[1]))
            if len(maps) > 1:
                hint.add_note(tr("Andere Reihenfolge: Doppelklick."))
            remap.update({k: (e, pick[1]) for k, e in pick[2].items() if e is not None})
        else:
            hint.add_note(tr("Die Reihenfolgen ordnen diese Dateien unterschiedlich zu – eine Folge ansehen, "
                             "dann per Doppelklick die passende wählen."))
        items.append(hint)
    return remap


def loose_episode_title(stem: str) -> str | None:
    """Title even after odd numbers like 'S07E05,5 - Die Schneemänner'."""
    t = current_episode_title(stem)
    if t:
        return t
    m = _LOOSE_CODE.search(stem)
    return stem[m.end():].strip() or None if m else None
