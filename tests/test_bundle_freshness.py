import json

import pytest

from finance_bot.services import bundle


def test_committed_bundle_meta_matches_current_sources():
    meta = bundle.read_build_meta()

    assert meta is not None, "tma/dist/build-meta.json отсутствует"
    assert meta["source_hash"] == bundle.source_hash(bundle.TMA_DIR)
    assert meta.get("built_at")


def test_bundle_files_cover_sources_and_configs():
    files = bundle.bundle_files(bundle.TMA_DIR)

    assert "src/main.tsx" in files
    assert "index.html" in files
    assert "vite.config.ts" in files
    assert "package-lock.json" in files
    assert files == sorted(files)


def test_source_hash_changes_when_a_source_byte_changes(tmp_path):
    tma = tmp_path / "tma"
    (tma / "src").mkdir(parents=True)
    (tma / "src" / "a.ts").write_text("export const a = 1\n", encoding="utf-8")
    (tma / "index.html").write_text("<html></html>\n", encoding="utf-8")

    first = bundle.source_hash(tma)
    (tma / "src" / "a.ts").write_text("export const a = 2\n", encoding="utf-8")

    assert bundle.source_hash(tma) != first


def test_source_hash_ignores_line_endings(tmp_path):
    tma = tmp_path / "tma"
    (tma / "src").mkdir(parents=True)
    (tma / "src" / "a.ts").write_bytes(b"line1\nline2\n")
    unix = bundle.source_hash(tma)

    (tma / "src" / "a.ts").write_bytes(b"line1\r\nline2\r\n")

    assert bundle.source_hash(tma) == unix


def test_is_bundle_fresh_detects_missing_and_stale_meta(tmp_path):
    tma = tmp_path / "tma"
    (tma / "src").mkdir(parents=True)
    (tma / "src" / "a.ts").write_text("export const a = 1\n", encoding="utf-8")
    (tma / "dist").mkdir()

    assert bundle.is_bundle_fresh(tma) is False

    meta_path = tma / "dist" / "build-meta.json"
    meta_path.write_text(
        json.dumps({"source_hash": "deadbeef", "built_at": "2026-01-01"}),
        encoding="utf-8",
    )
    assert bundle.is_bundle_fresh(tma) is False

    meta_path.write_text(
        json.dumps(
            {
                "source_hash": bundle.source_hash(tma),
                "built_at": "2026-01-01",
            }
        ),
        encoding="utf-8",
    )
    assert bundle.is_bundle_fresh(tma) is True


def _tma_with_source(tmp_path):
    tma = tmp_path / "tma"
    (tma / "src").mkdir(parents=True)
    (tma / "src" / "a.ts").write_text("export const a = 1\n", encoding="utf-8")
    return tma


def test_freshness_notice_is_silent_for_a_fresh_bundle(tmp_path):
    tma = _tma_with_source(tmp_path)
    (tma / "dist").mkdir()
    (tma / "dist" / "build-meta.json").write_text(
        json.dumps({
            "source_hash": bundle.source_hash(tma),
            "built_at": "2026-01-02T03:04:05.000Z",
        }),
        encoding="utf-8",
    )

    assert bundle.freshness_notice(tma) is None


def test_freshness_notice_names_the_stale_build_date(tmp_path):
    tma = _tma_with_source(tmp_path)
    (tma / "dist").mkdir()
    (tma / "dist" / "build-meta.json").write_text(
        json.dumps({
            "source_hash": "deadbeef",
            "built_at": "2026-01-02T03:04:05.000Z",
        }),
        encoding="utf-8",
    )

    notice = bundle.freshness_notice(tma)

    assert notice is not None
    assert "устаревшей сборки" in notice
    assert "02.01.2026" in notice
    assert "npm run build" in notice


def test_freshness_notice_explains_a_missing_build(tmp_path):
    notice = bundle.freshness_notice(_tma_with_source(tmp_path))

    assert notice is not None
    assert "не собрано" in notice
    assert "npm run build" in notice


async def test_stale_bundle_notice_is_shown_inside_the_tma_index(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from finance_bot.api import server

    if not (server.TMA_DIST / "index.html").exists():
        pytest.skip("бандл TMA не собран")
    app = server.create_app(authenticator=lambda _: True)
    async with TestClient(TestServer(app)) as client:
        monkeypatch.setattr(
            server.bundle, "freshness_notice", lambda *_a, **_k: None
        )
        monkeypatch.setattr(server, "_stale_check", None)
        fresh = await client.get("/")
        assert fresh.status == 200
        assert "stale-bundle" not in await fresh.text()
        assert "no-store" in fresh.headers["Cache-Control"]

        monkeypatch.setattr(
            server.bundle,
            "freshness_notice",
            lambda *_a, **_k: "⚠️ Мини-приложение открывается из устаревшей сборки",
        )
        monkeypatch.setattr(server, "_stale_check", None)
        stale = await client.get("/")
        assert stale.status == 200
        assert "no-store" in stale.headers["Cache-Control"]
        body = await stale.text()
        assert 'id="stale-bundle"' in body
        assert "устаревшая сборка" in body
        assert server._STALE_BANNER_TEXT in body
