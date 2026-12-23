import unittest
from unittest.mock import Mock

from tidal_gramophone import queries, rank
from tidal_pipeline.albums import Candidate
from tidal_pipeline.client import TidalClient
from tidal_pipeline.match import choose_auto_candidate


class GramophoneTests(unittest.TestCase):
    def test_search_uses_filter_and_prefers_still_image(self):
        client = TidalClient("test", "US")
        client._req = Mock()

        def art(key, kind):
            return dict(
                id=key,
                type="artworks",
                attributes=dict(mediaType=kind, files=[dict(href=key, meta=dict(width=320))]),
            )

        album = dict(
            id="1",
            type="albums",
            attributes=dict(title="A", albumType="ALBUM"),
            relationships=dict(coverArt=dict(data=[dict(id="jpg"), dict(id="mp4")])),
        )
        client._req.return_value.json.return_value = dict(
            data=[
                dict(
                    type="searchResults",
                    relationships=dict(albums=dict(data=[dict(type="albums", id="1")])),
                )
            ],
            included=[album, art("jpg", "IMAGE"), art("mp4", "VIDEO")],
        )
        result = client.search_albums("Bach")
        self.assertEqual(client._req.call_args.kwargs["params"]["filter[query]"], "Bach")
        self.assertEqual(result[0].cover_url, "jpg")

    def test_empty_and_malformed_search_responses(self):
        client = TidalClient("test", "US")
        client._req = Mock()
        response = client._req.return_value
        response.json.return_value = {"data": []}
        self.assertEqual(client.search_albums("Bach"), [])
        for payload in (None, {}, {"data": {}}, {"data": [None]}, {"data": [{}]}):
            response.json.return_value = payload
            with self.assertRaisesRegex(ValueError, "TIDAL"):
                client.search_albums("Bach")

    def test_sparse_cache_preserves_identifiable_hits(self):
        row = ["Bach", "Player (Label)", "", ""]
        partial = {"id": "7", "title": "Bach", "release_date": None, "copyright": None, "extra": 1}
        cache = {queries(*row)[0]: [None, {}, partial, {"id": "8"}]}
        self.assertEqual([h["id"] for h in rank(row, cache, 2025)], ["7", "8"])

    def test_full_recording_beats_single_and_old_edition(self):
        row = [
            "Britten Cello Suites",
            "Pieter Wispelwey vc (Evil Penguin)",
            "",
            "https://example.org/britten-cello-suites",
        ]

        def hit(id, kind, year, copyright):
            return dict(
                id=id,
                title=row[0],
                artists=["Pieter Wispelwey"],
                release_date=year,
                copyright=copyright,
                album_type=kind,
            )

        results = [
            hit("1", "SINGLE", "2026", "2026 Evil Penguin"),
            hit("2", "ALBUM", "2002", "2002"),
            hit("3", "ALBUM", "2002", "2026 Evil Penguin"),
        ]
        self.assertEqual(rank(row, {queries(*row)[0]: results}, 2026)[0]["id"], "3")

    def test_title_and_year_alone_need_review(self):
        top = Candidate("1", "Violin Concerto", [], "2026", "", 0.8, {"title": 1.0})
        self.assertIsNone(choose_auto_candidate([top], 0.7, 2026, 0.5)[0])


class RankingRegressionTests(unittest.TestCase):
    def test_lead_credit_requires_one_distinctive_artist(self):
        from tidal_pipeline.gramophone import _artist_score

        self.assertEqual(_artist_score("The Orchestra", ["The Orchestra"]), 0)
        self.assertGreater(
            _artist_score("Alice Jones", ["Alice Jones"]),
            _artist_score("Alice Jones", ["Alice Smith", "Bob Jones"]),
        )

    def test_specific_collection_beats_full_cycle(self):
        from tidal_pipeline.gramophone import _work_score

        title = "Beethoven String Quartets Op 18"
        self.assertGreater(
            _work_score(title, "early quartets", {"early", "quartets"}),
            _work_score(title, "early quartets", {"complete", "quartets"}),
        )
        self.assertGreater(_work_score("Britten Suites", "", {"complete", "britten", "suites"}), 0)

    def test_ep_is_eligible_for_a_whole_concerto(self):
        row = ["Bliss Cello Concerto", "Guy Johnston vc (Onyx)", "", ""]
        hits = [
            dict(
                id=str(i),
                title=name,
                artists=["Guy Johnston"],
                album_type=kind,
                release_date="2025",
                copyright="Onyx",
            )
            for i, (name, kind) in enumerate(
                [("Howells Cello Concerto", "ALBUM"), ("Bliss Cello Concerto", "EP")]
            )
        ]
        self.assertEqual(rank(row, {queries(*row)[0]: hits}, 2025)[0]["id"], "1")

    def test_missing_and_malformed_art(self):
        from tidal_pipeline.client import _thumbnail

        self.assertFalse(
            _thumbnail([None, {"meta": None}, {"meta": {"width": "320"}, "href": "x"}])
        )
        self.assertEqual(TidalClient._album_hit({"id": "1"}, {}).cover_url, "")

    def test_single_survives_cache_round_trip(self):
        from tidal_pipeline.albums import AlbumInput
        from tidal_pipeline.client import CachedSearchBackend
        from tidal_pipeline.match import score_manual_candidate

        data = Candidate(
            "2",
            "Songs",
            ["Singer"],
            "2025",
            "",
            0,
            {},
            queries=["q"],
            album_type="SINGLE",
            cover_url="cover",
        ).to_dict()
        backend = CachedSearchBackend([{"candidates": [Candidate.from_dict(data).to_dict()]}])
        self.assertEqual(backend.search_albums("q")[0].album_type, "SINGLE")
        result = score_manual_candidate(backend, AlbumInput(title="Songs"), "2", None)
        assert result is not None
        self.assertEqual((result.album_type, result.cover_url), ("SINGLE", "cover"))


class ArtworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from tidal_pipeline import covers
        except ModuleNotFoundError as exc:
            if exc.name not in {"PIL", "imagehash", "skimage", "numpy"}:
                raise
            raise unittest.SkipTest(
                "Run with the artwork dependencies in tidal_gramophone.py"
            ) from exc
        cls.covers = covers

    def test_matching_cover_beats_different_art_but_not_with_a_single(self):
        from unittest.mock import patch

        Image = self.covers.Image

        reference = Image.linear_gradient("L").resize((128, 128))
        reference.paste(255, (31, 11, 64, 77))
        other = reference.rotate(90)
        hits = [
            dict(id=str(i), album_type=kind, cover_url=str(i))
            for i, kind in enumerate(["ALBUM", "SINGLE", "ALBUM"])
        ]

        def read(directory, url):
            return other if url == "0" else reference

        with patch.object(self.covers, "read_cover", side_effect=read):
            for method in ["phash", "ssim", "combined"]:
                self.assertEqual(self.covers.rerank("source", hits, None, method)[0], hits[2])
        with patch.object(self.covers, "read_cover", return_value=reference):
            self.assertEqual(self.covers.rerank("source", hits, None), hits)
        with patch.object(self.covers, "read_cover", return_value=None):
            self.assertEqual(self.covers.rerank("source", hits, None), hits)

    def test_borderline_hash_uses_ssim(self):
        from unittest.mock import patch

        import numpy as np

        img = np.zeros((128, 128), dtype=np.uint8)
        with patch.object(self.covers.imagehash, "phash", side_effect=[12, 0, 12, 0]):
            self.assertTrue(self.covers.matches(img, img, "combined"))
            self.assertFalse(self.covers.matches(img, 255 - img, "combined"))

    def test_volume_and_ep_guard(self):
        self.assertFalse(self.covers.eligible({"album_type": "EP"}, "Concerto"))
        self.assertFalse(
            self.covers.eligible(
                {"album_type": "ALBUM", "title": "Sonatas Vol. 2"}, "Sonatas Volume 3"
            )
        )

    def test_blank_placeholder(self):
        from pathlib import Path
        from unittest.mock import patch

        Image = self.covers.Image

        with patch.object(Image, "open", return_value=Image.new("L", (128, 128), 127)):
            self.assertIsNone(self.covers.read_cover(Path("."), "test"))
