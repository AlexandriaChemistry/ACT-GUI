#
# This source file is part of the Alexandria Chemistry Toolkit.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
"""!
@file
@brief Tests of the server of the website.

The database of these tests is next to the directories whose files
visitors can fetch, as it was for the website in PHP, and it has a value
of a source that the website does not show: no address may give either.
"""
import asyncio
import os
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from act_gui.site.app import CONTENT_SECURITY_POLICY, OLD_ADDRESSES, create_site_app
from act_gui.site.database import PAGE_SIZE, SUGGESTIONS, DatabaseError
from act_gui.site.settings import SiteSettings
from tests.site_fixture import ALKANES, HIDDEN_VALUE, SECRET_VALUE, build_site

try:
    import matplotlib  # noqa: F401  pylint: disable=unused-import
    HAVE_MATPLOTLIB = True
except ImportError:  # pragma: no cover
    HAVE_MATPLOTLIB = False

## How a database file starts
SQLITE = b"SQLite format 3"
## The pages of the website
PAGES = ("/", "/compounds", "/compounds?q=ethanol", "/compounds?phase=liquid&class=alcohol",
         "/compound/ethanol-trans", "/compound/acetate", "/compound/strange", "/search",
         "/search?phase=liquid&min_1=700&max_1=800", "/search?phase=gas", "/properties",
         "/forcefields", "/about", "/about/people", "/about/faq", "/about/news")
## A link to a page of the website
LINK = re.compile(r'(?:href|src)="(/[^"#]*)')


def raw_get(app, path, query=b""):
    """!
    @brief Ask the application for an address as it is, without the
    tidying of a client: with .. and everything.
    @param app   The application.
    @param path  The path of the address.
    @param query The part behind the question mark.
    @return The status and the content of the answer.
    """
    answer = {"status": 0, "body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            answer["status"] = message["status"]
        elif message["type"] == "http.response.body":
            answer["body"] += message.get("body", b"")

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query,
             "root_path": "", "headers": [(b"host", b"testserver")],
             "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    asyncio.run(app(scope, receive, send))
    return answer["status"], answer["body"]


class SiteTestCase(unittest.TestCase):
    """!
    @brief A small website in a temporary directory.
    """

    ## Changes to the settings in a test class
    extra = {}

    def setUp(self):
        """!
        @brief Write the files and make the application.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = build_site(self.root)
        self.settings = self.make_settings(**self.extra)
        self.app = create_site_app(self.settings)
        self.client = TestClient(self.app, follow_redirects=False)

    def make_settings(self, **changes):
        """!
        @brief The settings of the small website.
        @param changes What is different.
        @return The settings.
        """
        values = {"database": self.paths["database"], "compounds_dirs": [self.paths["compounds"]],
                  "content_dir": self.paths["content"], "files_dir": self.paths["files"],
                  "spectrum_dir": self.paths["spectra"], "requests_per_minute": 100000,
                  "plots_per_minute": 100000, "hosts": ["testserver"]}
        values.update(changes)
        return SiteSettings(**values)


class PagesTest(SiteTestCase):
    """!
    @brief The pages and what is on them.
    """

    def test_every_page_is_answered_with_the_security_headers(self):
        """!
        @brief The pages are HTML that loads nothing from elsewhere and
        has no script or style of its own.
        """
        for address in PAGES:
            response = self.client.get(address)
            self.assertEqual(200, response.status_code, address)
            self.assertTrue(response.headers["content-type"].startswith("text/html"), address)
            self.assertEqual(CONTENT_SECURITY_POLICY, response.headers["content-security-policy"])
            self.assertEqual("nosniff", response.headers["x-content-type-options"])
            self.assertEqual("DENY", response.headers["x-frame-options"])
            self.assertEqual("no-referrer", response.headers["referrer-policy"])
            text = response.text
            self.assertTrue(text.startswith("<!DOCTYPE html>"), address)
            self.assertNotIn("style=", text, address)
            self.assertNotIn("<style", text, address)
            self.assertNotIn("onclick", text, address)
            for script in re.findall(r"<script[^>]*>", text):
                self.assertIn('src="/static/', script, address)
            for outside in re.findall(r'(?:src|action)="(https?:[^"]*)', text):
                self.fail("%s loads or posts to %s" % (address, outside))
            self.assertNotIn("facebook", text.lower(), address)
            self.assertEqual(200, self.client.head(address).status_code, address)
        self.assertNotIn("'unsafe-inline'", CONTENT_SECURITY_POLICY)
        self.assertIn("form-action 'self'", CONTENT_SECURITY_POLICY)

    def test_the_links_of_the_pages_lead_somewhere(self):
        """!
        @brief Every link on a page to the website itself is answered.
        """
        seen, todo = set(), ["/"]
        while todo and len(seen) < 300:
            address = todo.pop()
            if address in seen:
                continue
            seen.add(address)
            response = self.client.get(address)
            self.assertIn(response.status_code, (200, 301), address)
            if response.headers.get("content-type", "").startswith("text/html"):
                for link in LINK.findall(response.text):
                    link = link.replace("&amp;", "&")
                    if link not in seen and not link.startswith("/correlation"):
                        todo.append(link)
        self.assertIn("/compound/ethanol-trans", seen)
        self.assertIn("/static/css/site.css", seen)
        self.assertIn("/ff/GAFF.zip", seen)
        self.assertGreater(len(seen), 80)

    def test_home(self):
        """!
        @brief The size of the database and the last three news items.
        """
        text = self.client.get("/").text
        self.assertIn(">%d<" % (ALKANES + 6), text)
        self.assertIn("News 1", text)
        self.assertIn("News 3", text)
        self.assertNotIn("News 4", text)
        self.assertIn("Enthalpy of formation", text)
        # The text page introduction, if there is one, says what the website is
        self.assertNotIn("What this is", text)
        (self.paths["content"] / "pages" / "introduction.html").write_text(
            "<!-- title: What this is -->\n<p>Molecules in a computer{{ref:Lide2009a}}.</p>\n")
        text = self.client.get("/").text
        self.assertIn("<h2>What this is</h2>", text)
        self.assertIn("Molecules in a computer", text)
        self.assertIn("CRC Handbook", text)

    def test_the_list_of_compounds_comes_a_page_at_a_time(self):
        """!
        @brief Whatever the address says, a page has PAGE_SIZE compounds.
        """
        rows = re.compile(r'<a href="/compound/[^"/]+"')
        for address in ("/compounds", "/compounds?page=1", "/compounds?limit=100000",
                        "/compounds?size=5000&per_page=5000&rows=5000&all=1",
                        "/compounds?class=alkane&page=0", "/compounds?q=alkane"):
            response = self.client.get(address)
            self.assertEqual(200, response.status_code, address)
            self.assertEqual(PAGE_SIZE, len(rows.findall(response.text)), address)
        last = self.client.get("/compounds?page=2").text
        self.assertEqual(ALKANES + 6 - 2 * PAGE_SIZE, len(rows.findall(last)))
        self.assertEqual(0, len(rows.findall(self.client.get("/compounds?page=3").text)))
        for address in ("/compounds?page=-1", "/compounds?page=1e3", "/compounds?page=99999999999",
                        "/compounds?q=e", "/compounds?phase=plasma", "/compounds?kind=odd",
                        "/compounds?class=secret_class", "/compounds?sort=molid%3Bdrop"):
            self.assertEqual(400, self.client.get(address).status_code, address)
        found = self.client.get("/compounds?q=wood+spirit").text
        self.assertEqual(['<a href="/compound/methanol"'], rows.findall(found))

    def test_a_compound(self):
        """!
        @brief The page of a compound: what it is, its values, its references.
        """
        text = self.client.get("/compound/ethanol-trans").text
        for wanted in ("C<sub>2</sub>H<sub>6</sub>O", "64-17-5", "ethyl alcohol",
                       "LFQSCWFLJHTTHZ-UHFFFAOYSA-N", "Enthalpy of formation", "\u2212234.8",
                       "785.1", "Older value, superseded.", "10.1038/sdata.2018.62",
                       "/compound/ethanol-trans/structure", "/compound/ethanol-trans/spectrum",
                       "CGenFF", "GAFF", "Rotatable bonds"):
            self.assertIn(wanted, text, wanted)
        self.assertNotIn("nan", re.sub(r"<[^>]*>", " ", text).lower().split())
        # A compound without values, structure or spectrum
        acetate = self.client.get("/compound/acetate")
        self.assertEqual(200, acetate.status_code)
        self.assertNotIn("/compound/acetate/structure", acetate.text)
        self.assertNotIn("/compound/acetate/spectrum", acetate.text)
        for address in ("/compound/nothing", "/compound/ethanol", "/compound/ethanol-trans.sdf",
                        "/compound/%2e%2e", "/compound/x'%20or%20'1'='1", "/compound/" + "x" * 500):
            self.assertEqual(404, self.client.get(address).status_code, address)

    def test_structure_and_spectrum(self):
        """!
        @brief The structure of a compound of the database, and nothing else.
        """
        response = self.client.get("/compound/ethanol-trans/structure")
        self.assertEqual(200, response.status_code)
        self.assertIn("V2000", response.text)
        self.assertEqual("chemical/x-mdl-sdfile", response.headers["content-type"].split(";")[0])
        self.assertEqual(200, self.client.get("/compound/ethanol-trans/spectrum").status_code)
        self.assertEqual(404, self.client.get("/compound/benzene/structure").status_code)
        self.assertEqual(404, self.client.get("/compound/methanol/spectrum").status_code)
        # A file in the directory that is no compound of the database is not given
        (self.paths["compounds"] / "other.sdf").write_text("secret")
        self.assertEqual(404, self.client.get("/compound/other/structure").status_code)
        (self.paths["spectra"] / "secret.txt.png").write_text("secret")
        for name in ("..%2Fwww%2FAlexandriaDB.dat", "%2e%2e%2f%2e%2e%2fwww%2fAlexandriaDB",
                     "..", "ethanol-trans%00", "secret.txt%00"):
            for kind in ("structure", "spectrum"):
                status = self.client.get("/compound/%s/%s" % (name, kind)).status_code
                self.assertEqual(404, status, name)

    def test_names_from_the_database_cannot_run_as_script(self):
        """!
        @brief Text of the database and of the visitor is shown as text.
        """
        text = self.client.get("/compound/strange").text
        self.assertNotIn("<script>alert", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertIn("1-<i>tert</i>-butyl", text)
        listed = self.client.get("/compounds?kind=inorganic").text
        self.assertNotIn("<script>alert", listed)
        for address in ("/compounds?q=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/compounds?q=%22%3E%3Cimg+src%3Dx+onerror%3Dalert(2)%3E",
                        "/compounds?formula=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/compounds?class=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/compounds?phase=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/search?phase=liquid&min_1=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/search?phase=liquid&class=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/correlation?class=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/correlation?tmin=%3Cscript%3Ealert(2)%3C/script%3E",
                        "/about/%3Cscript%3Ealert(2)%3C%2Fscript%3E",
                        "/compound/%3Cscript%3Ealert(2)%3C%2Fscript%3E"):
            response = self.client.get(address)
            self.assertNotIn("<script>alert(2)", response.text, address)
            self.assertNotIn("<img src=x", response.text, address)
        suggestions = self.client.get("/api/suggest?q=script").json()
        self.assertEqual("1-tert-butyl alert(1)", suggestions[0]["name"])
        # The paper with markup in its title
        self.assertNotIn("<b>bold</b>", self.client.get("/compound/ethanol-trans").text)

    def test_completion_of_the_search_box(self):
        """!
        @brief A few names, nothing else of the compounds.
        """
        answer = self.client.get("/api/suggest?q=ethan").json()
        self.assertEqual([{"name": "ethanol", "formula": "C2H6O", "address": "/compound/ethanol-trans"},
                          {"name": "methanol", "formula": "CH4O", "address": "/compound/methanol"}],
                         answer)
        self.assertEqual(SUGGESTIONS, len(self.client.get("/api/suggest?q=alkane").json()))
        for text in ("", "e", "x" * 5000, "%25%25", "' or 1=1 --"):
            self.assertEqual([], self.client.get("/api/suggest", params={"q": text}).json())

    def test_search_by_measured_values(self):
        """!
        @brief Names of the compounds within the ranges, not the values.
        """
        rows = re.compile(r'<a href="/compound/([^"/]+)"')
        found = self.client.get("/search?phase=liquid&min_1=700&max_1=800")
        self.assertEqual(["ethanol-trans", "methanol"], rows.findall(found.text))
        self.assertNotIn("786.5", found.text)
        with_comma = self.client.get("/search?phase=liquid&min_1=786,0&max_1=790&class=alcohol")
        self.assertEqual(["methanol"], rows.findall(with_comma.text))
        self.assertEqual([], rows.findall(self.client.get("/search?phase=liquid").text))
        for address in ("/search?phase=liquid&min_1=abc", "/search?phase=liquid&min_1=nan",
                        "/search?phase=liquid&max_1=inf", "/search?phase=liquid&class=secret_class",
                        "/search?phase=liquid&min_1=1&page=x"):
            self.assertEqual(400, self.client.get(address).status_code, address)
        self.assertEqual(404, self.client.get("/search?phase=plasma").status_code)

    def test_text_pages(self):
        """!
        @brief The text of the website comes from the content directory,
        with the papers numbered from the database.
        """
        text = self.client.get("/forcefields").text
        self.assertIn("Force field packages", text)
        self.assertIn("10.1021/ct200731v", text)
        self.assertNotIn("{{ref:", text)
        # The same paper has the same number
        self.assertEqual(2, text.count(">1</a>"))
        self.assertEqual(1, text.count(">2</a>"))
        about = self.client.get("/about").text
        self.assertIn('href="/about/people"', about)
        self.assertIn('href="/about/faq"', about)
        self.assertNotIn("missing", about)
        self.assertNotIn("Not-A-Page", about)
        self.assertIn("Somebody.", self.client.get("/about/people").text)
        news = self.client.get("/about/news").text
        self.assertIn("News 5", news)
        for address in ("/about/missing", "/about/Not-A-Page", "/about/site.json",
                        "/about/%2e%2e%2fnews", "/about/people.html", "/about/x/y"):
            self.assertEqual(404, self.client.get(address).status_code, address)
        for address in ("/about/..", "/about/../site.json", "/about/../../www/AlexandriaDB.dat"):
            self.assertEqual(404, raw_get(self.app, address)[0], address)

    def test_old_addresses(self):
        """!
        @brief The addresses of the website in PHP lead to the new pages.
        """
        for old, new in OLD_ADDRESSES.items():
            response = self.client.get("/" + old)
            self.assertEqual(301, response.status_code, old)
            self.assertEqual(new, response.headers["location"])
        response = self.client.get("/molecule.php?filename=ethanol-trans.sdf")
        self.assertEqual((301, "/compound/ethanol-trans"),
                         (response.status_code, response.headers["location"]))
        for wrong in ("", "?filename=", "?filename=..%2F..%2Fetc%2Fpasswd",
                      "?filename=//evil.example/x", "?filename=https:%2F%2Fevil.example"):
            response = self.client.get("/molecule.php" + wrong)
            self.assertEqual((301, "/compounds"),
                             (response.status_code, response.headers["location"]), wrong)
        self.assertEqual(404, self.client.get("/admin.php").status_code)
        self.assertEqual(404, self.client.get("/get_search.php").status_code)

    def test_robots(self):
        """!
        @brief Programs are asked to go slowly and to leave the tools alone.
        """
        text = self.client.get("/robots.txt").text
        self.assertIn("Crawl-delay", text)
        self.assertIn("Disallow: /correlation", text)

    def test_a_site_with_a_database_only(self):
        """!
        @brief Without text, files, structures and spectra the pages of
        the database work.
        """
        app = create_site_app(SiteSettings(database=self.paths["database"], hosts=["testserver"]))
        client = TestClient(app, follow_redirects=False)
        for address in ("/", "/compounds", "/compound/ethanol-trans", "/search", "/properties",
                        "/about"):
            self.assertEqual(200, client.get(address).status_code, address)
        for address in ("/forcefields", "/about/people", "/about/news", "/ff/GAFF.zip",
                        "/compound/ethanol-trans/structure", "/compound/ethanol-trans/spectrum"):
            self.assertEqual(404, client.get(address).status_code, address)


class NothingElseTest(SiteTestCase):
    """!
    @brief What cannot be had from the website.
    """

    def test_only_reading(self):
        """!
        @brief Every address of the website is for GET and HEAD only.
        """
        for route in self.app.routes:
            methods = getattr(route, "methods", None)
            if methods is not None:
                self.assertLessEqual(set(methods), {"GET", "HEAD"}, route.path)
        for address in ("/", "/compounds", "/compound/ethanol-trans", "/api/suggest", "/search",
                        "/correlation", "/correlation/points", "/correlation/point?i=0",
                        "/ff/GAFF.zip"):
            for method in ("post", "put", "delete", "patch"):
                status = getattr(self.client, method)(address).status_code
                self.assertIn(status, (404, 405), "%s %s" % (method, address))

    def test_none_of_the_desktop_program(self):
        """!
        @brief No calculations, uploads, files, clusters or settings.
        """
        for address in ("/api/tasks", "/tasks", "/api/jobs", "/api/jobs/1", "/api/session",
                        "/api/uploads", "/api/files", "/api/settings", "/api/clusters",
                        "/api/library", "/api/generator", "/api/molprop", "/api/forcefields",
                        "/api/preferences", "/api/shutdown", "/api/compounds", "/api/values",
                        "/api/pairs", "/api/correlation", "/api", "/docs", "/redoc",
                        "/openapi.json", "/static/index.html/../../app.py"):
            self.assertEqual(404, self.client.get(address).status_code, address)
            self.assertEqual(404, self.client.post(address, json={}).status_code, address)
        paths = sorted(getattr(route, "path", "") for route in self.app.routes)
        self.assertEqual(["/", "/about", "/about/{name}", "/api/suggest", "/compound/{name}",
                          "/compound/{name}/spectrum", "/compound/{name}/structure", "/compounds",
                          "/correlation", "/correlation.png", "/correlation/point",
                          "/correlation/points", "/ff", "/forcefields", "/images",
                          "/molecule.php", "/properties", "/robots.txt", "/search", "/static",
                          "/{page}.php"], paths)

    def test_the_database_file_cannot_be_fetched(self):
        """!
        @brief The database is next to the directories ff and images:
        no address gives it, with or without tricks.
        """
        self.assertTrue((self.paths["files"] / "AlexandriaDB.dat").is_file())
        self.assertEqual(200, self.client.get("/ff/GAFF.zip").status_code)
        tricks = ["/AlexandriaDB.dat", "/AlexandriaDB.zip", "/www/AlexandriaDB.dat",
                  "/ff/../AlexandriaDB.dat", "/ff/..%2fAlexandriaDB.dat",
                  "/ff/%2e%2e/AlexandriaDB.dat", "/ff/%2e%2e%2fAlexandriaDB.dat",
                  "/ff/..%5cAlexandriaDB.dat", "/ff/....//AlexandriaDB.dat",
                  "/ff//../AlexandriaDB.dat", "/images/../AlexandriaDB.dat",
                  "/images/../../www/AlexandriaDB.dat", "/static/../AlexandriaDB.dat",
                  "/static/../../../AlexandriaDB.dat", "/ff/" + str(self.paths["database"]),
                  "/ff/%2f" + str(self.paths["database"]).lstrip("/"),
                  "//AlexandriaDB.dat", "/./AlexandriaDB.dat", "/ff/./../AlexandriaDB.dat",
                  "/compound/AlexandriaDB.dat", "/compound/AlexandriaDB/structure",
                  "/about/AlexandriaDB.dat", "/AlexandriaDB.dat.php", "/AlexandriaDB.php"]
        for trick in tricks:
            response = self.client.get(trick)
            # The client reads an address with two slashes as that of another machine
            if not trick.startswith("//"):
                self.assertNotEqual(200, response.status_code, trick)
            self.assertNotIn(SQLITE, response.content, trick)
            # And as it is, without what a client does to an address
            status, body = raw_get(self.app, trick.replace("%2f", "/").replace("%2e", ".")
                                   .replace("%5c", "\\"))
            self.assertNotEqual(200, status, trick)
            self.assertNotIn(SQLITE, body, trick)
        # No list of what is in a directory either
        for address in ("/ff", "/ff/", "/images/", "/static/", "/compound/"):
            self.assertNotEqual(200, self.client.get(address).status_code, address)

    def test_a_link_to_the_database_is_not_followed(self):
        """!
        @brief A symbolic link in a directory of files does not lead out of it.
        """
        link = self.paths["files"] / "ff" / "data.zip"
        try:
            os.symlink(self.paths["database"], link)
        except (OSError, NotImplementedError):  # pragma: no cover
            self.skipTest("no symbolic links here")
        response = self.client.get("/ff/data.zip")
        self.assertEqual(404, response.status_code)
        self.assertNotIn(SQLITE, response.content)

    def test_the_database_cannot_be_among_the_files(self):
        """!
        @brief The server does not start with the database in a directory
        whose files visitors can fetch.
        """
        inside = self.paths["files"] / "ff" / "AlexandriaDB.dat"
        inside.write_bytes(self.paths["database"].read_bytes())
        with self.assertRaisesRegex(DatabaseError, "Move it out"):
            create_site_app(self.make_settings(database=inside))
        deeper = self.paths["files"] / "images" / "old" / "x.dat"
        deeper.parent.mkdir()
        deeper.write_bytes(self.paths["database"].read_bytes())
        with self.assertRaisesRegex(DatabaseError, "Move it out"):
            create_site_app(self.make_settings(database=deeper))

    def test_what_is_not_for_the_website_is_on_no_page(self):
        """!
        @brief The value of a source that is not shown, the name of that
        source and the class that is not shown are nowhere.
        """
        addresses = list(PAGES) + ["/compounds?page=%d" % n for n in range(4)]
        addresses += ["/compound/alkane-%02d" % n for n in range(0, ALKANES, 7)]
        addresses += ["/compound/methanol", "/compound/water", "/compound/benzene",
                      "/api/suggest?q=ethanol", "/search?phase=gas&max_12=1000000",
                      "/search?phase=gas&min_12=100000", "/correlation",
                      "/correlation?px=gas&x=12&sx=7", "/correlation?px=gas&x=12&sx=1&sy=7",
                      "/correlation/points", "/correlation/points?px=gas&x=12&sx=7",
                      "/correlation/points?px=gas&x=12&sx=1&sy=7",
                      "/correlation/points?px=gas&x=12&sx=2&sy=7&residual=1"]
        addresses += ["/correlation/point?px=gas&x=12&sx=%d&sy=7&i=%d" % (source, number_)
                      for source in (1, 2, 7) for number_ in range(5)]
        hidden = ("%.3f" % HIDDEN_VALUE, "123456", "123,456", "123\u202f456", "Unpublished",
                  "secret_class")
        for address in addresses:
            text = self.client.get(address).text
            for word in hidden:
                self.assertNotIn(word, text, "%s on %s" % (word, address))
        # The points of a plot are numbers: none is near the value, in any form
        for address in addresses:
            if address.startswith("/correlation/points"):
                points = self.client.get(address).json()
                self.assertTrue(points["x"], address)
                for value in points["x"] + points["y"]:
                    self.assertLess(abs(value), 1000.0, address)
        # The value is in the database, so the test can fail
        self.assertIn(SQLITE, self.paths["database"].read_bytes()[:16])
        # And the search does not tell that it is there
        rows = re.compile(r'<a href="/compound/([^"/]+)"')
        high = self.client.get("/search?phase=gas&min_12=100000")
        self.assertEqual([], rows.findall(high.text))
        # Nor does a search for the name of the source or of the class
        self.assertEqual([], rows.findall(self.client.get("/compounds?q=Unpublished").text))
        self.assertEqual([], rows.findall(self.client.get("/compounds?class=secret_class").text))
        self.assertEqual([], self.client.get("/api/suggest?q=Unpublished").json())

    def test_host_names(self):
        """!
        @brief A request for another website is refused.
        """
        self.assertEqual(400, self.client.get("/", headers={"host": "evil.example"}).status_code)
        app = create_site_app(self.make_settings(hosts=["virtualchemistry.org"]))
        client = TestClient(app)
        self.assertEqual(200, client.get("/", headers={"host": "virtualchemistry.org"}).status_code)
        self.assertEqual(200, client.get("/", headers={"host": "127.0.0.1:8500"}).status_code)
        for other in ("www.evil.example", "testserver", "virtualchemistry.org.evil.example"):
            self.assertEqual(400, client.get("/", headers={"host": other}).status_code, other)


class CorrelationPageTest(SiteTestCase):
    """!
    @brief The correlation tool gives four numbers, where the points are
    and, of one point at a time, the compound.
    """

    def setUp(self):
        """!
        @brief Not without matplotlib.
        """
        if not HAVE_MATPLOTLIB:  # pragma: no cover
            self.skipTest("matplotlib is not installed")
        super().setUp()

    def test_the_page_and_the_picture_have_no_values(self):
        """!
        @brief The page has the statistics, the addresses of the points and
        of a picture, and none of the values or the names. The picture is a
        PNG file without text.
        """
        address = "/correlation?px=gas&x=12&sx=1&py=gas&y=12&sy=2"
        response = self.client.get(address)
        self.assertEqual(200, response.status_code)
        text = response.text
        self.assertIn("/correlation.png?", text)
        self.assertIn('data-points="/correlation/points?', text)
        self.assertIn('data-point="/correlation/point?', text)
        self.assertNotIn("Save Data", text)
        self.assertNotIn(".txt", text)
        self.assertIn('<th scope="row">All compounds</th><td class="n">4</td>', text)
        self.assertIn("Correlation coefficient", text)
        # Four pairs; none of their values is on the page
        for value in (SECRET_VALUE, -234.8, -201.0, -200.2, -241.8, -241.2, 82.9, 500.0):
            for form in ("%.2f" % abs(value), "%.1f" % abs(value)):
                self.assertNotIn(form, text, form)
        for name in ("ethanol", "methanol", "oxidane", "benzene"):
            self.assertNotIn(name, text.lower(), name)
        picture = self.client.get(re.search(r'src="(/correlation\.png[^"]*)"', text)
                                  .group(1).replace("&amp;", "&"))
        self.assertEqual(200, picture.status_code)
        self.assertEqual("image/png", picture.headers["content-type"])
        self.assertTrue(picture.content.startswith(b"\x89PNG\r\n\x1a\n"))
        # No text in the picture file that could carry the values or the names
        for chunk in (b"tEXt", b"iTXt", b"zTXt"):
            self.assertNotIn(chunk, picture.content)
        dark = self.client.get("/correlation.png?px=gas&x=12&sx=1&py=gas&y=12&sy=2&theme=dark")
        self.assertTrue(dark.content.startswith(b"\x89PNG"))
        self.assertNotEqual(picture.content, dark.content)
        for other in ("/correlation.json", "/correlation.csv", "/correlation.txt",
                      "/correlation/data", "/correlation.png/data", "/correlation.svg",
                      "/correlation/points.csv", "/correlation/points.txt",
                      "/correlation/points/names", "/correlation/names", "/correlation/point/0",
                      "/correlation/points/0"):
            self.assertEqual(404, self.client.get(other).status_code, other)
        for form in ("format=json", "format=csv", "data=1", "points=1", "download=1", "theme=json"):
            again = self.client.get(address.replace("/correlation?", "/correlation.png?")
                                    + "&" + form)
            self.assertEqual("image/png", again.headers["content-type"], form)

    def test_the_points_have_no_compounds(self):
        """!
        @brief The browser gets two numbers for each point, by value, and
        which points are of the chosen class. No names, no numbers of
        compounds, whatever is asked for.
        """
        query = "px=gas&x=12&sx=1&py=gas&y=12&sy=2"
        response = self.client.get("/correlation/points?" + query)
        self.assertEqual(200, response.status_code)
        self.assertEqual("application/json", response.headers["content-type"])
        self.assertEqual({"x": [-241.8, -234.8, -201.0, 82.9],
                          "y": [-241.2, SECRET_VALUE, -200.2, 500.0], "chosen": []},
                         response.json())
        for name in ("ethanol", "methanol", "oxidane", "water", "benzene", "molid", "name",
                     "formula", "C2H6O", "64-17-5"):
            self.assertNotIn(name, response.text.lower(), name)
        for more in ("names=1", "name=1", "compounds=1", "molid=1", "full=1", "format=csv",
                     "i=0", "all=1"):
            again = self.client.get("/correlation/points?%s&%s" % (query, more))
            self.assertEqual(response.json(), again.json(), more)
        chosen = self.client.get("/correlation/points?%s&class=alcohol" % query).json()
        self.assertEqual([1, 2], chosen["chosen"])
        difference = self.client.get("/correlation/points?%s&residual=1" % query).json()
        self.assertEqual([0.6, -3.62, 0.8, 417.1], difference["y"])
        self.assertEqual({"x": [], "y": [], "chosen": []},
                         self.client.get("/correlation/points?%s&tmin=1&tmax=2" % query).json())

    def test_one_point_at_a_time(self):
        """!
        @brief A click on a point gives the compound of that point and its
        two values, as on the page of the compound. One point for a request.
        """
        query = "px=gas&x=12&sx=1&py=gas&y=12&sy=2"
        response = self.client.get("/correlation/point?%s&i=1" % query)
        self.assertEqual(200, response.status_code)
        self.assertEqual({"name": "ethanol", "formula": "C2H6O", "address": "/compound/ethanol-trans",
                          "x": "\u2212234.8", "y": "\u2212238.4", "temperature": "298.15"},
                         response.json())
        page = self.client.get(response.json()["address"])
        self.assertEqual(200, page.status_code)
        self.assertIn("234.8", page.text)
        # The numbers of the points are those of the plot
        names = [self.client.get("/correlation/point?%s&i=%d" % (query, number_)).json()["name"]
                 for number_ in range(4)]
        self.assertEqual(["oxidane", "ethanol", "methanol", "benzene"], names)
        positive = self.client.get("/correlation/point?%s&logx=1&i=0" % query).json()
        self.assertEqual("benzene", positive["name"])
        # No point, and never more than one
        for missing in ("", "&i=4", "&i=100000"):
            none = self.client.get("/correlation/point?%s%s" % (query, missing))
            self.assertEqual(404, none.status_code, missing)
            self.assertNotIn("ethanol", none.text)
        for wrong in ("&i=-1", "&i=abc", "&i=0,1", "&i=0-3", "&i=1.0", "&i=*", "&i=0%201",
                      "&i=1%20or%201=1", "&i=9999999999"):
            refused = self.client.get("/correlation/point?%s%s" % (query, wrong))
            self.assertEqual(400, refused.status_code, wrong)
            self.assertNotIn("address", refused.text)
        several = self.client.get("/correlation/point?%s&i=0&i=1&i=2" % query)
        self.assertIsInstance(several.json(), dict)
        self.assertEqual(6, len(several.json()))
        # The name with the markup of the database is text here
        self.assertNotIn("<", response.text)

    def test_choices(self):
        """!
        @brief What is not chosen is filled in, what cannot be is refused.
        """
        self.assertEqual(200, self.client.get("/correlation").status_code)
        self.assertEqual(200, self.client.get("/correlation?class=alcohol&residual=1&hide=1")
                         .status_code)
        self.assertEqual(200, self.client.get("/correlation?px=liquid&x=1&py=gas&y=12").status_code)
        # A source that is not shown is replaced by one that is
        replaced = self.client.get("/correlation?px=gas&x=12&sx=7&sy=7")
        self.assertEqual(200, replaced.status_code)
        self.assertNotIn("sx=7", replaced.text)
        for wrong in ("class=secret_class", "class=nothing", "tmin=abc", "x=1e5", "sx=-1%20or%201"):
            for kind in ("/correlation?", "/correlation.png?", "/correlation/points?",
                         "/correlation/point?i=0&"):
                response = self.client.get(kind + wrong)
                self.assertEqual(400, response.status_code, kind + wrong)
                self.assertNotIn(response.headers["content-type"],
                                 ("image/png", "application/json"))
        # No points: the page says so, and the picture has the axes only
        empty = self.client.get("/correlation?px=gas&x=12&sx=1&sy=2&tmin=1&tmax=2")
        self.assertEqual(200, empty.status_code)
        self.assertIn('<th scope="row">All compounds</th><td class="n">0</td>', empty.text)
        picture = self.client.get("/correlation.png?px=gas&x=12&sx=1&sy=2&tmin=1&tmax=2")
        self.assertEqual((200, "image/png"), (picture.status_code, picture.headers["content-type"]))


class LimitsTest(SiteTestCase):
    """!
    @brief An address can ask for so many pages in a minute.
    """

    extra = {"requests_per_minute": 5, "plots_per_minute": 2}

    def test_pages_in_a_minute(self):
        """!
        @brief The sixth request in a minute is refused, with the
        security headers; the style sheet does not count.
        """
        for _ in range(20):
            self.assertEqual(200, self.client.get("/static/css/site.css").status_code)
        for _ in range(5):
            self.assertEqual(200, self.client.get("/compounds").status_code)
        refused = self.client.get("/compounds")
        self.assertEqual(429, refused.status_code)
        self.assertEqual("60", refused.headers["retry-after"])
        self.assertEqual(CONTENT_SECURITY_POLICY, refused.headers["content-security-policy"])
        self.assertEqual(429, self.client.get("/ff/GAFF.zip").status_code)
        self.assertEqual(429, self.client.get("/nothing").status_code)
        self.assertEqual(200, self.client.get("/static/css/site.css").status_code)
        self.assertGreaterEqual(self.app.state.requests.refused, 3)
        # A header that anybody can send does not give a new count
        self.assertEqual(429, self.client.get("/", headers={"x-forwarded-for": "10.9.8.7"})
                         .status_code)

    @unittest.skipUnless(HAVE_MATPLOTLIB, "matplotlib is not installed")
    def test_plots_in_a_minute(self):
        """!
        @brief The plots have a lower limit of their own: the page, the
        points and the picture count. The compound of a point counts as a
        page, not as a plot.
        """
        self.assertEqual(200, self.client.get("/correlation").status_code)
        self.assertEqual(200, self.client.get("/correlation/points").status_code)
        self.assertEqual(429, self.client.get("/correlation.png").status_code)
        self.assertEqual(200, self.client.get("/correlation/point?i=0").status_code)
        self.assertEqual(200, self.client.get("/compounds").status_code)
        # That were five requests: the next one of any kind is refused
        self.assertEqual(429, self.client.get("/correlation/point?i=0").status_code)

    def test_behind_a_proxy(self):
        """!
        @brief Behind a reverse proxy the count is by the address that the
        proxy gives, the last one in the header.
        """
        app = create_site_app(self.make_settings(requests_per_minute=2, behind_proxy=True))
        client = TestClient(app)
        first = {"x-forwarded-for": "192.0.2.1"}
        self.assertEqual(200, client.get("/", headers=first).status_code)
        self.assertEqual(200, client.get("/", headers=first).status_code)
        self.assertEqual(429, client.get("/", headers=first).status_code)
        self.assertEqual(200, client.get("/", headers={"x-forwarded-for": "192.0.2.2"}).status_code)
        # What the visitor wrote in front of it does not count
        self.assertEqual(429, client.get("/", headers={"x-forwarded-for": "10.0.0.1, 192.0.2.1"})
                         .status_code)
        self.assertEqual(429, client.get("/", headers={"x-forwarded-for": "10.0.0.2, 192.0.2.1"})
                         .status_code)


if __name__ == "__main__":
    unittest.main()
