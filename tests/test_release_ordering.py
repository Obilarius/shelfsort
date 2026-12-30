"""One choice of ordering for a whole release (Doctor Who 2023: Plex on DVD order, release in aired order)."""
from pathlib import Path

import pytest
from test_core import FakeTMDB, touch

from shelfsort.importer import build_import_plan, ordering_choices, release_files
from shelfsort.library import Library
from shelfsort.plan import Override, PlanItem, PlexSetting, finalize, mark_duplicates
from shelfsort.plex_sync import PlexEpisode, PlexShow

AIRED = ["Die Revolution der Roboter", "Lux", "Ruf der Tiefe", "Glückstag"]
DVD = ["Joy to the World", *AIRED]
RELEASE = "Doctor.Who.2023.S02.German.DL.1080p.BluRay.x264-GRP"


def eps(titles: list[str]) -> list[PlexEpisode]:
    return [PlexEpisode(2, n, t, guid=f"plex://episode/{t}") for n, t in enumerate(titles, 1)]


class Source:
    def __call__(self, show_dir, tmdb_id=None, language=None):
        return eps(DVD)

    def setting(self, show_dir, tmdb_id=None):
        return PlexSetting("tvdbDvd", "TheTVDB (DVD)", show="Doctor Who (2023)")

    def orderings(self, show_dir, tmdb_id=None, language=None):
        return [("tmdbAiring", "TMDB (Ausstrahlung)", eps(AIRED)), ("tvdbAiring", "TheTVDB (Ausstrahlung)", eps(AIRED)),
                ("tmdbGroup-1", "The Movie Database (Blu-ray)", eps(DVD))]


@pytest.fixture
def scan(tmp_path):
    FakeTMDB.shows[239770] = {"id": 239770, "name": "Doctor Who", "original_name": "Doctor Who",
                              "first_air_date": "2023-11-25"}
    tv, movies = tmp_path / "tv", tmp_path / "movies"
    (tv / "Doctor Who {tmdb-239770}" / "Season 02").mkdir(parents=True)
    movies.mkdir()

    def run(*names: str) -> list[PlanItem]:
        for n in names:
            touch(tmp_path / "dl" / n)
        return build_import_plan(tmp_path / "dl", FakeTMDB(), Library(movies, tv), 0, plex_eps=Source())

    yield run
    del FakeTMDB.shows[239770]


def by_code(items: list[PlanItem], code: str) -> PlanItem:
    return next(i for i in items if code in i.source.name)


def choose(items: list[PlanItem], it: PlanItem, ordering: str) -> list[PlanItem]:
    """What the window does with the answer: re-plan the release's files, then look for clashes again."""
    for x in release_files(items, it):
        items[items.index(x)] = x.replan(Override("ordering", 0, ordering=ordering))[0]
        mark_duplicates(items)
    return items


def test_one_choice_renumbers_the_release_and_clears_the_clash(scan):
    items = scan(f"{RELEASE}/Doctor.Who.2023.S02E00.Joy.to.the.World.1080p.BluRay.x264-GRP.mkv",
                 *(f"{RELEASE}/Doctor.Who.2023.S02E0{n}.German.DL.1080p.BluRay.x264-GRP.mkv" for n in (1, 2, 3)))
    joy, first = by_code(items, "S02E00"), by_code(items, "S02E01")
    assert joy.status == first.status == "conflict"  # both would be "Joy to the World"
    assert "Rechtsklick" in first.note
    assert first.plex_setting.label == "TheTVDB (DVD)" and "eingestellt: TheTVDB (DVD)" in first.note

    files = release_files(items, first)
    assert len(files) == 3  # the title in the name already settled the special
    choices = ordering_choices(files)
    assert [(c.labels, c.own) for c in choices] == [
        (["TMDB (Ausstrahlung)", "TheTVDB (Ausstrahlung)"], False),  # same meaning = one choice
        (["TheTVDB (DVD)", "The Movie Database (Blu-ray)"], True)]
    assert [(e.code, e.title, e.new_code) for e in choices[0].examples] == [
        ("S02E01", AIRED[0], "S02E02"), ("S02E02", AIRED[1], "S02E03"), ("S02E03", AIRED[2], "S02E04")]
    assert [e.new_code for e in choices[1].examples] == ["S02E01", "S02E02", "S02E03"]

    choose(items, first, choices[0].ordering)
    names = {i.source.name[16:22]: i.target.name for i in items}
    assert names == {"S02E00": "Doctor Who - S02E01 - Joy to the World.mkv",
                     "S02E01": "Doctor Who - S02E02 - Die Revolution der Roboter.mkv",
                     "S02E02": "Doctor Who - S02E03 - Lux.mkv", "S02E03": "Doctor Who - S02E04 - Ruf der Tiefe.mkv"}
    assert "conflict" not in {i.status for i in items}
    assert "gleichem Ziel" not in "".join(i.note for i in items)
    assert all(by_code(items, f"S02E0{n}").status == "ok" and by_code(items, f"S02E0{n}").selected for n in (1, 2, 3))

    choose(items, by_code(items, "S02E01"), "tvdbDvd")  # and back: the numbers are right as they are
    assert by_code(items, "S02E02").target.name == "Doctor Who - S02E02 - Die Revolution der Roboter.mkv"
    assert by_code(items, "S02E02").status == "ok"


def test_plex_setting_says_where_it_comes_from():
    from shelfsort.look import setting_text
    options = [("tvdbDvd", "TheTVDB (DVD)"), ("tvdbAiring", "TheTVDB (Aired)")]  # Plex's own wording
    own = PlexShow("Doctor Who", "1", "g", "tvdbDvd", Path("x"), "tvdbDvd", options, year=2023).setting()
    assert (own.label, own.default, own.show) == ("TheTVDB (DVD)", False, "Doctor Who (2023)")
    assert setting_text(own) == "TheTVDB (DVD)"
    default = PlexShow("Bluey", "2", "g", "tvdbAiring", Path("x"), None, options).setting()
    assert setting_text(default) == "TheTVDB (Aired) · Standard der Bibliothek"


def test_dialog_says_what_becomes_of_the_number():
    from shelfsort.importer import OrderingExample as Ex
    from shelfsort.ordering_dialog import change
    assert change(Ex("S02E02", "Lux", "S02E03", False)) == "Folge 02 wird <b>Folge 03</b>"
    assert change(Ex("S02E02", "Lux", "S02E02", False)) == "Folge 02 bleibt <b>Folge 02</b>"
    assert change(Ex("S00E04", "Vom Himmel hoch", "S01E04", False)) == "S00E04 wird <b>S01E04</b>"
    assert "bitte prüfen" in change(Ex("S02E09", "", "S02E09", False))


def test_choices_show_what_the_library_already_has(scan, tmp_path):
    touch(tmp_path / "tv" / "Doctor Who {tmdb-239770}" / "Season 02" /
          "Doctor Who - S02E02 - Die Revolution der Roboter.mkv")
    items = scan(f"{RELEASE}/Doctor.Who.2023.S02E02.1080p.BluRay.x264-GRP.mkv",
                 f"{RELEASE}/Doctor.Who.2023.S02E03.1080p.BluRay.x264-GRP.mkv")
    other, own = ordering_choices(release_files(items, items[0]))
    assert own.own and [e.exists for e in own.examples] == [True, False]
    assert [e.exists for e in other.examples] == [False, False]


def test_an_episode_missing_in_plex_is_said_so(scan, monkeypatch):
    monkeypatch.setattr(Source, "__call__", lambda *a, **k: eps(DVD[:4]))  # Plex has no "Glückstag" yet
    items = scan(f"{RELEASE}/Doctor.Who.2023.S02E03.1080p.BluRay.x264-GRP.mkv",
                 f"{RELEASE}/Doctor.Who.2023.S02E04.1080p.BluRay.x264-GRP.mkv")
    aired = next(c for c in ordering_choices(release_files(items, items[0])) if not c.own)
    assert [(e.title, e.new_code) for e in aired.examples] == [("Ruf der Tiefe", "S02E04"), ("Glückstag", "")]


def test_double_episodes_and_unknown_numbers(scan):
    items = scan(f"{RELEASE}/Doctor.Who.2023.S02E01E02.German.1080p.BluRay.x264-GRP.mkv",
                 f"{RELEASE}/Doctor.Who.2023.S02E03.German.1080p.BluRay.x264-GRP.mkv",
                 f"{RELEASE}/Doctor.Who.2023.S02E05.German.1080p.BluRay.x264-GRP.mkv")
    choose(items, by_code(items, "S02E03"), "tvdbAiring")
    assert by_code(items, "S02E01E02").target.name.startswith("Doctor Who - S02E02-E03 - ")
    # aired order has only four episodes: the fifth is asked about, never guessed
    fifth = by_code(items, "S02E05")
    assert fifth.target.name.startswith("Doctor Who - S02E05") and fifth.status != "conflict"


def test_other_releases_and_manual_numbers_are_left_alone(scan):
    other = RELEASE.replace("GRP", "XYZ")
    items = scan(f"{RELEASE}/Doctor.Who.2023.S02E01.1080p.BluRay.x264-GRP.mkv",
                 f"{RELEASE}/Doctor.Who.2023.S02E02.1080p.BluRay.x264-GRP.mkv",
                 f"{other}/Doctor.Who.2023.S02E04.1080p.BluRay.x264-XYZ.mkv")
    i = items.index(by_code(items, "S02E02"))
    items[i] = items[i].replan(Override("show", 239770, season=2, episodes=[5]))[0]  # set by hand
    choose(items, by_code(items, "S02E01"), "tvdbAiring")
    assert by_code(items, "S02E01").target.name == "Doctor Who - S02E02 - Die Revolution der Roboter.mkv"
    assert by_code(items, "S02E02").target.name == "Doctor Who - S02E05 - Glückstag.mkv"
    assert by_code(items, "S02E04").target.name == "Doctor Who - S02E04 - Ruf der Tiefe.mkv"


def test_clash_keeps_what_the_user_ticked(tmp_path):
    def row(name: str, target: str) -> PlanItem:
        it = PlanItem("episode", tmp_path / name, name)
        it.set_video_move(it.source, tmp_path / target)
        return it

    a, b, c = items = finalize([row("a.mkv", "x.mkv"), row("b.mkv", "x.mkv"), row("c.mkv", "y.mkv")])
    assert (a.status, b.status, c.status) == ("conflict", "conflict", "ok") and not a.selected
    c.selected = False  # unticked by the user
    items[1] = b2 = finalize([row("b.mkv", "z.mkv")])[0]
    mark_duplicates(items)
    assert (a.status, a.note, a.selected) == ("ok", "", True) and b2.status == "ok"
    assert not c.selected
    mark_duplicates(items)  # running it again changes nothing
    assert (a.status, a.note) == ("ok", "")
