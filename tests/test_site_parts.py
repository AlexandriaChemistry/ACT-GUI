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
@brief Tests of the parts of the website: the statistics and the picture of
a correlation, the markup, the text pages, the limit on requests and the
command line.
"""
import contextlib
import io
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from act_gui.site import __main__ as site_main
from act_gui.site.content import Content, fill_references, menu
from act_gui.site.correlation import CACHE_SIZE, PLOT_DIGITS, Choice, Correlations, summarize
from act_gui.site.database import Database, DatabaseError
from act_gui.site.limits import RateLimiter
from act_gui.site.markup import esc, formula, number, plain, safe_html
from act_gui.site.settings import SiteSettings
from tests.site_fixture import build_database, build_site

try:
    import matplotlib  # noqa: F401  pylint: disable=unused-import
    HAVE_MATPLOTLIB = True
except ImportError:  # pragma: no cover
    HAVE_MATPLOTLIB = False


def png_chunks(data):
    """!
    @brief The parts of a PNG file.
    @param data The file.
    @return The names of the chunks and the size of the picture in pixels.
    """
    names, size, at = [], (0, 0), 8
    while at < len(data):
        length, name = struct.unpack(">I4s", data[at:at + 8])
        if name == b"IHDR":
            size = struct.unpack(">II", data[at + 8:at + 16])
        if zlib.crc32(data[at + 4:at + 8 + length]) != struct.unpack(
                ">I", data[at + 8 + length:at + 12 + length])[0]:
            raise ValueError("damaged chunk %r" % name)
        names.append(name)
        at += 12 + length
    return names, size


class StatisticsTest(unittest.TestCase):
    """!
    @brief The numbers below a correlation plot.
    """

    def test_statistics(self):
        """!
        @brief Correlation coefficient, RMSD and mean deviation of y from x.
        """
        summary = summarize([1.0, 2.0, 3.0, 4.0], [2.0, 4.0, 6.0, 8.0], True)
        self.assertEqual(4, summary.points)
        self.assertAlmostEqual(1.0, summary.pearson)
        self.assertAlmostEqual((30.0 / 4) ** 0.5, summary.rmsd)
        self.assertAlmostEqual(2.5, summary.mean_error)
        down = summarize([1.0, 2.0, 3.0], [3.0, 2.0, 1.0], False)
        self.assertAlmostEqual(-1.0, down.pearson)
        # Different properties have no difference
        self.assertIsNone(down.rmsd)
        self.assertIsNone(down.mean_error)

    def test_few_points(self):
        """!
        @brief No correlation coefficient of two points or of a constant.
        """
        self.assertEqual(0, summarize([], [], True).points)
        self.assertIsNone(summarize([], [], True).rmsd)
        two = summarize([1.0, 2.0], [1.5, 2.5], True)
        self.assertIsNone(two.pearson)
        self.assertAlmostEqual(0.5, two.rmsd)
        self.assertIsNone(summarize([1.0, 1.0, 1.0], [1.0, 2.0, 3.0], True).pearson)


@unittest.skipUnless(HAVE_MATPLOTLIB, "matplotlib is not installed")
class PictureTest(unittest.TestCase):
    """!
    @brief The picture of a correlation.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Write the small database.
        """
        cls._tmp = tempfile.TemporaryDirectory()
        cls.database = Database(build_database(Path(cls._tmp.name) / "test.dat"))

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Remove the database.
        """
        cls._tmp.cleanup()

    def test_picture_and_statistics(self):
        """!
        @brief A PNG file of the size of the page, and the statistics of the points.
        """
        choice = Choice("gas", 12, 1, "gas", 12, 2)
        result, picture = Correlations(self.database).make(choice)
        names, size = png_chunks(picture)
        self.assertEqual((1440, 1080), size)
        self.assertEqual({b"IHDR", b"pHYs", b"IDAT", b"IEND"}, set(names))
        self.assertEqual(4, result.everything.points)
        self.assertIsNone(result.chosen)
        self.assertEqual("kJ/mol", result.unit)
        self.assertIn("Experiment", result.label_x)
        self.assertIn("G4", result.label_y)
        # y - x of the four pairs: -3.62, 0.8, 0.6 and 417.1
        self.assertAlmostEqual((-3.62 + 0.8 + 0.6 + 417.1) / 4, result.everything.mean_error, 6)

    def test_what_can_be_chosen(self):
        """!
        @brief A class, the difference, logarithmic axes, two properties.
        """
        make = Correlations(self.database).make
        result, _ = make(Choice("gas", 12, 1, "gas", 12, 2, chosen_class="alcohol"))
        self.assertEqual(2, result.chosen.points)
        self.assertAlmostEqual((-3.62 + 0.8) / 2, result.chosen.mean_error, 6)
        hidden, _ = make(Choice("gas", 12, 1, "gas", 12, 2, hide_noted=True))
        self.assertEqual(3, hidden.everything.points)
        plain_picture = make(Choice("gas", 12, 1, "gas", 12, 2))[1]
        self.assertNotEqual(plain_picture, make(Choice("gas", 12, 1, "gas", 12, 2, residual=True))[1])
        self.assertNotEqual(plain_picture, make(Choice("gas", 12, 1, "gas", 12, 2), "dark")[1])
        # An unknown screen mode is the light one
        self.assertEqual(plain_picture, make(Choice("gas", 12, 1, "gas", 12, 2), "pink")[1])
        # Only positive values on a logarithmic axis: that of benzene
        log, picture = make(Choice("gas", 12, 1, "gas", 12, 2, log_x=True, log_y=True))
        self.assertEqual(1, log.everything.points)
        self.assertTrue(picture.startswith(b"\x89PNG"))
        two, _ = make(Choice("liquid", 1, 1, "gas", 12, 1))
        self.assertEqual("", two.unit)
        self.assertIsNone(two.everything.rmsd)
        self.assertIsNotNone(two.everything.pearson)
        empty, picture = make(Choice("gas", 12, 1, "gas", 12, 2, tmin=1.0, tmax=2.0))
        self.assertEqual(0, empty.everything.points)
        self.assertTrue(picture.startswith(b"\x89PNG"))
        for wrong in (Choice("gas", 12, 7, "gas", 12, 2), Choice("gas", 99, 1, "gas", 12, 2),
                      Choice("gas", 12, 1, "gas", 12, 2, tmin=float("nan")),
                      Choice("gas", 12, 1, "gas", 12, 2, chosen_class="secret_class")):
            with self.assertRaises(DatabaseError):
                make(wrong)

    def test_pictures_are_kept(self):
        """!
        @brief The same plot is drawn once, and only so many are kept.
        """
        correlations = Correlations(self.database)
        first = correlations.make(Choice("gas", 12, 1, "gas", 12, 2))[1]
        self.assertIs(first, correlations.make(Choice("gas", 12, 1, "gas", 12, 2))[1])
        for number_ in range(CACHE_SIZE + 5):
            correlations.make(Choice("gas", 12, 1, "gas", 12, 2, tmin=float(number_ + 1),
                                     tmax=float(number_ + 2)))
        # pylint: disable=protected-access
        self.assertLessEqual(len(correlations._pictures), CACHE_SIZE)
        self.assertLessEqual(len(correlations._values), CACHE_SIZE)
        self.assertIsNot(first, correlations.make(Choice("gas", 12, 1, "gas", 12, 2))[1])


class PointsTest(unittest.TestCase):
    """!
    @brief What the browser gets of a correlation: where the points are,
    and the compound of one point at a time.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Write the small database.
        """
        cls._tmp = tempfile.TemporaryDirectory()
        cls.database = Database(build_database(Path(cls._tmp.name) / "test.dat"))

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Remove the database.
        """
        cls._tmp.cleanup()

    def test_points_have_positions_only(self):
        """!
        @brief Two numbers for each point, by value, and the points of the
        chosen class. Nothing that tells the compound.
        """
        correlations = Correlations(self.database)
        points = correlations.points(Choice("gas", 12, 1, "gas", 12, 2))
        self.assertEqual({"x": [-241.8, -234.8, -201.0, 82.9],
                          "y": [-241.2, -238.42, -200.2, 500.0], "chosen": []}, points)
        alcohols = correlations.points(Choice("gas", 12, 1, "gas", 12, 2, chosen_class="alcohol"))
        self.assertEqual([1, 2], alcohols["chosen"])
        # The difference with the horizontal axis, if that is plotted
        difference = correlations.points(Choice("gas", 12, 1, "gas", 12, 2, residual=True))
        self.assertEqual([0.6, -3.62, 0.8, 417.1], difference["y"])
        self.assertEqual(points["x"], difference["x"])
        # A logarithmic axis has positive values only
        positive = correlations.points(Choice("gas", 12, 1, "gas", 12, 2, log_x=True))
        self.assertEqual({"x": [82.9], "y": [500.0], "chosen": []}, positive)
        self.assertEqual(PLOT_DIGITS, 6)
        for wrong in (Choice("gas", 12, 7, "gas", 12, 2),
                      Choice("gas", 12, 1, "gas", 12, 2, chosen_class="secret_class")):
            with self.assertRaises(DatabaseError):
                correlations.points(wrong)
            with self.assertRaises(DatabaseError):
                correlations.point(wrong, 0)

    def test_one_point(self):
        """!
        @brief The compound and the two values of a point, by its number.
        """
        correlations = Correlations(self.database)
        choice = Choice("gas", 12, 1, "gas", 12, 2)
        point = correlations.point(choice, 1)
        self.assertEqual(("ethanol-trans", -234.8, -238.42, 298.15),
                         (point.compound.name, point.x, point.y, point.temperature))
        # The values themselves, also where the difference is plotted
        difference = correlations.point(Choice("gas", 12, 1, "gas", 12, 2, residual=True), 1)
        self.assertEqual(-238.42, difference.y)
        # The numbers are those of the points that are plotted
        positive = Choice("gas", 12, 1, "gas", 12, 2, log_x=True)
        self.assertEqual("benzene", correlations.point(positive, 0).compound.name)
        self.assertIsNone(correlations.point(positive, 1))
        for wrong in (-1, 4, 1000000, True, 1.0, "1", None):
            self.assertIsNone(correlations.point(choice, wrong), repr(wrong))


class MarkupTest(unittest.TestCase):
    """!
    @brief Text of the database on a page.
    """

    def test_markup(self):
        """!
        @brief Only the harmless tags of the database stay tags.
        """
        self.assertEqual("&lt;b onclick=&quot;x&quot;&gt;&amp;", esc('<b onclick="x">&'))
        self.assertEqual("", esc(None))
        self.assertEqual("C<sub>p</sub> &Delta;H &#916; <i>tert</i>",
                         safe_html("C<sub>p</sub> &Delta;H &#916; <I>tert</I>"))
        for unsafe in ('<script>x</script>', '<img src=x onerror=alert(1)>', '<a href="j:x">',
                       '<sub onclick="x">', '<i style="x">', "<iframe>", "&lt;script&gt;"):
            cleaned = safe_html(unsafe)
            self.assertNotIn("<", cleaned.replace("<sub>", "").replace("<i>", ""), unsafe)
        self.assertEqual("", safe_html(None))
        self.assertEqual("1-tert-butyl Δ", plain("1-<i>tert</i>-butyl &Delta;"))
        self.assertEqual("C<sub>2</sub>H<sub>6</sub>O", formula("C2H6O"))
        self.assertEqual("C<sub>2</sub>H<sub>3</sub>O<sub>2</sub><sup>\u2212</sup>",
                         formula("C2H3O2-", -1))
        self.assertEqual("Ca<sup>2+</sup>", formula("Ca", 2))
        self.assertEqual("&lt;x&gt;", formula("<x>"))
        self.assertEqual("\u2212234.80", number(-234.8))
        self.assertEqual("785", number(785.1, 0))
        self.assertEqual("0.123", number(0.12345, 3))


class ContentTest(unittest.TestCase):
    """!
    @brief The text pages of the website.
    """

    def setUp(self):
        """!
        @brief Write the text of a small website.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = build_site(Path(tmp.name))
        self.content = Content(self.paths["content"])

    @staticmethod
    def cite(keys):
        """!
        @brief A list of papers for the tests.
        @param keys The keys.
        @return The keys in a list.
        """
        return "<ol>%s</ol>" % "".join("<li>%s</li>" % key for key in keys)

    def test_pages(self):
        """!
        @brief The pages in the order of site.json, with titles and references.
        """
        self.assertEqual(["people", "faq", "forcefields"], self.content.names())
        self.assertEqual("People", self.content.title("people"))
        self.assertEqual("Faq", self.content.title("faq"))
        page = self.content.page("forcefields", self.cite)
        self.assertEqual("Force field packages", page.title)
        self.assertIn("<ol><li>Caleman2012a</li><li>Spoel2017a</li></ol>", page.html)
        self.assertEqual(3, page.html.count('class="cite"'))
        self.assertIn('<li><a href="/about/people">People</a></li>', menu(self.content))
        for name in ("missing", "Not-A-Page", "../news", "pages/people", "people.html", "", None,
                     "..", "/etc/passwd", "site"):
            self.assertIsNone(self.content.page(name, self.cite), name)

    def test_references(self):
        """!
        @brief The list of papers comes where the page asks for it, else at the end.
        """
        text = fill_references("A{{ref:One}} B{{ref:Two}} A{{ref:One}}\n{{references}}\nEnd.",
                               self.cite)
        self.assertTrue(text.endswith("End."))
        self.assertIn("<ol><li>One</li><li>Two</li></ol>", text)
        self.assertEqual("No papers.", fill_references("No papers.", self.cite))
        # What is not a key stays as it is
        self.assertIn("{{ref:a b}}", fill_references("{{ref:a b}}", self.cite))

    def test_news(self):
        """!
        @brief The news, all of it or the first items.
        """
        self.assertEqual(5, self.content.news().count("<h3>"))
        first = self.content.news(2)
        self.assertEqual(2, first.count("<h3>"))
        self.assertIn("News 1", first)
        self.assertNotIn("title:", first)

    def test_no_content(self):
        """!
        @brief A website without text has no pages and no news.
        """
        for content in (Content(None), Content(self.paths["content"] / "nothing")):
            self.assertEqual([], content.names())
            self.assertEqual("", content.news())
            self.assertIsNone(content.page("people", self.cite))
            self.assertEqual("", menu(content))
        (self.paths["content"] / "site.json").write_text("not json")
        self.assertEqual(["faq", "forcefields", "people"], self.content.names())
        (self.paths["content"] / "site.json").write_text('["people"]')
        self.assertEqual(["faq", "forcefields", "people"], self.content.names())


class LimiterTest(unittest.TestCase):
    """!
    @brief The count of the requests of an address.
    """

    def test_limit(self):
        """!
        @brief So many in a minute, by address, and again a minute later.
        """
        now = [1000.0]
        limiter = RateLimiter(3, clock=lambda: now[0])
        self.assertEqual([True, True, True, False],
                         [limiter.allow("192.0.2.1") for _ in range(4)])
        self.assertTrue(limiter.allow("192.0.2.2"))
        self.assertEqual(1, limiter.refused)
        now[0] += 30
        self.assertFalse(limiter.allow("192.0.2.1"))
        now[0] += 31
        self.assertTrue(limiter.allow("192.0.2.1"))
        # A refused request is not counted: the address is not kept out for ever
        now[0] += 60.5
        self.assertTrue(limiter.allow("192.0.2.1"))
        self.assertEqual(1, RateLimiter(0).per_minute)

    def test_addresses_are_forgotten(self):
        """!
        @brief The memory of the limiter does not grow with the number of visitors.
        """
        now = [0.0]
        limiter = RateLimiter(3, clock=lambda: now[0])
        limiter.MAX_ADDRESSES = 50
        for number_ in range(200):
            limiter.allow("address-%d" % number_)
            now[0] += 2.0
        self.assertLess(len(limiter._times), 100)  # pylint: disable=protected-access


class SettingsTest(unittest.TestCase):
    """!
    @brief What is configured, and the command line.
    """

    def test_file_directories(self):
        """!
        @brief Only ff, papers and images of the directory of files, never
        the directory itself.
        """
        with tempfile.TemporaryDirectory() as tmp:
            paths = build_site(Path(tmp))
            (paths["files"] / "private").mkdir()
            settings = SiteSettings(database=paths["database"], files_dir=paths["files"])
            self.assertEqual(["ff", "images"], sorted(settings.file_directories()))
            self.assertNotIn(paths["files"].resolve(), settings.file_directories().values())
            self.assertEqual({}, SiteSettings(database=paths["database"]).file_directories())
            self.assertTrue(settings.database.is_absolute())

    def test_command_line(self):
        """!
        @brief The program stops with a message without a usable database.
        """
        with tempfile.TemporaryDirectory() as tmp:
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(1, site_main.main(["--database", str(Path(tmp) / "missing.dat")]))
                with self.assertRaises(SystemExit):
                    site_main.main([])
            self.assertIn("missing.dat", errors.getvalue())
            paths = build_site(Path(tmp))
            inside = paths["files"] / "ff" / "db.dat"
            inside.write_bytes(paths["database"].read_bytes())
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                self.assertEqual(1, site_main.main(["--database", str(inside), "--files",
                                                    str(paths["files"])]))
            self.assertIn("Move it out", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
