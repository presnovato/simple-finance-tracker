import threading
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from finance_bot.api import server


class AllowAuthenticator:
    def authenticate(self, credential: str) -> dict:
        return {"id": 1}


def _write_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    (assets / "services").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><body>"
        '<script type="module" src="/assets/index-DJwcEAUg.js"></script>'
        "</body></html>",
        encoding="utf-8",
    )
    (assets / "index-DJwcEAUg.js").write_text(
        "console.log('ok');\n" * 64, encoding="utf-8", newline="\n"
    )
    (assets / "services" / "netflix.svg").write_text(
        "<svg></svg>", encoding="utf-8"
    )
    return dist


def _prepare_app(monkeypatch, tmp_path: Path, *, stale: bool = False):
    dist = _write_dist(tmp_path)
    monkeypatch.setattr(server, "TMA_DIST", dist)
    monkeypatch.setattr(server, "_stale_check", None)
    monkeypatch.setattr(
        server.bundle,
        "freshness_notice",
        lambda *_args, **_kwargs: "stale build" if stale else None,
    )
    return server.create_app(authenticator=AllowAuthenticator())


async def test_hashed_assets_are_immutable_and_unhashed_assets_revalidate(
    tmp_path, monkeypatch
):
    app = _prepare_app(monkeypatch, tmp_path)
    async with TestClient(TestServer(app)) as client:
        hashed = await client.get("/assets/index-DJwcEAUg.js")
        assert hashed.status == 200
        assert (
            hashed.headers["Cache-Control"]
            == "public, max-age=31536000, immutable"
        )
        assert "console.log('ok');" in await hashed.text()

        unhashed = await client.get("/assets/services/netflix.svg")
        assert unhashed.status == 200
        assert "immutable" not in unhashed.headers.get("Cache-Control", "")
        assert unhashed.headers["Cache-Control"] == "no-cache"


async def test_static_text_responses_compress_only_when_accepted(
    tmp_path, monkeypatch
):
    app = _prepare_app(monkeypatch, tmp_path)
    async with TestClient(TestServer(app)) as client:
        compressed = await client.get(
            "/assets/index-DJwcEAUg.js",
            headers={"Accept-Encoding": "gzip"},
        )
        assert compressed.status == 200
        assert compressed.headers.get("Content-Encoding") == "gzip"
        assert "Accept-Encoding" in compressed.headers.get("Vary", "")
        assert await compressed.text() == "console.log('ok');\n" * 64

        identity = await client.get(
            "/assets/index-DJwcEAUg.js",
            headers={"Accept-Encoding": "identity"},
        )
        assert identity.status == 200
        assert identity.headers.get("Content-Encoding") is None
        assert await identity.text() == "console.log('ok');\n" * 64

        page = await client.get("/", headers={"Accept-Encoding": "gzip"})
        assert page.status == 200
        assert page.headers.get("Content-Encoding") == "gzip"
        assert "no-store" in page.headers["Cache-Control"]
        assert "Accept-Encoding" in page.headers.get("Vary", "")


async def test_private_api_responses_are_not_cacheable(monkeypatch):
    async def archived(_active):
        return []

    monkeypatch.setattr(
        "finance_bot.database.queries.archived_expense_categories", archived
    )
    authenticated_app = server.create_app(authenticator=AllowAuthenticator())
    async with TestClient(TestServer(authenticated_app)) as client:
        allowed = await client.get("/api/categories")
        assert allowed.status == 200
        assert allowed.headers["Cache-Control"] == "no-store"

        missing = await client.get("/api/not-a-route")
        assert missing.status == 404
        assert missing.headers["Cache-Control"] == "no-store"

    public_app = server.create_app()
    async with TestClient(TestServer(public_app)) as client:
        denied = await client.get("/api/categories")
        assert denied.status == 401
        assert denied.headers["Cache-Control"] == "no-store"


async def test_large_json_is_compressed_without_caching(tmp_path, monkeypatch):
    app = _prepare_app(monkeypatch, tmp_path)
    data = {"items": ["transaction"] * 400}

    async def items(request):
        return server.web.json_response(data)

    app.router.add_get("/api/test-items", items)
    async with TestClient(TestServer(app)) as client:
        for encoding in ("gzip", "identity", "gzip;q=0"):
            response = await client.get(
                "/api/test-items", headers={"Accept-Encoding": encoding}
            )
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers.get("Content-Encoding") == (
                "gzip" if encoding == "gzip" else None
            )
            assert await response.json() == data


async def test_stale_index_reads_file_off_event_loop(tmp_path, monkeypatch):
    app = _prepare_app(monkeypatch, tmp_path, stale=True)
    event_loop_thread = threading.get_ident()
    read_threads = []
    original_read_text = Path.read_text

    def spy_read_text(self, *args, **kwargs):
        if self.name == "index.html":
            read_threads.append(threading.get_ident())
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/")
        assert response.status == 200
        assert response.headers["Cache-Control"] == (
            "no-cache, no-store, must-revalidate"
        )
        body = await response.text()
        assert 'id="stale-bundle"' in body
        assert server._STALE_BANNER_TEXT in body
    assert read_threads
    assert all(thread_id != event_loop_thread for thread_id in read_threads)


async def test_fresh_index_checks_file_off_event_loop(tmp_path, monkeypatch):
    app = _prepare_app(monkeypatch, tmp_path)
    event_loop_thread = threading.get_ident()
    stat_threads = []
    original_is_file = Path.is_file

    def spy_is_file(self):
        if self.name == "index.html":
            stat_threads.append(threading.get_ident())
        return original_is_file(self)

    monkeypatch.setattr(Path, "is_file", spy_is_file)
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/")
        assert response.status == 200
        assert "no-store" in response.headers["Cache-Control"]
        assert 'id="stale-bundle"' not in await response.text()
    assert stat_threads
    assert all(thread_id != event_loop_thread for thread_id in stat_threads)
