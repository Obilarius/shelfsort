"""Planning the import of downloaded releases into the Plex library."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .library import Library, localized
from .matcher import find_movie, find_show, movie_by_id, norm, show_by_id
from .naming import SHOW_NFO, episode_code, episode_name, movie_file, movie_folder, movie_name, show_folder
from .parse import edition_in, episode_in_code, episode_numbers, is_extra, is_video, parse_release, walk_videos
from .quality import compare, quality_of
from .i18n import tr
from .plan import Override, PlanItem, Reading, ScanCancelled, finalize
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
                plex_eps: EpisodeSource | None = None, target: Path | None = None,
                numbered_by: str | None = None) -> PlanItem:
    """target: library folder chosen by the user; None = where the movie/show already is, else the default.
    numbered_by: episode ordering the user picked for the release."""
    parsed = parse_release(video)
    kind = ("movie" if override.kind == "movie" else "episode") if override else parsed.kind
    item = PlanItem(kind=kind, source=video, group=str(video), parsed=parsed,
                    dialog_kind="movie" if kind == "movie" else "show")
    item.numbered_by = numbered_by

    def replan(ov: Override) -> list[PlanItem]:
        if ov.kind == "ordering":  # keeps a match picked by hand
            return finalize([plan_import(video, root, tmdb, lib, override, plex_eps, target, ov.ordering)])
        return finalize([plan_import(video, root, tmdb, lib, ov, plex_eps, target, numbered_by)])

    item.replan = replan
    item.retarget = lambda t: finalize([plan_import(video, root, tmdb, lib, override, plex_eps, t, numbered_by)])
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
    if in_plex and hasattr(plex_eps, "setting"):
        item.plex_setting = plex_eps.setting(show_dir, match.tmdb_id)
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
        item.add_note(tr("Titel laut Plex-Reihenfolge „{ordering}“", ordering=item.plex_setting.label)
                      if item.plex_setting else tr("Titel laut Plex-Reihenfolge"))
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
    TheTVDB, which Plex uses. An episode title in the name decides, then the ordering picked for the release;
    a streaming tag translates the number through that service's ordering; a number that means another
    episode in some ordering gets a review.
    """
    p, n, picked = item.parsed, episodes[0], item.numbered_by
    single = len(episodes) == 1
    if not single and not picked:
        return season, episodes
    old = episode_code(season, episodes)
    own, own_label = (item.plex_setting.ordering, item.plex_setting.label) if item.plex_setting else ("", "")
    others: list = []

    def load_others() -> list:
        return plex_eps.orderings(show_dir, tmdb_id, language) if hasattr(plex_eps, "orderings") else []

    translated = None
    if picked:
        others = load_others()
        eps = in_plex if picked == own else next((e for v, _, e in others if v == picked), [])
        translated = _plex_numbers(season, episodes, eps, in_plex)

    here = next((e for e in in_plex if (e.season, e.episode) == (season, n)), None)
    if single and p.episode_title and not is_placeholder(p.episode_title):
        hit, score = find_by_title(in_plex, p.episode_title, (season, n))
        if hit is not None and score >= 0.9:
            if hit is not here:
                if translated != (hit.season, [hit.episode]):
                    item.status = "review"
                item.add_note(tr("Nummer nach Titel im Namen: {old} → {new} („{title}“)",
                                 old=old, new=episode_code(hit.season, [hit.episode]), title=hit.title))
            return hit.season, [hit.episode]

    differ = []  # (ordering, label, episode) where another ordering means another episode by this number
    if single:
        others = others or load_others()
        readings = [Reading(own, own_label, old, here.title if here else "", here.guid if here else "")]
        for value, label, eps in others:
            other = next((e for e in eps if (e.season, e.episode) == (season, n)), None)
            readings.append(Reading(value, label, old, other.title if other else "", other.guid if other else ""))
            if other and (here is None or (other.guid and other.guid != here.guid)):
                differ.append((value, label, other))
        if differ:
            item.readings = readings

    if picked:
        label = own_label if picked == own else next((lb for v, lb, _ in others if v == picked), picked)
        if translated is None:
            item.status = "review"
            item.add_note(tr("{code} gibt es in „{ordering}“ nicht oder Plex kennt die Folge nicht – Nummer prüfen",
                             code=old, ordering=label))
            return season, episodes
        if translated != (season, episodes):
            item.add_note(tr("Release zählt nach „{ordering}“: {old} → {new}", ordering=label, old=old,
                             new=episode_code(*translated)))
        return translated
    if not differ:
        return season, episodes
    item.status = "review"
    wanted = SERVICE_ORDERING.get(p.service or "")
    src = next((d for d in differ if d[0] == wanted or (p.service and p.service.lower() in d[1].lower())), None)
    mapped = next((e for e in in_plex if src and e.guid and e.guid == src[2].guid), None)
    if mapped:
        item.add_note(tr("{service}-Release: {old} ist dort „{title}“ – in Plex {new}", service=p.service,
                         old=old, title=mapped.title, new=episode_code(mapped.season, [mapped.episode])))
        return mapped.season, [mapped.episode]
    names: dict[str, list[str]] = {}
    for _, label, e in differ:
        names.setdefault(e.title, []).append(label)
    elsewhere = "; ".join(tr("„{title}“ bei {orderings}", title=t, orderings=", ".join(labels))
                          for t, labels in names.items())
    if here and own_label:
        item.add_note(tr("In Plex ist {code} „{title}“ (eingestellt: {ordering}), sonst {others} – zählt das Release "
                         "anders? Rechtsklick: Reihenfolge des Releases wählen", code=old, title=here.title,
                         ordering=own_label, others=elsewhere))
    else:
        item.add_note(tr("{code} ist je nach Reihenfolge eine andere Folge ({others}) – bitte prüfen oder per "
                         "Rechtsklick die Reihenfolge des Releases wählen", code=old, others=elsewhere))
    return season, episodes


def _plex_numbers(season: int, episodes: list[int], source: list[PlexEpisode],
                  in_plex: list[PlexEpisode]) -> tuple[int, list[int]] | None:
    """Numbers of one ordering in the ordering Plex uses; None if an episode is missing or a double
    episode would no longer be one."""
    there = {(e.season, e.episode): e.guid for e in source if e.guid}
    here = {e.guid: (e.season, e.episode) for e in in_plex if e.guid}
    found = [here.get(there.get((season, n), "")) for n in range(episodes[0], episodes[-1] + 1)]
    if not found or None in found:
        return None
    first_season, first = found[0]
    if found != [(first_season, first + i) for i in range(len(found))]:
        return None
    return first_season, [first] if len(found) == 1 else [first, first + len(found) - 1]


@dataclass
class OrderingExample:
    """One file under a choice of ordering: what it holds and what becomes of it."""
    code: str  # number in the file name
    title: str  # episode it would be; empty: the ordering has no such number
    new_code: str  # number it gets; empty: Plex's ordering doesn't have the episode
    exists: bool  # the library already has that file


@dataclass
class OrderingChoice:
    """Orderings that read all files of a release the same way."""
    ordering: str
    labels: list[str]
    own: bool  # the ordering Plex uses: the numbers are right as they are
    examples: list[OrderingExample] = field(default_factory=list)


def release_files(items: list[PlanItem], it: PlanItem) -> list[PlanItem]:
    """The files a choice of ordering for `it` applies to: same show, same release folder."""
    return [x for x in items if x.replan and x.status != "done" and x.kind == "episode" and x.match and it.match
            and x.match.tmdb_id == it.match.tmdb_id and x.cleanup == it.cleanup
            and (x.readings or (x.parsed and len(x.parsed.episodes) > 1))]


def ordering_choices(items: list[PlanItem], examples: int = 3) -> list[OrderingChoice]:
    """What to choose from for these files, likeliest first: orderings that make no difference are one choice."""
    items = [it for it in items if it.readings]
    rows = [it.readings for it in items]
    if not rows:
        return []
    by_meaning: dict[tuple, OrderingChoice] = {}
    for i, first in enumerate(rows[0]):
        column = [next((r for r in row if r.ordering == first.ordering), Reading("", "", "")) for row in rows]
        if not any(r.title for r in column):
            continue  # has none of these numbers
        key = tuple(r.guid or r.title for r in column)
        if key in by_meaning:
            by_meaning[key].labels.append(first.label)
        else:
            by_meaning[key] = OrderingChoice(first.ordering, [first.label], own=i == 0)
            by_meaning[key].examples = [_example(it, r) for it, r in zip(items[:examples], column)]
    # Plex's own numbers are what raised the doubt; and nobody imports what is already there
    return sorted(by_meaning.values(), key=lambda c: (sum(e.exists for e in c.examples), c.own))


def _example(it: PlanItem, reading: Reading) -> OrderingExample:
    new = it.replan(Override("ordering", 0, ordering=reading.ordering))[0]
    nums = episode_numbers(new.target.name) if new.target else None
    code = episode_code(*nums) if nums else ""
    own = it.readings[0]
    if code == reading.code and reading.guid != own.guid:
        code = ""  # kept its number only because there is none for it in Plex
    return OrderingExample(reading.code, reading.title, code, bool(code and new.target.exists()))
