"""Planning the import of downloaded releases into the Plex library."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .library import Library, localized
from .matcher import find_movie, find_show, movie_by_id, norm, show_by_id
from .naming import SHOW_NFO, episode_code, episode_name, movie_file, movie_folder, movie_name, show_folder
from .parse import edition_in, episode_in_code, is_extra, is_video, parse_release, walk_videos
from .quality import compare, quality_of
from .i18n import tr
from .plan import Override, PlanItem, ScanCancelled, finalize
from .plex_sync import SERVICE_ORDERING, PlexEpisode, find_by_title, is_placeholder

ProgressFn = Callable[[str, int, int], None]
# (show folder, TMDB id, language) -> episode list in the order Plex uses / will use for that show
EpisodeSource = Callable[..., "list | None"]


def release_dir(video: Path, root: Path) -> Path | None:
    rel = video.relative_to(root)
    return root / rel.parts[0] if len(rel.parts) > 1 else None


def build_import_plan(root: Path, tmdb, lib: Library, min_bytes: int,
                      progress: ProgressFn | None = None, plex_eps: EpisodeSource | None = None) -> list[PlanItem]:
    videos = walk_videos(root, min_bytes)
    items: list[PlanItem] = []
    try:
        for i, v in enumerate(videos):
            if progress:
                progress(tr("Erkenne {name}", name=v.name), i, len(videos))
            items.append(plan_import(v, root, tmdb, lib, plex_eps=plex_eps))
    except ScanCancelled:
        pass  # keep what was recognised so far
    return finalize(items)


def plan_import(video: Path, root: Path, tmdb, lib: Library, override: Override | None = None,
                plex_eps: EpisodeSource | None = None, target: Path | None = None) -> PlanItem:
    """target: library folder chosen by the user; None = where the movie/show already is, else the default."""
    parsed = parse_release(video)
    kind = ("movie" if override.kind == "movie" else "episode") if override else parsed.kind
    item = PlanItem(kind=kind, source=video, group=str(video), parsed=parsed,
                    dialog_kind="movie" if kind == "movie" else "show")
    item.replan = lambda ov: finalize([plan_import(video, root, tmdb, lib, ov, plex_eps, target)])
    item.retarget = lambda t: finalize([plan_import(video, root, tmdb, lib, override, plex_eps, t)])
    item.cleanup = release_dir(video, root)
    try:
        if kind == "movie":
            _plan_movie(item, video, tmdb, lib, override, target)
        else:
            _plan_episode(item, video, tmdb, lib, override, plex_eps, target)
    except Exception as e:  # network errors etc. - keep the row, show the reason
        item.status, item.note = "error", str(e)
    if item.target and (r := lib.root_of(item.target)):
        item.library = lib.title(r)
    return item


def _in_language(match, by_id, tmdb, language: str | None):
    """The match with title/overview in the target library's language (e.g. English for an OV library)."""
    t = localized(tmdb, language)
    if t is tmdb:
        return match
    other = by_id(t, match.tmdb_id)
    if not other:
        return match
    other.confident = match.confident
    return other


def _existing(found: Path | None, target: Path | None, lib: Library) -> tuple[Path | None, Path | None]:
    """(folder to use, folder in another library). A chosen target library wins over an existing folder."""
    if found and target and lib.root_of(found) != target:
        return None, found
    return found, None


def _known_movie(lib: Library, match) -> Path | None:
    """Folder of this movie: by TMDB ID, else by exact name for folders without ID ('Title (2017)')."""
    return lib.movie_by_id.get(match.tmdb_id) or lib.movie_by_name.get(movie_name(match.title, match.year).lower())


def _known_show(lib: Library, match) -> Path | None:
    """Folder of this show: by TMDB ID, else 'Title (2019)' or a plain 'Title' without ID."""
    return lib.show_by_id.get(match.tmdb_id) or next(
        (d for name in (movie_name(match.title, match.year), movie_name(match.title, None))
         if (d := lib.show_by_name.get(name.lower()))), None)


def _find_any(find, tmdb, p):
    """First confident match over the parsed title and its fallbacks, else the first match at all."""
    first = None
    for title in p.titles():
        m = find(tmdb, title, p.year)
        if m and m.confident:
            return m
        first = first or m
    return first


def _plan_movie(item: PlanItem, video: Path, tmdb, lib: Library, ov: Override | None,
                target: Path | None = None) -> None:
    p = item.parsed
    match = movie_by_id(tmdb, ov.tmdb_id) if ov else _find_any(find_movie, tmdb, p)
    if not match:
        item.status, item.note = "review", tr("Kein TMDB-Treffer für „{title}“ – Doppelklick zum Suchen", title=p.title)
        return
    existing, elsewhere = _existing(_known_movie(lib, match), target, lib)
    root = lib.root_of(existing) if existing else (target or lib.movies_root)
    match = _in_language(match, movie_by_id, tmdb, lib.language_of(root))
    item.match = match
    folder = existing or root / movie_folder(match.title, match.year, match.tmdb_id)
    name = movie_file(movie_name(match.title, match.year), p.edition, p.part)
    item.set_video_move(video, folder / (name + video.suffix.lower()))
    item.add_nfo(folder / (movie_name(match.title, match.year) + ".nfo"), "movie", match.tmdb_id)

    if p.edition:
        item.add_note(tr("Fassung: {edition}", edition=p.edition))
    if not (match.confident or ov):
        item.status = "review"
        item.add_note(tr("Treffer unsicher – bitte prüfen"))
    if elsewhere:
        item.status = "review"
        item.add_note(tr("Film liegt schon in Bibliothek „{library}“", library=lib.title(lib.root_of(elsewhere))))
    elif existing:
        videos = [f for f in existing.iterdir() if f.is_file() and is_video(f) and not is_extra(f)]
        same = [f for f in videos if edition_in(f) == p.edition]  # another edition is welcome
        if same:
            _offer_replace(item, video, same)
            return
        if videos:
            item.add_note(tr("weitere Fassung neben: {files}", files=', '.join(f.name for f in videos)))
    else:
        similar = lib.movie_by_title.get(norm(match.title))
        if similar:
            item.status = "review"
            item.add_note(tr("Ähnlicher Ordner vorhanden: {name}", name=similar[0].name))
    if item.target.exists():
        item.status = "conflict"
        item.add_note(tr("Ziel existiert bereits"))


def _offer_replace(item: PlanItem, video: Path, same: list[Path]) -> None:
    """The movie is already there: offer to replace it if the new copy is better. Never preselected -
    the old file is deleted for good once the new one is copied and verified."""
    old = same[0]
    verdict, note = compare(quality_of(video), quality_of(old))
    item.add_note(note)
    item.ops[0].replaces = old
    for op in item.ops[1:]:  # subtitles with the same names as the old ones replace them too
        if op.kind == "move" and op.dst.exists():
            op.replaces = op.dst
    item.status = "review" if verdict in (1, None) else "conflict"
    if len(same) > 1:
        item.add_note(tr("weitere vorhandene Dateien bleiben: {files}", files=", ".join(f.name for f in same[1:])))


def _plan_episode(item: PlanItem, video: Path, tmdb, lib: Library, ov: Override | None,
                  plex_eps: EpisodeSource | None = None, target: Path | None = None) -> None:
    p = item.parsed
    season = ov.season if ov and ov.season is not None else p.season
    episodes = ov.episodes if ov and ov.episodes else p.episodes
    if season is not None and not episodes:  # season from the match dialog, episode only in a "-302" code
        episodes = episode_in_code(video.stem, season)
    match = show_by_id(tmdb, ov.tmdb_id) if ov else _find_any(find_show, tmdb, p)
    if not match:
        item.status, item.note = "review", tr("Keine Serie „{title}“ bei TMDB – Doppelklick zum Suchen", title=p.title)
        return
    item.match = match
    if season is None or not episodes:
        item.status, item.note = "review", tr("Staffel/Folge nicht erkannt – Doppelklick zum Eintragen")
        return

    existing, elsewhere = _existing(_known_show(lib, match), target, lib)
    root = lib.root_of(existing) if existing else (target or lib.tv_root)
    language = lib.language_of(root)
    match = _in_language(match, show_by_id, tmdb, language)
    tmdb = localized(tmdb, language)  # episode titles below in the library's language too
    item.match = match
    show_dir = existing or root / show_folder(match.title, match.tmdb_id, match.year)
    # Shows Plex already knows: titles come from the Plex list in the show's chosen ordering
    # (e.g. TheTVDB "BBC iPlayer"), so the name matches what Plex shows for this number.
    # New shows too: Plex will number them by the library's default ordering once imported.
    in_plex = plex_eps(show_dir, match.tmdb_id, language) if plex_eps else None
    if in_plex and not (ov and ov.episodes):
        season, episodes = _check_numbering(item, season, episodes, in_plex, plex_eps, show_dir, match.tmdb_id,
                                            language)
    if in_plex:
        by_num = {(e.season, e.episode): e for e in in_plex}

        def title_of(n):
            e = by_num.get((season, n))
            return None if e is None or is_placeholder(e.title) else e.title

        first = by_num.get((season, episodes[0]))
        item.episode_info = first.info() if first else None
    else:
        def title_of(n):
            return tmdb.episode_title(match.tmdb_id, season, n)

        item.episode_info = tmdb.episode(match.tmdb_id, season, episodes[0])
    t1 = title_of(episodes[0])
    title = t1
    if len(episodes) > 1 and episodes[-1] != episodes[0]:
        t2 = title_of(episodes[-1])
        title = f"{t1} & {t2}" if t1 and t2 else t1
    name = episode_name(lib.display_name(show_dir), season, episodes, title)
    item.set_video_move(video, lib.season_dir(show_dir, season) / (name + video.suffix.lower()))
    item.add_nfo(show_dir / SHOW_NFO, "show", match.tmdb_id)

    if not (match.confident or ov):
        item.status = "review"
        item.add_note(tr("Serien-Treffer unsicher – bitte prüfen"))
    if elsewhere:
        item.status = "review"
        item.add_note(tr("Serie liegt schon in Bibliothek „{library}“ – Folge käme in einen zweiten Serienordner",
                         library=lib.title(lib.root_of(elsewhere))))
    elif not existing:
        item.add_note(tr("Neue Serie"))
    if in_plex:
        item.add_note(tr("Titel laut Plex-Reihenfolge"))
    if t1 is None and in_plex and first is not None:
        item.add_note(tr("Plex kennt die Folge, aber ohne Titel"))  # e.g. "Folge 21" - nothing better anywhere
    elif t1 is None:
        item.status = "review"
        item.add_note(tr("Folge in Plex-Reihenfolge unbekannt – Nummer prüfen") if in_plex
                      else tr("Folge nicht bei TMDB (andere Reihenfolge?) – ohne Titel"))
    if item.target.exists():
        item.status = "conflict"
        item.add_note(tr("Ziel existiert bereits"))


def _check_numbering(item: PlanItem, season: int, episodes: list[int], in_plex: list[PlexEpisode], plex_eps,
                     show_dir: Path, tmdb_id: int, language: str | None) -> tuple[int, list[int]]:
    """Is the number in the release name the episode Plex means by it? Returns the number to use.

    Releases count the way their source does: a Disney+ release numbers Bluey season 3 differently than
    TheTVDB, which Plex uses. An episode title in the name decides; a streaming tag translates the number
    through that service's ordering; a number that means another episode in some ordering gets a review.
    """
    if len(episodes) != 1:
        return season, episodes
    p, n = item.parsed, episodes[0]
    here = next((e for e in in_plex if (e.season, e.episode) == (season, n)), None)
    if p.episode_title and not is_placeholder(p.episode_title):
        hit, score = find_by_title(in_plex, p.episode_title, (season, n))
        if hit is not None and score >= 0.9:
            if hit is not here:
                item.status = "review"
                item.add_note(tr("Nummer nach Titel im Namen: {old} → {new} („{title}“)",
                                 old=episode_code(season, [n]), new=episode_code(hit.season, [hit.episode]),
                                 title=hit.title))
            return hit.season, [hit.episode]
    orderings = getattr(plex_eps, "orderings", None)
    differ = []  # (ordering, label, episode) where another ordering means another episode by this number
    for value, label, eps in (orderings(show_dir, tmdb_id, language) if orderings else []):
        other = next((e for e in eps if (e.season, e.episode) == (season, n)), None)
        if other and (here is None or (other.guid and other.guid != here.guid)):
            differ.append((value, label, other))
    if not differ:
        return season, episodes
    item.status = "review"
    wanted = SERVICE_ORDERING.get(p.service or "")
    src = next((d for d in differ if d[0] == wanted or (p.service and p.service.lower() in d[1].lower())), None)
    mapped = next((e for e in in_plex if src and e.guid and e.guid == src[2].guid), None)
    if mapped:
        item.add_note(tr("{service}-Release: {old} ist dort „{title}“ – in Plex {new}", service=p.service,
                         old=episode_code(season, [n]), title=mapped.title,
                         new=episode_code(mapped.season, [mapped.episode])))
        return mapped.season, [mapped.episode]
    names: dict[str, list[str]] = {}
    for _, label, e in differ:
        names.setdefault(e.title, []).append(label)
    item.add_note(tr("{code} ist je nach Reihenfolge eine andere Folge ({others}) – bitte prüfen",
                     code=episode_code(season, [n]),
                     others="; ".join(tr("„{title}“ bei {orderings}", title=t, orderings=", ".join(labels))
                                      for t, labels in names.items())))
    return season, episodes
