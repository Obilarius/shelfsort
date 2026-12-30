"""Plan items shared by import and audit."""
from __future__ import annotations

import functools
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .i18n import tr
from .matcher import Match
from .parse import Parsed, companion_target, companions


class ScanCancelled(Exception):
    """The user stopped an import scan or library check; raised from the progress callback."""


@dataclass
class Op:
    kind: str  # "move" | "rename_dir" | "delete_dir" | "delete_file" | "write" (new small file, e.g. .nfo)
    src: Path
    dst: Path | None = None
    text: str = ""  # content for "write"
    replaces: Path | None = None  # "move" that replaces this existing file (better quality)


@dataclass
class Override:
    """Manual choice from the match dialog."""
    kind: str  # "movie" | "show" | "ordering" (which ordering a season's or release's files are numbered by)
    tmdb_id: int
    season: int | None = None
    episodes: list[int] | None = None
    ordering: str | None = None


@dataclass
class PlexSetting:
    """The episode ordering a show is set to in Plex, in Plex's own words."""
    ordering: str
    label: str
    default: bool = False  # nothing set for the show itself: the library's default applies
    show: str = ""  # title and year in Plex; empty if the show isn't there yet


@dataclass
class Reading:
    """What the number in a release name means in one episode ordering."""
    ordering: str
    label: str
    code: str  # the number in the name, "S02E01"
    title: str = ""  # empty: the ordering has no such number
    guid: str = ""


@dataclass
class PlanItem:
    kind: str  # movie | episode | show_dir | empty
    source: Path
    group: str
    target: Path | None = None
    status: str = "ok"  # ok | review | conflict | error | done
    note: str = ""
    match: Match | None = None
    parsed: Parsed | None = None
    ops: list[Op] = field(default_factory=list)
    selected: bool = False
    cleanup: Path | None = None  # import: release folder to trash afterwards
    # Re-plan with a manual match; returns the replacement items for this group.
    replan: Callable[[Override], list["PlanItem"]] | None = None
    dialog_kind: str = "movie"  # what the match dialog searches for
    library: str = ""  # title of the library the target lies in
    # Import only: re-plan into another library of the same kind (local root folder)
    retarget: Callable[[Path], list["PlanItem"]] | None = None
    episode_info: dict | None = None  # TMDB episode (name, overview, still_path) for the details panel
    choices: list[tuple[str, str]] = field(default_factory=list)  # orderings to pick from (value, label)
    # Import only: the number means different episodes depending on the ordering (Plex's own one first)
    readings: list[Reading] = field(default_factory=list)
    numbered_by: str | None = None  # ordering the user picked for the release
    plex_setting: PlexSetting | None = None  # episode ordering the show is set to in Plex
    unclashed: tuple[str, str] | None = None  # status and note before "same target as another file"

    def add_note(self, text: str) -> None:
        self.note = f"{self.note} · {text}" if self.note else text

    def add_nfo(self, path: Path, kind: str, tmdb_id: int) -> None:
        """Kodi .nfo with the TMDB link, if the scheme wants one and there is none yet."""
        from . import naming
        if naming.scheme.nfo and not path.exists() and not any(o.kind == "write" and o.dst == path for o in self.ops):
            self.ops.append(Op("write", path, path, naming.nfo_text(kind, tmdb_id)))

    def set_video_move(self, video: Path, target: Path) -> None:
        self.target = target
        if video == target and video.name == target.name:
            return
        self.ops.append(Op("move", video, target))
        for c in companions(video):
            self.ops.append(Op("move", c, companion_target(c, video, target)))


MAX_PATH = 259  # Windows without long path support


@functools.cache
def long_paths_enabled() -> bool:
    """Windows handles paths over 260 characters only with this switched on (Linux/macOS always)."""
    if sys.platform != "win32":
        return True
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except OSError:
        return False


def too_long(it: PlanItem) -> int:
    """Length of the longest target path if Windows can't handle it, else 0."""
    if long_paths_enabled():
        return 0
    longest = max((len(str(o.dst)) for o in it.ops if o.dst is not None), default=0)
    return longest if longest > MAX_PATH else 0


def _preselect(it: PlanItem) -> bool:
    return it.status == "ok" and bool(it.ops) and it.kind not in ("empty", "leftover")


def mark_duplicates(items: list[PlanItem]) -> None:
    """Flag files with the same target. Run again when rows were re-planned: a clash that is gone clears."""
    before = [it for it in items if it.unclashed is not None]
    for it in before:
        if it.status == "conflict":
            it.status, it.note = it.unclashed
        it.unclashed = None
    targets: dict[str, list[PlanItem]] = {}
    for it in items:
        if it.target is not None and it.ops and it.status not in ("done", "error"):
            targets.setdefault(str(it.target).lower(), []).append(it)
    for same in targets.values():
        if len(same) < 2:
            continue
        for it in same:
            it.unclashed = (it.status, it.note)
            it.status = "conflict"
            it.add_note(tr("Mehrere Dateien mit gleichem Ziel"))
            if not any(it is x for x in before):
                it.selected = False
    for it in before:
        if it.unclashed is None:
            it.selected = _preselect(it)


def finalize(items: list[PlanItem]) -> list[PlanItem]:
    """Flag over-long paths and duplicate targets, preselect what is safe."""
    for it in items:
        if n := too_long(it):
            it.status = "conflict"
            it.add_note(tr("Pfad zu lang ({n} Zeichen, Windows erlaubt {max}) – Titel kürzen oder lange Pfade "
                           "in Windows einschalten", n=n, max=MAX_PATH))
    for it in items:
        it.selected = _preselect(it)
    mark_duplicates(items)
    return items
