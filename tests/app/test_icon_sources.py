import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from threading import Event
from unittest.mock import Mock, patch

from dockmoid_app import icon_sources as icons


class IconSourcesTests(unittest.TestCase):
    def test_sources_and_provenance(self):
        self.assertEqual(icons.SOURCES, (
            "theSVG", "selfh.st", "Dashboard Icons", "Lobe Icons",
            "Brands Logo", "Detain SVG Logos", "SVGL",
        ))
        icon = icons.Icon("theSVG", "Docker", "https://thesvg.org/icons/docker/default.svg")
        self.assertEqual(icon.license, "")
        with self.assertRaises(FrozenInstanceError):
            icon.source = "SVGL"

    def setUp(self):
        self.connection = self.start_patch(patch("http.client.HTTPSConnection"))
        self.http = self.connection.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = None
        self.start_patch(patch.dict(icons._cache, clear=True))

    def start_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def catalog(self, data):
        self.response.read.return_value = json.dumps(data).encode()

    def test_seven_catalogs(self):
        raw = "https://raw.githubusercontent.com/"
        lobe = "https://unpkg.com/@lobehub/icons-static-svg@1.107.0"
        brands = "https://cdn.jsdelivr.net/npm/brands-logo@1.0.3"
        cases = [
            ([{"title": "Docker", "slug": "docker", "license": "CC0-1.0",
               "variants": {"default": "/icons/docker/default.svg"}}],
             "docker", "Docker", "https://thesvg.org/icons/docker/default.svg", "CC0-1.0"),
            ([{"Name": "Docker", "Reference": "docker", "SVG": "Yes", "PNG": "Yes"}],
             "docker", "Docker", raw + "selfhst/icons/main/svg/docker.svg", ""),
            ({"png": ["docker.png"], "svg": ["docker.svg"]},
             "docker", "docker", raw + "homarr-labs/dashboard-icons/main/svg/docker.svg", ""),
            ({"files": [{"path": "/icons/openai.svg"}]},
             "openai", "openai", lobe + "/icons/openai.svg", ""),
            ({"logos": [{"n": "github"}]},
             "github", "github", brands + "/logos/github.svg", ""),
            ({"apple-11": {"name": "Apple", "tags": ["fruit"], "logo": "https://evil.invalid"}},
             "fruit", "Apple", raw + "detain/svg-logos/HEAD/svg/a/apple-11.svg", ""),
            ([{"title": "Devin", "category": ["AI"], "route": {
                "light": "https://svgl.app/library/devin.svg", "dark": "https://svgl.app/library/d.svg"}}],
             "ai", "Devin", "https://svgl.app/library/devin.svg", ""),
        ]
        for source, case in zip(icons.SOURCES, cases, strict=True):
            data, query, name, url, license_name = case
            self.catalog(data)
            self.assertEqual(icons.search(source, query), [icons.Icon(source, name, url, license_name)])
        self.assertEqual(self.http.request.call_args.kwargs["headers"]["User-Agent"], "Mozilla/5.0")

    def test_rank_before_limit_and_reuse_catalog(self):
        self.catalog({"svg": ["my-docker.svg", "docker-ui.svg", "docker.svg"],
                      "webp": ["extra.webp"], "png": ["extra.png", "only.png"]})
        source = "Dashboard Icons"
        self.assertEqual([i.name for i in icons.search(source, " DOCKER ", 2)], ["docker", "docker-ui"])
        self.assertEqual(icons.search(source, "absent"), [])
        self.assertTrue(icons.search(source, "extra")[0].url.endswith("/webp/extra.webp"))
        self.assertTrue(icons.search(source, "only")[0].url.endswith("/png/only.png"))
        self.assertEqual(icons.search(source, "", 0), [])
        self.http.request.assert_called_once()

    def test_invalid_catalogs_raise_and_can_be_retried(self):
        for source in icons.SOURCES:
            for data in (None, [], {}, [{"name": "bad"}], {"svg": "bad.svg"}):
                self.catalog(data)
                with self.assertRaises(ValueError):
                    icons.search(source, "x")
        self.catalog([{"Name": "Test", "Reference": "alias", "WebP": "Yes", "PNG": "Yes"}])
        self.assertTrue(icons.search("selfh.st", "alias")[0].url.endswith("/webp/alias.webp"))

    def test_catalog_cannot_select_remote_asset(self):
        self.catalog([{"title": "Fake", "route": "https://evil.invalid/library/fake.svg"},
                      {"title": "Real", "route": "https://svgl.app/library/real.svg"}])
        self.assertEqual([i.name for i in icons.search("SVGL", "")], ["Real"])
        with self.assertRaises(ValueError):
            icons.search("unknown", "x")

    def devin(self, url="https://svgl.app/library/devin.svg"):
        return icons.Icon("SVGL", "Devin", url)

    def test_rejects_forged_assets_before_get(self):
        for url in (
            "http://svgl.app/library/devin.svg", "https://svgl.app@evil.invalid/library/d.svg",
            "https://svgl.app/library/../d.svg", "https://svgl.app/library/%2fd.svg",
            "https://svgl.app/library/d.svg?x", "https://thesvg.org/icons/docker/default.svg",
        ):
            with self.assertRaises(ValueError):
                icons.fetch_icon(self.devin(url))
        self.connection.assert_not_called()

    def test_get_never_follows_redirects(self):
        self.response.status = 302
        self.response.getheader.return_value = "https://evil.invalid/"
        with self.assertRaises(OSError):
            icons.fetch_icon(self.devin())
        self.http.request.assert_called_once()
        self.assertEqual(self.http.request.call_args.args, ("GET", "/library/devin.svg"))
        self.assertGreater(self.connection.call_args.kwargs["timeout"], 0)

    def test_svg_references_and_invalid_documents(self):
        for data in (
            b"", b"<html/>", b"<svg>", b"<!DOCTYPE svg><svg/>",
            b"<?xml-stylesheet href=\"evil.css\"?><svg/>",
            b"<svg><image href=\"https://evil.invalid\"/></svg>",
            b"<svg xmlns:x=\"http://www.w3.org/1999/xlink\"><use x:href=\"//evil.invalid\"/></svg>",
            b"<svg><path fill=\"url(&#47;/evil.invalid)\"/></svg>",
            b"<svg><style>@import url(//evil.invalid)</style></svg>",
            b"<svg><set attributeName=\"href\" to=\"//evil.invalid\"/></svg>",
            b"<svg xml:base=\"https://evil.invalid\"><use href=\"#x\"/></svg>",
            b"<svg><style>path{background:image-set(\"https://evil.invalid\" 1x)}</style></svg>",
            b"<svg onload=\"alert(1)\"/>",
        ):
            self.response.read.return_value = data
            with self.subTest(data=data), self.assertRaises(ValueError):
                icons.fetch_icon(self.devin())
        svg = b"<svg><path fill=\"url(#a)\"/><use href=\"#x\"/></svg>"
        self.response.read.return_value = svg
        self.assertEqual(icons.fetch_icon(self.devin()), svg)

    def test_size_limit_with_and_without_length_header(self):
        maximum = 5 * 1024 * 1024
        self.response.getheader.return_value = str(maximum + 1)
        with self.assertRaises(ValueError):
            icons.fetch_icon(self.devin())
        self.response.read.assert_not_called()
        self.response.getheader.return_value = None
        for size in (maximum - 1, maximum, maximum + 1):
            data = b"<svg/>".ljust(size)
            self.response.read.side_effect = lambda count: data[:count]
            if size > maximum:
                with self.assertRaises(ValueError):
                    icons.fetch_icon(self.devin())
            else:
                self.assertEqual(icons.fetch_icon(self.devin()), data)

    def test_raster_fallback_requires_matching_format(self):
        for fmt in ("png", "webp"):
            url = f"https://raw.githubusercontent.com/selfhst/icons/main/{fmt}/test.{fmt}"
            self.response.read.return_value = b"<svg/>"
            with self.assertRaises(ValueError):
                icons.fetch_icon(icons.Icon("selfh.st", "Test", url))

    def test_blocked_detain_download_does_not_block_another_source(self):
        started, release = Event(), Event()

        def download(host, timeout):
            if host == "raw.githubusercontent.com":
                started.set()
                if not release.wait(5):
                    raise TimeoutError
                data = {"apple-11": {"name": "Apple", "tags": ["fruit"]}}
            else:
                data = {"logos": [{"n": "github"}]}
            connection = Mock()
            response = connection.getresponse.return_value
            response.status = 200
            response.getheader.return_value = None
            response.read.return_value = json.dumps(data).encode()
            return connection

        self.connection.side_effect = download
        with ThreadPoolExecutor(3) as pool:
            first = pool.submit(icons.search, "Detain SVG Logos", "fruit")
            try:
                self.assertTrue(started.wait(2))
                second = pool.submit(icons.search, "Detain SVG Logos", "apple-11")
                other = pool.submit(icons.search, "Brands Logo", "github")
                self.assertEqual(other.result(timeout=2)[0].name, "github")
            finally:
                release.set()
            self.assertEqual(first.result()[0].name, "Apple")
            self.assertEqual(second.result(), first.result())
        self.assertEqual(self.connection.call_count, 2)

    def test_catalog_refresh_after_one_hour(self):
        with patch.object(icons, "monotonic", return_value=0) as clock:
            self.catalog({"logos": [{"n": "github"}]})
            self.assertEqual(icons.search("Brands Logo", "")[0].name, "github")
            self.catalog({"logos": [{"n": "gitlab"}]})
            clock.return_value = 3599
            self.assertEqual(icons.search("Brands Logo", "")[0].name, "github")
            clock.return_value = 3600
            self.assertEqual(icons.search("Brands Logo", "")[0].name, "gitlab")

    def test_catalog_request_failure_is_not_a_miss(self):
        self.response.status = 503
        with self.assertRaises(OSError):
            icons.search("theSVG", "docker")
        self.response.status = 200
        self.response.read.return_value = b"not json"
        with self.assertRaises(ValueError):
            icons.search("theSVG", "docker")

    def test_default_result_limit(self):
        self.catalog({"logos": [{"n": f"logo-{i}"} for i in range(61)]})
        self.assertEqual(len(icons.search("Brands Logo", "logo")), 60)
        self.assertEqual(len(icons.search("Brands Logo", "logo", 61)), 61)
