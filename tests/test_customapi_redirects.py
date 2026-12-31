"""A token goes to the server it was given for and to no other."""

import urllib.parse

import pytest
from http_fake import FakeApi

from helixio_connect import CustomApiError, HttpTransport
from helixio_connect.customapi.conformance import check
from helixio_connect.customapi.transport import _origin

TOKEN = "s3cret-token-value"


class Redirecting(FakeApi):
    """A server whose `/old` paths answer 302 with their path at `target`."""

    target = ""

    def _answer(self, handler):
        if not handler.path.startswith("/old"):
            return super()._answer(handler)
        self.headers.append(dict(handler.headers.items()))
        handler.send_response(302)
        handler.send_header("Location", self.target + handler.path.removeprefix("/old"))
        handler.send_header("Content-Length", "0")
        handler.end_headers()


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setenv("DESK_MD_TOKEN", TOKEN)
    fake = Redirecting().start()
    yield fake
    fake.stop()


def authorizations(fake):
    return [h.get("Authorization") for h in fake.headers]


@pytest.mark.parametrize("wants_token", [False, True])
def test_a_token_is_not_sent_to_the_server_a_redirect_names(desk, api, wants_token):
    api.token = TOKEN if wants_token else None
    desk.target = api.url
    with pytest.raises(CustomApiError, match="redirects to http://127.0.0.1") as caught:
        HttpTransport(f"{desk.url}/old", "DESK_MD_TOKEN").reference(["a"], ["close"])
    assert authorizations(desk) == [f"Bearer {TOKEN}"]
    assert authorizations(api) == [None]
    assert TOKEN not in str(caught.value)


def test_the_conformance_check_keeps_the_token_too(desk, api):
    desk.target = api.url
    checks = check(f"{desk.url}/old", known_id="a", known_field="close", token_env="DESK_MD_TOKEN")
    assert not any(c.passed for c in checks)
    assert api.headers and set(authorizations(api)) == {None}


def test_a_redirect_within_the_server_is_followed_with_the_token(desk):
    desk.token, desk.target = TOKEN, desk.url
    desk.reference[("a", "close")] = 1.5
    transport = HttpTransport(f"{desk.url}/old", "DESK_MD_TOKEN")
    assert [row.value for row in transport.reference(["a"], ["close"])] == [1.5]


def test_a_redirect_without_a_token_is_followed_anywhere(desk, api):
    desk.target = api.url
    api.reference[("a", "close")] = 1.5
    assert [r.value for r in HttpTransport(f"{desk.url}/old").reference(["a"], ["close"])] == [1.5]


def test_a_server_is_its_scheme_host_and_port():
    assert _origin("https://md.example/v1") == _origin("https://MD.example:443/")
    for other in ("http://md.example", "https://md.example:8443", "https://md.example.evil"):
        assert _origin(other) != _origin("https://md.example"), urllib.parse.urlsplit(other)
