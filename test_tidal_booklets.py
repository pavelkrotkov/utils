import unittest
from unittest.mock import Mock, patch

from tidal_booklets import candidates, has_booklet, lookup, sources
from tidal_gramophone import queries, rank, report
from tidal_pipeline.booklet_pdf import evidence
from tidal_pipeline.client import AlbumHit, TidalClient


class PublisherTests(unittest.TestCase):
    @patch("tidal_pipeline.booklet_sources.links")
    def test_release_page_failure(self, links):
        import requests

        from tidal_pipeline.booklet_sources import documents

        links.side_effect = [["bad", "good"], requests.HTTPError("503"), ["good.pdf"]]
        errors = []
        self.assertEqual(
            list(documents("https://www.eclassical.com/en/search/123", {}, errors)), ["good.pdf"]
        )
        self.assertEqual(errors, ["bad: 503"])

    @patch("tidal_pipeline.booklet_media.requests.get")
    def test_bad_media_response(self, get):
        get.return_value.json.return_value = {"error": "missing"}
        result = candidates({"catalog": "PTC5187129", "title": "Music"})
        self.assertEqual(result["candidates"], [])
        self.assertIn("publisher records", result["errors"][0])

    @patch("tidal_booklets.documents", return_value=["programme", "wrong", "right"])
    @patch("tidal_pipeline.booklet_pdf.requests.get")
    def test_actual_pdf_priority(self, get, documents):
        from unittest.mock import MagicMock

        import pymupdf

        def response(text):
            with pymupdf.open() as doc:
                for _ in range(3):
                    doc.new_page().insert_text((72, 72), text)
                resp = MagicMock()
                resp.__enter__.return_value.iter_content.return_value = [doc.tobytes()]
                return resp

        get.side_effect = [
            response("Season 2024-2025 Concerto No. 3"),
            response("Concerto No. 1"),
            response("Concerto No. 3"),
        ]
        result = candidates({"title": "Concerto No. 3", "catalog": "LIN/CKD792"})
        self.assertEqual([r["url"] for r in result["candidates"]], ["right", "wrong", "programme"])

    def test_offline_identity(self):
        source = {"url": "https://example.org/test", "kind": "pdf", "barcode": "123456789012"}
        row = {"title": "Music", "review": "review", "barcode": "123456789013"}
        self.assertIsNone(lookup(row, {"review": source}, True)["source"])
        self.assertFalse(has_booklet(dict(source, url=" ")))
        with self.assertRaises(ValueError):
            lookup(dict(row, ids="12"), {}, True)
        with self.assertRaises(ValueError):
            lookup(dict(row, ids=["1", "2"]), {"1": dict(source, parts="12"), "2": source}, True)

    def test_cd_only(self):
        self.assertTrue(
            any(
                "ECM/booklet-00028948782291.pdf" in url
                for url in sources({"cd_barcode": "00028948782307"})
            )
        )

    def test_programme_and_release_warnings(self):
        from tidal_pipeline.booklet_media import document_warning

        self.assertEqual(document_warning("LA PASAJERA TEMPORADA 2023-2024"), "season_programme")
        self.assertEqual(document_warning("Friday 7:30 PM Auditorium presents"), "event_programme")
        self.assertEqual(
            document_warning("JACK Quartet Releases First-Ever Recording"), "press_release"
        )
        self.assertIsNone(document_warning("Vivaldi: The Four Seasons 2023–2024"))

    @patch("tidal_pipeline.supraphon.requests.get")
    def test_original_cd_offer(self, get):
        from tidal_pipeline.supraphon import single_track_offers

        search = (
            '<a href="/album/ad"></a><div class="albumlist"><a href="/album/test?f=1"></a></div>'
        )
        profile = "<title>Quartets</title> Katalogové číslo: SU 4368-2 Digitální booklet zakoupenu minimálně jednu skladbu z tohoto alba"
        original = profile + " Booklet původního CD ke stažení v PDF"
        for html, expected in [(profile, 0), (original, 1), (original.replace("4368", "4369"), 0)]:
            get.side_effect = [Mock(content=search), Mock(content=html)]
            self.assertEqual(len(list(single_track_offers("0099925436827"))), expected)

        get.side_effect = [Mock(content=search), Mock(content=original.replace("4368-2", "4374-0"))]
        self.assertEqual(len(list(single_track_offers("0099925437404"))), 1)

    @patch("tidal_pipeline.booklet_media.requests.get")
    def test_nmc_recovers_after_bad_product(self, get):
        import requests

        product = {"handle": "test", "title": "Album"}
        variants = [
            {"sku": "NMCD288"},
            dict(id=1, sku="NMCD288_PDF", title="PDF booklet", price=0, available=True),
        ]
        search = Mock()
        search.json.return_value = {
            "resources": {"results": {"products": [{"handle": "unavailable"}, product]}}
        }
        good = Mock()
        good.json.return_value = {"variants": variants}
        get.side_effect = [search, requests.HTTPError("503"), good]
        result = candidates({"title": "Album", "catalog": "NMCD288"})
        self.assertEqual(len(result["free_checkout"]), 1)
        self.assertIn("503", result["errors"][0])

    def test_zero_barcode(self):
        from tidal_pipeline.releases import exact_editions, load_barcodes

        self.assertEqual(exact_editions([{"id": "2", "barcode": "0"}], "000000000000"), {})
        with self.assertRaises(ValueError):
            load_barcodes(Mock(read_text=Mock(return_value='{"review":"000000000000"}')))

    @patch("tidal_booklets.sources", return_value=[])
    @patch("tidal_booklets.single_track_offers", return_value=[])
    def test_single_supraphon_search(self, offers, _sources):
        candidates(
            {"title": "Quartets", "barcode": "00099925436827", "cd_barcode": "0099925436827"}
        )
        offers.assert_called_once_with("0099925436827", [])

    def test_duplicate_pdf_sku(self):
        from tidal_pipeline.booklet_media import nmc_matches

        pdf = dict(id=7, sku="NMCD291_PDF", title="PDF booklet", price=0, available=True)
        self.assertEqual(list(nmc_matches([{"sku": "NMCD287"}, pdf], "NMCD291")), [])
        self.assertEqual(list(nmc_matches([{"sku": "NMCD291"}, pdf], "NMCD291")), [pdf])

    def test_ecm_editions(self):
        from tidal_pipeline.booklet_sources import nearby_editions

        self.assertIn("ECM/00028948782291", list(nearby_editions("00028948782307")))
        self.assertIn("ECM/00028948788798", list(nearby_editions("00028948788804")))

    @patch("tidal_pipeline.booklet_media.requests.get")
    def test_checkout_requires_exact_free_booklet(self, get):
        product = {"handle": "pocket-universe", "title": "Pocket Universe"}
        good = dict(id=42, sku="NMCD288_PDF", title="Booklet PDF", price=0, available=True)
        variants = [
            {"sku": "NMCD288"},
            good,
            dict(good, price=100),
            dict(good, available=False),
            dict(good, sku="NMCD289_PDF"),
            dict(good, title="FLAC"),
        ]
        get.return_value.json.side_effect = [
            {"resources": {"results": {"products": [product]}}},
            {"variants": variants},
        ]
        result = candidates({"title": "Pocket Universe", "catalog": "NMCD288"})
        self.assertEqual(result["candidates"], [])
        self.assertEqual(
            [v["url"] for v in result["free_checkout"]],
            ["https://www.nmcrec.co.uk/products/pocket-universe?variant=42"],
        )


class CoverageTests(unittest.TestCase):
    def test_digital_sources(self):
        for kind in ("purchase", "publisher", "pdf", "reader"):
            self.assertTrue(has_booklet({"kind": kind, "url": "https://example.org"}))
        for source in (None, {"kind": "radio"}, {"kind": "excerpt"}, {"kind": "commentary"}):
            self.assertFalse(has_booklet(source))
        self.assertTrue(
            has_booklet(
                {
                    "kind": "commentary",
                    "url": "https://example.org/essay",
                    "booklet_listing": {"url": "https://example.org"},
                }
            )
        )


class ReleaseTests(unittest.TestCase):
    def test_barcode_round_trip(self):
        hit = TidalClient._album_hit({"id": "5", "attributes": {"barcodeId": "0012345678901"}}, {})
        self.assertEqual(AlbumHit.from_dict(vars(hit)).barcode, "0012345678901")

    def test_split_release(self):
        row = ["The Four Seasons", "", "", "review"]
        hits = [
            dict(id=str(i), title=f"The Four Seasons: {i}", artists=[a], album_type="EP")
            for i, a in enumerate(["A", "A", "B"])
        ]
        self.assertEqual(report(1, row, hits)["possible_split_release"], hits[:2])
        self.assertNotIn("possible_split_release", report(1, row, hits[1:]))

    def test_unrelated_collection(self):
        row = ["Bennett Piano Concertos", "", "", ""]
        self.assertEqual(
            report(1, row, [{"title": "British Piano Concertos"}])["review_flags"], ["check_work"]
        )
        row[0] = "Rachmaninov Piano Concerto"
        self.assertEqual(
            report(1, row, [{"title": "Rachmaninoff Piano Concerto"}])["review_flags"], []
        )

    def test_nearby_editions(self):
        from tidal_pipeline.booklet_sources import nearby_editions

        self.assertEqual(
            list(nearby_editions("028948693207")),
            [
                "DGG/00028948693207",
                "DGG/00028948693191",
                "DGG/00028948693184",
                "DGG/00028948693177",
            ],
        )
        for invalid in ("00028948693208", "00028948720668", "", None):
            self.assertFalse(list(nearby_editions(invalid)))
        urls = list(sources({"barcode": "00028948693207", "catalog": "DGG/00028948693177"}))
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(urls[0].endswith("booklet-00028948693177.pdf"))

    def test_padded_barcode(self):
        urls = list(sources({"barcode": "00028948686926", "cd_barcode": "028948686926"}))
        self.assertEqual(sum(url.endswith(".pdf") for url in urls), 4)
        urls = [url for url in urls if url.startswith("https://www.eclassical.com/en/search/")]
        self.assertEqual(
            [url.split("/")[-1] for url in urls],
            ["00028948686926", "0028948686926", "028948686926"],
        )
        self.assertEqual(len(list(sources({"barcode": "12345678901234"}))), 1)

    @patch("tidal_pipeline.booklet_sources.requests.get")
    def test_skip_label_index(self, get):
        from tidal_pipeline.booklet_sources import matching_pages

        get.return_value.content = (
            b'<a href="/eclassical/labels/">All</a><a href="/eclassical/labels/test/one">Album</a>'
        )
        pages = matching_pages("https://www.eclassical.com/en/search/123456789012", {})
        self.assertEqual(list(pages), ["https://www.eclassical.com/eclassical/labels/test/one"])

    def test_source_validation(self):
        self.assertEqual(list(sources({"catalog": "../x", "barcode": "123"})), [])
        row = {"barcode": "691062079228", "catalog": "LIN/CKD792"}
        urls = list(sources(row))
        self.assertEqual(len(urls), 3)
        self.assertTrue(urls[0].endswith("LIN/booklet-CKD792.pdf"))
        self.assertTrue(urls[2].endswith("0691062079228"))

    @patch("tidal_booklets.documents", return_value=["broken", "good", "good"])
    @patch("tidal_booklets.inspect_pdf")
    def test_bad_attachment_does_not_hide_another(self, inspect, documents):
        row = {"title": "Brahms", "artists": ["András Schiff"], "catalog": "ECM/123"}
        words = evidence(row, "Brahms Andras Schiff")
        match = dict(url="good", pages=8, **words)
        inspect.side_effect = [ValueError("HTML"), match]
        result = candidates(row)
        self.assertEqual(result["candidates"], [match])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("andras", words["credit_words"])

    def test_exact_edition_precedes_fuzzy_but_missing_barcode_falls_back(self):
        row = ["Work", "Performer (Label)", "", ""]
        cache = {
            queries(*row)[0]: [{"id": "1", "title": "Work"}],
            "barcode:0123456789012": [{"id": "2", "barcode": "123456789012"}],
        }
        self.assertEqual(rank(row, cache, 2025, barcode="0123456789012")[0]["id"], "2")
        self.assertEqual(rank(row, cache, 2025, barcode="123456789012")[0]["id"], "2")
        self.assertEqual(rank(row, cache, 2025, barcode="1123456789012")[0]["id"], "1")

    @patch.object(TidalClient, "_req")
    def test_barcode_lookup_rejects_wrong_edition(self, request):
        request.return_value.json.return_value = {
            "data": [{"type": "albums", "id": "99", "attributes": {"barcodeId": "123456789012"}}]
        }
        client = TidalClient("test", "US")
        self.assertEqual(client.albums_by_barcode("123456789013"), [])
        self.assertEqual(client.albums_by_barcode("0123456789012")[0].id, "99")

    @patch.object(TidalClient, "_req")
    def test_barcode_details_and_malformed_data(self, request):
        client = TidalClient("test", "US")
        for data in ({}, {"data": [{}]}, {"data": [], "included": [None]}):
            request.return_value.json.return_value = data
            with self.assertRaises(ValueError):
                client.albums_by_barcode("123456789012")
        request.return_value.json.return_value = {
            "data": {"type": "albums", "id": "99", "attributes": {"barcodeId": "123456789012"}}
        }
        detail = client.get_album_details("99")
        assert detail is not None
        self.assertEqual(detail.barcode, "123456789012")

    def test_legacy_cache_does_not_erase_verified_edition(self):
        row = ["Work", "Performer (Label)", "", "review"]
        first, last = queries(*row)[0], queries(*row)[-1]
        cache = {
            first: [{"id": "2", "barcode": "123456789012"}],
            last: [{"id": "2"}, {"id": "1", "title": "Work"}],
        }
        self.assertEqual([c["id"] for c in rank(row, cache, 2025, barcode="123456789012")], ["2"])

    def test_reviewed_source_checks_the_whole_set(self):
        source = {"url": "https://example.org/book.pdf", "barcode": "123456789012"}
        row = {"title": "Four seasons", "ids": ["1", "2"]}
        self.assertIsNone(lookup(row, {"1": source}, True)["source"])
        index = {"1": source, "2": source}
        self.assertEqual(lookup(row, index, True)["source"], source)
        self.assertIsNone(lookup(dict(row, barcode="123456789013"), index, True)["source"])
        with self.assertRaises(ValueError):
            lookup(dict(row, candidates=[]), index, True)

    def test_missing_ep_rejects_shared_booklet(self):
        source = {"url": "booklet", "parts": ["1", "2"]}
        index = {"1": source, "2": source}
        for ids in (["1"], ["1", "1"], ["1", "2", "2"]):
            self.assertIsNone(lookup({"title": "Seasons", "ids": ids}, index, True)["source"])
        self.assertEqual(
            lookup({"title": "Seasons", "ids": ["2", "1"]}, index, True)["source"], source
        )

    def test_plural_opus_parts(self):
        row = ["Quartets Op. 18 Nos. 1 & 2", "", "", ""]
        other = "Quartets Op. 18 Nos. 3 & 4"
        self.assertEqual(report(1, row, [{"title": other}])["review_flags"], ["check_number"])
        self.assertTrue(evidence({"title": row[0]}, other)["check_number"])
        self.assertFalse(evidence({"title": row[0]}, "Op. 18 Nos. 1–3")["check_number"])
        self.assertFalse(evidence({"title": row[0]}, "Op. 18 No. 1, Op. 18 No. 2")["check_number"])

    def test_numbered_sets(self):
        from tidal_pipeline.releases import number_conflict

        target = "Sterndale Bennett Piano Concertos Nos 4 & 6"
        self.assertFalse(
            number_conflict("Beethoven Piano Trios Nos 5 & 6", "Trios Op. 70 No. 1, Op. 70 No. 2")
        )
        self.assertTrue(number_conflict(target, "Sterndale Bennett: Piano Concertos Nos. 1-3"))
        self.assertFalse(number_conflict(target, "Piano Concertos Nos. 3, 4 and 6"))
        self.assertTrue(number_conflict(target, "Concertos Nos. 2 & 4"))
        self.assertFalse(
            number_conflict("Sonatas Nos 3, 5 & 9", 'Sonatas Nos. 5 "Spring", 9 "Kreutzer" & 3')
        )
        self.assertTrue(number_conflict("Op. 51 No. 1", "Op. 51 No. 2"))
        self.assertFalse(number_conflict("Sonata No. 32", "Sonatas Nos. 28-32"))
        self.assertFalse(number_conflict("Sonata No. 30", "Piano Sonatas Nos 28–32"))
        self.assertFalse(number_conflict("Quartets Nos. 1 & 2", "Volume 3"))

    def test_concerto_number_is_distinct_from_series_volume(self):
        row = ["Beethoven Piano Concerto No 4", "", "", ""]
        wrong = {"title": "Beethoven Vol. 4: Concerto No. 3"}
        self.assertEqual(report(1, row, [wrong])["review_flags"], ["check_number"])
        self.assertFalse(evidence({"title": row[0]}, "Beethoven Vol. 5")["check_number"])

    @patch("tidal_pipeline.booklet_media.requests.get")
    def test_catalogue_filters_media(self, get):
        from tidal_booklets import documents
        from tidal_pipeline.booklet_media import media_source

        root = "https://www.pentatonemusic.com/wp-content/uploads/2025/"
        expected = root + "PTC5187129-digital-booklet.pdf"
        urls = [
            expected,
            root + "PTC5187129-backcover.pdf",
            root + "PTC51871290-booklet.pdf",
            "https://example.org/PTC5187129-booklet.pdf",
        ]
        get.return_value.json.return_value = [{"source_url": u} for u in urls]
        self.assertEqual(list(documents(media_source("PEN/PTC5187129"))), [expected])
        self.assertIsNone(media_source("other/../../"))

    def test_artist_search_checks_label_and_work(self):
        from tidal_pipeline.booklet_media import work_pages

        row = {"title": "Martucci. Canteloube Diptyque", "label_slug": "onyx"}
        right = "https://www.eclassical.com/eclassical/labels/onyx-classics-1/martucci-canteloube"
        pages = [
            right,
            right.replace("onyx", "other"),
            right.replace("martucci-canteloube", "rossini"),
        ]
        self.assertEqual(work_pages(row, pages), [right])

    @patch("tidal_booklets.candidates", return_value={"candidates": []})
    def test_refresh_preserves_indirect_source_and_skips_pdf(self, search):
        row = {"title": "Bennett", "review": "url", "id": None}
        store = {"url": "https://store.example", "kind": "purchase"}
        result = lookup(row, {"url": store}, False, find_pdfs=True)
        self.assertEqual(result["source"], store)
        self.assertEqual(result["candidates"], [])
        lookup(row, {"url": dict(store, kind="pdf")}, False, find_pdfs=True)
        search.assert_called_once_with(row)
        self.assertIsNone(lookup(dict(row, id="7", ids=[]), {"url": store}, True)["source"])
