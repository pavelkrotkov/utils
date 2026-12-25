"""Exercise TIDAL client behavior without account or network access."""

import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from tidal_pipeline.client import OAuthHandler, TidalClient, get_valid_token, save_tokens
from tidal_pipeline.transport import TIDAL_API_BASE


def response(data=None, status=200, **headers):
    result = Mock(status_code=status, headers=headers)
    result.json.return_value = data
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


def track(tid):
    return {"type": "tracks", "id": tid}


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = TidalClient("token", "US")
        self.session = self.client.session = Mock()

    @patch("tidal_pipeline.transport.time.sleep")
    def test_shared_backoff(self, sleep):
        self.session.request.side_effect = [
            response(status=429, **{"Retry-After": "3"}),
            response(status=503),
            response(status=503),
        ]
        self.assertEqual(self.client._req("GET", "/test").status_code, 503)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [3, 2])

    def test_error_policy_and_country(self):
        self.session.get.return_value = response(status=403)
        params = {"countryCode": "GB"}
        with self.assertRaises(requests.HTTPError):
            self.client._req_v1("/test", params)
        self.assertEqual(self.session.get.call_args.kwargs["params"]["countryCode"], "US")
        self.assertEqual(self.client._req_web_v1("/test", params).status_code, 403)
        self.assertEqual(self.session.get.call_args.kwargs["params"]["countryCode"], "GB")
        self.session.request.return_value = response(status=404)
        self.assertIsNone(self.client.get_album_details("missing"))

    def test_cursor_and_duplicate_tracks(self):
        self.session.request.side_effect = [
            response(
                {
                    "data": [track("1")],
                    "included": [track("1"), track("2")],
                    "links": {"meta": {"nextCursor": "a+b"}},
                }
            ),
            response(
                {
                    "data": [track("3")],
                    "links": {"next": TIDAL_API_BASE + "/albums/a/relationships/items"},
                }
            ),
        ]
        self.assertEqual(self.client.get_album_tracks("a", 3), ["1", "2", "3"])
        self.assertIn("page[cursor]=a%2Bb", self.session.request.call_args.args[1])
        self.session.get.assert_not_called()

    def test_v1_uses_raw_offsets(self):
        self.session.request.return_value = response({"data": [track("3")]})
        self.session.get.side_effect = [
            response({"items": [{"id": 1}, {"id": 1}], "totalNumberOfItems": 3}),
            response({"items": [{"id": 2}]}),
        ]
        self.assertEqual(self.client.get_album_tracks("a", 2), ["1", "2"])
        self.assertEqual(self.session.get.call_args.kwargs["params"]["offset"], "2")

    def test_web_fallback_and_nested_modules(self):
        self.session.request.return_value = response({"data": [track("1")]})
        module = {
            "type": "ALBUM_ITEMS",
            "pagedList": {
                "items": [{"type": "track", "item": {"id": 2}}],
                "dataApiPath": "https://example.org/items?limit=7",
            },
        }
        self.session.get.side_effect = [
            response(status=404),
            response({"rows": [{"modules": [module, module]}]}),
            response({"items": [{"id": 3}, {"type": "video", "id": 4}]}),
        ]
        self.assertEqual(self.client.get_album_tracks("a", 2), ["2", "3"])
        self.assertEqual(self.session.get.call_args.args[0], "https://tidal.com/v1/items")
        self.assertEqual(self.session.get.call_args.kwargs["params"]["limit"], "7")

    def test_playlist_preserves_repeats(self):
        self.session.request.side_effect = [
            response({"data": [track("1"), track("2")], "links": {"next": "?page=2"}}),
            response({"data": [track("1")]}),
            response(
                {
                    "data": [
                        {"id": "1", "relationships": {"albums": {"data": {"id": "a"}}}},
                        {"id": "2", "relationships": {"albums": {"data": [{"id": "b"}]}}},
                    ]
                }
            ),
        ]
        self.assertEqual(
            self.client.get_playlist_track_album_ids("x"), (["1", "2", "1"], ["a", "b", "a"])
        )
        self.assertEqual(self.session.request.call_args.kwargs["params"]["filter[id]"], ["1", "2"])

    def test_write_batches(self):
        self.session.request.return_value = response(status=204)
        self.client.add_tracks_to_playlist("p", ["t"] * 21)
        self.assertEqual(
            [len(c.kwargs["json"]["data"]) for c in self.session.request.call_args_list], [20, 1]
        )
        self.client.add_albums_to_collection("c", ["a", "a"])
        self.assertEqual(len(self.session.request.call_args.kwargs["json"]["data"]), 1)

    @patch("tidal_pipeline.auth.HTTPServer")
    def test_callback_errors_send_complete_headers(self, server):
        handler = OAuthHandler()
        for query in ["?code=code&state=bad", "?state=bad"]:
            with self.assertRaises(RuntimeError):
                handler.wait_for_callback()
            callback = server.call_args.args[1]
            request = Mock()
            request.makefile.return_value = BytesIO(
                f"GET /callback{query} HTTP/1.0\r\n\r\n".encode()
            )
            callback(request, ("127.0.0.1", 80), server)
            wire = b"".join(call.args[0] for call in request.sendall.call_args_list)
            self.assertTrue(wire.startswith(b"HTTP/1.0 400"))
            self.assertIn(b"\r\n\r\n", wire)

    @patch("tidal_pipeline.auth.os.chmod")
    @patch("tidal_pipeline.auth.os.fdopen")
    @patch("tidal_pipeline.auth.os.open", return_value=42)
    @patch("pathlib.Path.mkdir")
    def test_token_permissions_before_write(self, mkdir, create, fdopen, chmod):
        path = Path("unused")
        stream = fdopen.return_value.__enter__.return_value
        chmod.side_effect = lambda *_: stream.write.assert_not_called()
        save_tokens({"access_token": "new"}, path)
        chmod.assert_called_once_with(path, 0o600)
        self.assertEqual(create.call_args.args[2], 0o600)
        self.assertTrue(stream.write.called)

    def test_collection_uses_response_id(self):
        self.session.request.side_effect = [
            response({"data": {"id": "user"}}),
            response({"data": {"id": "collection"}}),
        ]
        self.assertEqual(self.client.get_user_collection_id(), "collection")

    def test_ambiguous_creation_is_never_replayed(self):
        for result, error in [
            (requests.Timeout(), requests.Timeout),
            (response(status=503), requests.HTTPError),
            (response({}, 201), RuntimeError),
        ]:
            with self.subTest(error=error):
                self.session.request.reset_mock()
                self.session.request.side_effect = [result]
                with self.assertRaises(error):
                    self.client.create_playlist("name", "", False)
                self.session.request.assert_called_once()

    def test_create_unsupported_route(self):
        self.session.request.side_effect = [
            response(status=405),
            response(status=201, Location="/playlists/42/?x=1"),
        ]
        self.assertEqual(self.client.create_playlist("name", "", False), "42")

    def test_failed_write_stops_batches(self):
        self.session.request.return_value = response(status=503)
        with self.assertRaises(requests.HTTPError):
            self.client.add_tracks_to_playlist("p", ["t"] * 21)
        self.session.request.assert_called_once()

    def test_relative_api_link(self):
        self.session.request.side_effect = [
            response({"links": {"next": "/v2/my/playlists?page=2"}}),
            response({"data": [{"id": "p"}]}),
        ]
        self.assertEqual(self.client.list_playlists(), [{"id": "p"}])
        self.assertEqual(
            self.session.request.call_args.args[1], TIDAL_API_BASE + "/my/playlists?page=2"
        )

    def test_repeated_v1_page_allows_web_fallback(self):
        self.session.request.return_value = response({})
        page = response({"items": [{"id": 1}]})
        self.session.get.side_effect = [page, page, response({"items": [{"id": 1}, {"id": 2}]})]
        self.assertEqual(self.client.get_album_tracks("a", 2), ["1", "2"])

    @patch("tidal_pipeline.transport.time.time", return_value=0)
    @patch("tidal_pipeline.transport.time.sleep")
    def test_retry_http_date(self, sleep, now):
        self.session.request.side_effect = [
            response(status=429, **{"Retry-After": "Thu, 01 Jan 1970 00:00:03 GMT"}),
            response(),
        ]
        self.client._req("GET", "/test")
        sleep.assert_called_once_with(3)

    @patch("tidal_pipeline.auth.TIDAL_CLIENT_ID", None)
    @patch("tidal_pipeline.auth.load_tokens", return_value={"refresh_token": "old"})
    @patch("tidal_pipeline.auth.requests.post")
    def test_missing_client_id(self, post, load):
        with self.assertRaisesRegex(RuntimeError, "TIDAL_CLIENT_ID"):
            get_valid_token(Path("unused"))
        post.assert_not_called()

    @patch("tidal_pipeline.auth.TIDAL_CLIENT_ID", "client")
    @patch("tidal_pipeline.auth.save_tokens")
    @patch("tidal_pipeline.auth.load_tokens", return_value={"refresh_token": "original"})
    @patch("tidal_pipeline.auth.requests.post")
    def test_refresh_preserves_refresh_token(self, post, load, save):
        post.return_value = response({"access_token": "new", "expires_in": 3600})
        self.assertEqual(get_valid_token(Path("unused")), "new")
        self.assertEqual(save.call_args.args[0]["refresh_token"], "original")
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
