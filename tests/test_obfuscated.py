"""Obfuscated release files ("tvs-mr-selfridge-…-301.mkv"): the release folder says what they are."""
from pathlib import Path

from test_core import FakeTMDB, touch

from shelfsort.importer import build_import_plan
from shelfsort.library import Library
from shelfsort.parse import parse_release
from shelfsort.plex_sync import PlexEpisode

PACK = "Mr.Selfridge.S03.German.DD51.Dubbed.DL.1080p.iTunesHD.AVC-TVS"


def test_episode_folder_names_the_file():
    p = parse_release(Path("dl") / PACK / "Mr.Selfridge.S03E01.Folge.1.German.DD51.Dubbed.DL.1080p.iTunesHD.AVC-TVS"
                      / "tvs-mr-selfridge-dd51-ded-dl-18p-ithd-avc-301.mkv")
    assert (p.kind, p.title, p.season, p.episodes) == ("episode", "Mr Selfridge", 3, [1])
    assert "tvs-mr-selfridge" in p.titles()


def test_season_folder_and_episode_code():
    p = parse_release(Path("dl") / PACK / "tvs-mr-selfridge-dd51-ded-dl-18p-ithd-avc-308-rp.mkv")
    assert (p.kind, p.season, p.episodes) == ("episode", 3, [8])
    p = parse_release(Path("dl") / PACK / "tvs-mr-selfridge-h264-x265.mkv")  # no code: asked, never guessed
    assert (p.kind, p.season, p.episodes) == ("episode", 3, [])
    p = parse_release(Path("dl") / "Arrival.2016.1080p.BluRay.x264-DEMO" / "arrival.mkv")
    assert p.kind == "movie"  # a movie folder stays a movie


def test_episode_plex_knows_without_a_title_is_fine(tmp_path):
    FakeTMDB.shows[46643] = {"id": 46643, "name": "Mr Selfridge", "original_name": "Mr Selfridge",
                             "first_air_date": "2013-01-06"}
    tv, movies = tmp_path / "tv", tmp_path / "movies"
    tv.mkdir()
    movies.mkdir()
    dl = tmp_path / "dl"
    f = touch(dl / PACK / "Mr.Selfridge.S03E01.Folge.1.German.DD51.Dubbed.DL.1080p.iTunesHD.AVC-TVS"
              / "tvs-mr-selfridge-dd51-ded-dl-18p-ithd-avc-301.mkv")
    plex = [PlexEpisode(3, 1, "Folge 21", alt_titles=["Episode 1"])]
    items = {i.source: i for i in build_import_plan(dl, FakeTMDB(), Library(movies, tv), 0,
                                                    plex_eps=lambda *a, **k: plex)}
    it = items[f]
    assert it.target == tv / "Mr Selfridge {tmdb-46643}" / "Season 03" / "Mr Selfridge - S03E01.mkv"
    assert it.status == "ok" and "ohne Titel" in it.note


def test_match_taken_over_keeps_each_files_episode(tmp_path):
    """The match dialog's season reaches files that know nothing but their "-302" code."""
    from shelfsort.plan import Override
    FakeTMDB.shows[46643] = {"id": 46643, "name": "Mr Selfridge", "original_name": "Mr Selfridge",
                             "first_air_date": "2013-01-06"}
    tv, movies = tmp_path / "tv", tmp_path / "movies"
    tv.mkdir()
    movies.mkdir()
    dl = tmp_path / "dl"
    f = touch(dl / "tvs-mr-selfridge-dd51-ded-dl-18p-ithd-avc-302.mkv")
    it = build_import_plan(dl, FakeTMDB(), Library(movies, tv), 0)[0]
    assert it.kind == "movie" and it.match is None
    it = it.replan(Override("show", 46643, season=3))[0]
    assert it.target == tv / "Mr Selfridge {tmdb-46643}" / "Season 03" / "Mr Selfridge - S03E02.mkv"
    assert it.source == f
