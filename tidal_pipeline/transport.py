"""Session defaults, retries and TIDAL pagination."""

import os
import time
import urllib.parse

import requests

from tidal_pipeline.auth import REQUEST_TIMEOUT_SECONDS

TIDAL_API_BASE = "https://openapi.tidal.com/v2"
TIDAL_API_V1_BASE = "https://api.tidal.com/v1"
TIDAL_WEB_V1_BASE = "https://tidal.com/v1"

TIDAL_WEB_TOKEN = os.environ.get("TIDAL_WEB_TOKEN")
TIDAL_WEB_COOKIES = os.environ.get("TIDAL_WEB_COOKIES")
TIDAL_WEB_LOCALE = os.environ.get("TIDAL_WEB_LOCALE", "en_US")
TIDAL_WEB_DEVICE_TYPE = os.environ.get("TIDAL_WEB_DEVICE_TYPE", "BROWSER")
TIDAL_WEB_USER_AGENT = os.environ.get("TIDAL_WEB_USER_AGENT")


class TidalTransport:
    def __init__(self, token: str, country_code: str) -> None:
        self.token = token
        self.country_code = country_code
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.api+json",
                "Content-Type": "application/vnd.api+json",
            }
        )

    def _send(self, send, *args, retry, web=False, **kwargs):
        if retry < 0:
            raise ValueError("retry must be nonnegative")
        for attempt in range(retry + 1):
            response = send(*args, timeout=REQUEST_TIMEOUT_SECONDS, **kwargs)
            delay = retry_delay(response)
            if delay is None:
                # The web fallback and missing resources are handled by callers.
                if not web and response.status_code >= 400 and response.status_code != 404:
                    response.raise_for_status()
                break
            if attempt < retry:
                time.sleep(delay * (attempt + 1))
        return response

    def _req(self, method, path, params=None, json_data=None, retry=2):
        query = {**(params or {}), "countryCode": self.country_code}
        return self._send(
            self.session.request,
            method,
            TIDAL_API_BASE + path,
            params=query,
            json=json_data,
            retry=retry,
        )

    def _req_v1(self, path, params=None, retry=2):
        query = {**(params or {}), "countryCode": self.country_code}
        return self._send(
            self.session.get,
            TIDAL_API_V1_BASE + path,
            params=query,
            headers={"Accept": "application/json"},
            retry=retry,
        )

    def _req_web_v1(self, path, params=None, retry=2):
        query = {
            "countryCode": self.country_code,
            "locale": TIDAL_WEB_LOCALE,
            "deviceType": TIDAL_WEB_DEVICE_TYPE,
            **(params or {}),
        }
        token = TIDAL_WEB_TOKEN or self.token
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        if TIDAL_WEB_COOKIES:
            headers["Cookie"] = TIDAL_WEB_COOKIES
        if TIDAL_WEB_USER_AGENT:
            headers["User-Agent"] = TIDAL_WEB_USER_AGENT

        return self._send(
            self.session.get,
            TIDAL_WEB_V1_BASE + path,
            params=query,
            headers=headers,
            retry=retry,
            web=True,
        )

    def _pages(self, base, params=None):
        """Follow V2 next links or cursors once per page, always on the configured API host."""
        path = base
        seen = set()
        while path and path not in seen:
            seen.add(path)
            resp = self._req("GET", path, params=params)
            if resp.status_code != 200:
                return
            data = resp.json()
            yield data
            path = next_page(base, data.get("links") or {})


def retry_delay(response):
    if response.status_code == 429:
        value = response.headers.get("Retry-After", "1")
        return int(value) if str(value).isdecimal() else 1
    if 500 <= response.status_code < 600:
        return 1
    return None


def next_page(base, links):
    link = links.get("next")
    if link:
        path = link.removeprefix(TIDAL_API_BASE)
        if path.startswith("?"):
            return base.split("?")[0] + path
        return "/" + path.lstrip("/")
    cursor = (links.get("meta") or {}).get("nextCursor")
    if cursor:
        return (
            base
            + ("&" if "?" in base else "?")
            + "page[cursor]="
            + urllib.parse.quote(str(cursor), safe="")
        )
    return None
