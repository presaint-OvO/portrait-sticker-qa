"""Run with python -m unittest discover -s tests -p test_pages_ui.py.

Browser tests use pip install playwright and either a system Edge or
playwright install chromium. Fixtures and downloads stay in temporary folders.
"""
import csv
import functools
import http.server
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def png(width=2082, height=2282):
    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data
                + struct.pack(">I", zlib.crc32(name + data)))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    body = (b"\0" + b"\xff" * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b"")


def fixture(root):
    from pipeline.build_pages import build_pages
    (root / "sheets").mkdir()
    (root / "sheets" / "one.png").write_bytes(png())
    rows = [dict(id=key, sheet="sheets/one.png", sheet_png="sheets/one.png",
                 author='林, "A"', license="CC BY 2.0",
                 original_url="https://example.com/photo", category="woman")
            for key in ("p0101", "p0003", "p0001")]
    build_pages(root, rows)
    return rows


class BuildTest(unittest.TestCase):
    def test_progressive_ranges_and_csv_template(self):
        self.assertTrue((ROOT / "pipeline" / "build_pages.py").is_file(), "page builder is missing")
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)
            fixture(dest)
            for number, size in [(1, 30), (2, 15), (10, 0)]:
                directory = dest / f"task{number:02d}"
                self.assertTrue((directory / "index.html").is_file())
                with (directory / "manifest.csv").open(encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual(len(rows), size)
                self.assertTrue(all(row["verdict"] == "" for row in rows))
                if rows:
                    self.assertEqual((rows[0]["emotion"], rows[-1]["emotion"]), ("happy", "frightened"))


class QuietServer(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("install playwright to run UI checks")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.rows = fixture(cls.root)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietServer, directory=cls.root))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.play = sync_playwright().start()
        edge = Path(os.environ.get("PROGRAMFILES(X86)", ".")) / "Microsoft/Edge/Application/msedge.exe"
        cls.browser = cls.play.chromium.launch(executable_path=str(edge) if edge.is_file() else None)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.play.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.tmp.cleanup()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 850})
        self.page = self.context.new_page()
        self.page.set_default_timeout(3000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def check_task(self, base):
        p = self.page
        p.goto(base + "/task01/index.html")
        self.assertEqual(p.locator(".hotspot").count(), 15)
        self.assertEqual(p.locator("#emotion").inner_text(), "开心")
        for width, height in [(1280, 850), (375, 740)]:
            p.set_viewport_size(dict(width=width, height=height))
            sheet = p.locator("#sheet").bounding_box()
            decisions = [button.bounding_box() for button in p.locator("[data-verdict]").all()]
            self.assertTrue(all(button["y"] >= sheet["y"] + sheet["height"] for button in decisions))
            self.assertTrue(all(abs(button["y"] - decisions[0]["y"]) <= 1 for button in decisions))
            ratio = sheet["width"] / 2082
            for i in (1, 6, 15):
                x = sheet["x"] + (8 + (i % 4) * 518 + 250) * ratio
                y = sheet["y"] + (8 + (i // 4) * 568 + 530) * ratio
                cell = p.locator(".hotspot").nth(i-1)
                self.assertEqual(p.evaluate("([x,y])=>document.elementFromPoint(x,y)?.dataset.emotion", [x,y]), cell.get_attribute("data-emotion"))
                p.mouse.click(x, y)
                self.assertEqual(cell.get_attribute("aria-pressed"), "true")
                dot = cell.locator(".dot").bounding_box()
                self.assertGreaterEqual(dot["x"], sheet["x"] + (8 + (i%4)*518) * ratio - 1)
                self.assertLess(dot["x"], sheet["x"] + (8 + (i%4)*518) * ratio + 20)
            p.mouse.click(sheet["x"] + 100*ratio, sheet["y"] + 120*ratio)
            self.assertEqual(p.locator("#emotion").inner_text(), "害怕")
        p.locator('[data-emotion="happy"]').click()
        p.keyboard.press("1")
        self.assertEqual(p.locator("#emotion").inner_text(), "哭泣")
        p.reload()
        p.locator('[data-emotion="happy"]').click()
        self.assertIn("通过", p.locator("#verdict").inner_text())
        p.locator('[data-verdict="unsure"]').click()
        p.locator('[data-emotion="happy"]').click()
        self.assertIn("待定", p.locator("#verdict").inner_text())
        p.locator('[data-emotion="crying"]').click()
        for _ in range(14):
            p.keyboard.press("3")
        self.assertEqual(p.locator("#sample").input_value(), "p0003")
        p.locator("#previous").click()
        self.assertEqual(p.locator("#sample").input_value(), "p0001")
        p.locator("#sample").select_option("p0003")
        self.assertEqual(p.locator("#credit").inner_text().count('林, "A"'), 1)
        self.assertEqual(p.locator("#credit a").get_attribute("href"), "https://example.com/photo")
        p.locator("#overview").click()
        self.assertIn("15 / 45", p.locator("#total").inner_text())
        p.locator('[data-task="2"]').click()
        p.wait_for_selector("#sheet")
        self.assertEqual(p.locator("#sample").input_value(), "p0101")
        p.keyboard.press("2")
        with p.expect_download() as download:
            p.locator("#export-all").click()
        with download.value.path().open(encoding="utf-8-sig", newline="") as f:
            exported = list(csv.DictReader(f))
        self.assertEqual(len(exported), 45)
        labels = {(r["id"],r["emotion"]):r["verdict"] for r in exported}
        self.assertEqual(labels["p0001","happy"], "unsure")
        self.assertEqual(labels["p0001","crying"], "failed")
        self.assertEqual(labels["p0101","happy"], "unsure")
        p.locator("#import").set_input_files(dict(name="labels.csv", mimeType="text/csv", buffer=(
            '\ufeffid,emotion,verdict,note\r\np0101,happy,pass,"A,\r\n""B"""\r\n'
            'p0003,angry,failed,ok\r\np0999,happy,pass,z\r\np0101,crying,typo,z\r\np0101,happy,,z\r\n'
        ).encode()))
        p.wait_for_function("document.querySelector('#notice').textContent.includes('2 项')")
        with p.expect_download() as current:
            p.locator("#export-task").click()
        with current.value.path().open(encoding="utf-8-sig", newline="") as f:
            subset = list(csv.DictReader(f))
        self.assertEqual(len(subset),15)
        self.assertEqual(subset[0]["verdict"],"pass")
        self.assertEqual(subset[1]["verdict"],"")

    def test_hosted(self):
        self.check_task(f"http://127.0.0.1:{self.server.server_port}")

    def test_file(self):
        self.check_task(self.root.as_uri())

    def test_scoped_import_rebuild_back_and_license_link(self):
        from pipeline.build_pages import build_pages
        p = self.page
        # Separate output for a simulated rolling release.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rows = fixture(root)
            rows[-1]["license"] = "https://creativecommons.org/licenses/by/2.0/"
            build_pages(root, rows)
            p.goto((root / "task01" / "index.html").as_uri())
            p.locator('[data-verdict="pass"]').click()
            p.locator("#back").click()
            self.assertEqual(p.locator("#emotion").inner_text(), "开心")
            self.assertEqual(p.locator("#verdict").inner_text(), "通过")
            p.locator("#import-task").set_input_files(dict(name="group.csv", mimeType="text/csv", buffer=(
                "verdict,emotion,id\nfailed,crying,p0001\npass,happy,p0101\n"
            ).encode()))
            p.wait_for_function("document.querySelector('#notice').textContent.includes('已导入 1 项')")
            p.locator("#import").set_input_files(dict(name="bad.csv", mimeType="text/csv", buffer=(
                'id,emotion,verdict\np0001,happy,failed\np0001,angry,"unsure'
            ).encode()))
            p.wait_for_function("document.querySelector('#notice').textContent.includes('导入失败')")
            newer = dict(rows[-1], id="p0002")
            build_pages(root, [*rows, newer])
            p.reload()
            self.assertEqual(p.locator("#sample option").all_text_contents(), ["p0001", "p0002", "p0003"])
            self.assertEqual(p.locator("#verdict").inner_text(), "通过")
            self.assertEqual(p.get_by_role("link", name="CC BY 2.0").get_attribute("href"), rows[-1]["license"])
            p.locator('[data-emotion="crying"]').click()
            self.assertEqual(p.locator("#verdict").inner_text(), "失败")
            p.goto((root / "task02" / "index.html").as_uri())
            self.assertEqual(p.locator("#verdict").inner_text(), "未判定")
