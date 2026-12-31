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
@brief Tests of the pages of the website in a browser.

The pages are complete without their script; these tests are of what the
script adds: the screen mode, the completion of the search box, the tabs
and the structure of a compound, and the forms of the correlation tool.
They need selenium and Firefox and are skipped otherwise. With
ACT_GUI_SHOTS set to a directory, pictures of the pages are saved there.
"""
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

# Selenium Manager does not send statistics of its use, see test_page.py
os.environ["SE_AVOID_STATS"] = "true"

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.support.ui import Select, WebDriverWait
    import matplotlib  # noqa: F401  pylint: disable=unused-import
    HAVE_BROWSER = True
except ImportError:
    HAVE_BROWSER = False

from tests.site_fixture import build_site

SHOTS = os.environ.get("ACT_GUI_SHOTS", "")


@unittest.skipUnless(HAVE_BROWSER, "selenium or matplotlib is missing")
class SitePagesTest(unittest.TestCase):
    """!
    @brief A visitor looks up a compound and makes a correlation plot.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Start the website in a thread and a browser without a window.
        """
        import uvicorn  # pylint: disable=import-outside-toplevel
        from act_gui.site.app import create_site_app  # pylint: disable=import-outside-toplevel
        from act_gui.site.settings import SiteSettings  # pylint: disable=import-outside-toplevel
        cls._tmp = tempfile.TemporaryDirectory()
        paths = build_site(Path(cls._tmp.name))
        settings = SiteSettings(database=paths["database"], compounds_dirs=[paths["compounds"]],
                                content_dir=paths["content"], files_dir=paths["files"],
                                spectrum_dir=paths["spectra"], requests_per_minute=100000,
                                plots_per_minute=100000)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(create_site_app(settings), host="127.0.0.1",
                                                   port=cls.port, log_level="error"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.05)
        options = Options()
        options.add_argument("-headless")
        options.add_argument("--width=1280")
        options.add_argument("--height=1000")
        try:
            cls.browser = webdriver.Firefox(options=options)
        except Exception as exc:  # pylint: disable=broad-except
            cls.server.should_exit = True
            cls.thread.join(timeout=10)
            cls._tmp.cleanup()
            raise unittest.SkipTest("Firefox could not be started: %s" % exc)
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Stop the browser and the server.
        """
        cls.browser.quit()
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        cls._tmp.cleanup()

    def wait(self, condition, seconds=30):
        """!
        @brief Wait until a condition on the page holds.
        @param condition A function of the browser that returns something true.
        @param seconds   The longest time to wait.
        @return What the function returned.
        """
        return WebDriverWait(self.browser, seconds).until(condition)

    def shot(self, name):
        """!
        @brief Save a picture of the page if that was asked for.
        @param name The name of the picture.
        """
        if SHOTS:
            self.browser.save_screenshot(str(Path(SHOTS) / ("site-%s.png" % name)))

    def find(self, selector):
        """!
        @brief An element of the page.
        @param selector A CSS selector.
        @return The first element that fits.
        """
        return self.browser.find_element(By.CSS_SELECTOR, selector)

    def theme(self):
        """!
        @brief The screen mode of the page.
        @return light or dark.
        """
        return self.browser.execute_script("return document.documentElement.dataset.theme")

    def test_1_screen_mode(self):
        """!
        @brief The button changes the screen mode, and the next page has it too.
        """
        self.browser.get(self.base + "/")
        button = self.wait(lambda b: self.find("#theme"))
        self.assertTrue(button.is_displayed())
        before = self.theme()
        self.assertIn(before, ("light", "dark"))
        self.assertEqual("Dark" if before == "light" else "Light", button.text)
        button.click()
        after = self.theme()
        self.assertNotEqual(before, after)
        self.browser.get(self.base + "/compounds")
        self.assertEqual(after, self.theme())
        self.shot("compounds-" + after)
        if after == "dark":
            self.find("#theme").click()
        self.assertEqual("light", self.theme())

    def test_2_completion_leads_to_a_compound(self):
        """!
        @brief Names appear under the search box; one of them opens its page.
        """
        self.browser.get(self.base + "/")
        self.find("#quick").send_keys("ethan")
        links = self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#suggest a"))
        self.assertEqual(2, len(links))
        self.assertTrue(links[0].text.startswith("ethanol"))
        self.shot("completion")
        links[0].click()
        self.wait(lambda b: b.current_url.endswith("/compound/ethanol-trans"))
        self.assertIn("ethanol", self.find("h1").text)
        # A name that is markup in the database is text in the list
        self.browser.get(self.base + "/")
        self.find("#quick").send_keys("script")
        links = self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#suggest a"))
        self.assertEqual(0, len(self.browser.find_elements(By.CSS_SELECTOR, "#suggest script")))
        self.assertIn("alert(1)", links[0].text)

    def test_3_compound_page(self):
        """!
        @brief The tables are tabs, the address remembers the tab, and the
        structure is drawn.
        """
        self.browser.get(self.base + "/compound/ethanol-trans")
        self.wait(lambda b: self.find("#ctabs [aria-selected=true]"))
        self.wait(lambda b: self.find("#gas").is_displayed())
        self.assertFalse(self.find("#liquid").is_displayed())
        self.find('#ctabs a[data-tab="liquid"]').click()
        self.assertTrue(self.find("#liquid").is_displayed())
        self.assertFalse(self.find("#gas").is_displayed())
        self.assertTrue(self.browser.current_url.endswith("#liquid"))
        self.assertIn("785.1", self.find("#liquid").text)
        # The structure viewer draws on a canvas
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#gl canvas"))
        self.shot("compound")
        # The number of a paper at a value opens the references at that paper
        self.browser.get(self.base + "/compound/ethanol-trans#ref-1")
        self.wait(lambda b: self.find("#references").is_displayed())
        self.assertFalse(self.find("#gas").is_displayed())
        self.browser.get(self.base + "/compound/ethanol-trans#liquid")
        self.browser.refresh()
        self.wait(lambda b: self.find("#liquid").is_displayed())
        # Without a structure file there is no viewer, and the page works
        self.browser.get(self.base + "/compound/benzene")
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#viewer"))
        # A card fades in: wait for it
        self.wait(lambda b: self.find("#gas").is_displayed())
        self.assertFalse(self.find("#liquid").is_displayed())

    def test_4_correlation(self):
        """!
        @brief The plot is drawn in the page, in its screen mode, and can
        be zoomed. A click on a point shows its compound. A choice of phase
        asks for the page again.
        """
        self.browser.get(self.base + "/correlation")
        dots = "return document.querySelectorAll('#corrplot svg circle:not(.marked)').length"
        self.assertEqual(4, self.wait(lambda b: b.execute_script(dots)))
        self.assertTrue(self.find("#corr-hint").is_displayed())
        self.assertFalse(self.find("#corr-point").is_displayed())
        # The picture of the server is for a browser without the script
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#corrplot ~ img, .plotfig > img"))
        # The page holds no values and no names: no script data, no table of points
        source = self.browser.page_source
        for word in ("234.8", "238.4", "ethanol", "oxidane", "benzene"):
            self.assertNotIn(word, source)
        self.assertEqual(1, len(self.browser.find_elements(By.CSS_SELECTOR, "table.stats tbody tr")))
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "input[name=filename]"))
        self.assertNotIn("Save Data", source)
        colour = "return document.querySelector('#corrplot svg g[fill]').getAttribute('fill')"
        light = self.browser.execute_script(colour)
        self.shot("correlation")
        # A click on the second point from the left: ethanol
        places = self.browser.execute_script(
            "return [...document.querySelectorAll('#corrplot svg circle:not(.marked)')].map(c => {"
            "const b = c.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })"
            ".sort((a, b) => a[0] - b[0])")
        self.browser.execute_script("window.scrollTo(0, 0)")
        click = ("var e = document.querySelector('#corrplot'), o = {bubbles: true, button: 0, "
                 "clientX: arguments[0], clientY: arguments[1]};"
                 "e.dispatchEvent(new PointerEvent('pointerdown', o));"
                 "window.dispatchEvent(new PointerEvent('pointerup', o));")
        self.browser.execute_script(click, places[1][0], places[1][1])
        link = self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#corr-point a"))[0]
        self.assertEqual("ethanol", link.text)
        self.assertTrue(link.get_attribute("href").endswith("/compound/ethanol-trans"))
        shown = self.find("#corr-point").text
        self.assertIn("234.8", shown)
        self.assertIn("238.4", shown)
        self.assertIn("298.15", shown)
        self.assertEqual(1, len(self.browser.find_elements(By.CSS_SELECTOR, "#corrplot circle.marked")))
        self.shot("correlation-point")
        # Next to the points nothing is found
        self.browser.execute_script(click, places[1][0] + 40, places[1][1] - 40)
        self.assertEqual("ethanol", self.find("#corr-point a").text)
        # The wheel zooms, a double click shows all again
        self.browser.execute_script(
            "document.querySelector('#corrplot').dispatchEvent(new WheelEvent('wheel', "
            "{bubbles: true, cancelable: true, deltaY: -300, clientX: arguments[0], clientY: arguments[1]}))",
            places[1][0], places[1][1])
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#corrplot .plot-reset"))
        self.assertLess(self.browser.execute_script(dots), 4)
        self.find("#corrplot .plot-reset").click()
        self.assertEqual(4, self.browser.execute_script(dots))
        # The colours of the plot follow the screen mode
        self.find("#theme").click()
        self.assertEqual("dark", self.theme())
        self.assertNotEqual(light, self.browser.execute_script(colour))
        self.find("#theme").click()
        self.assertEqual(light, self.browser.execute_script(colour))
        # Another phase on the horizontal axis: the properties of that phase
        Select(self.find("#c-px")).select_by_value("liquid")
        self.wait(lambda b: "px=liquid" in b.current_url)
        chosen = Select(self.find("#c-x")).first_selected_option
        self.assertEqual("Liquid density", chosen.text)
        self.assertEqual(4, self.wait(lambda b: b.execute_script(dots)))
        # A class is told apart, with statistics of its own and a key in the plot
        Select(self.find("#c-px")).select_by_value("gas")
        self.wait(lambda b: "px=gas" in b.current_url)
        Select(self.find("#c-class")).select_by_value("alcohol")
        self.find(".corr-form button[type=submit]").click()
        self.wait(lambda b: "class=alcohol" in b.current_url)
        self.assertEqual(2, len(self.browser.find_elements(By.CSS_SELECTOR, "table.stats tbody tr")))
        self.assertEqual(4, self.wait(lambda b: b.execute_script(dots) - 2))
        self.assertEqual(2, len(self.browser.find_elements(By.CSS_SELECTOR, "#corrplot svg g.legend")))
        self.shot("correlation-class")

    def test_5_nothing_from_elsewhere(self):
        """!
        @brief The pages load only files of the website.
        """
        for address in ("/", "/compounds", "/compound/ethanol-trans", "/correlation", "/search",
                        "/properties", "/forcefields", "/about"):
            self.browser.get(self.base + address)
            loaded = self.browser.execute_script(
                "return performance.getEntriesByType('resource').map(e => e.name)")
            for name in loaded:
                self.assertTrue(name.startswith(self.base + "/") or name.startswith("data:")
                                or name.startswith("blob:"), "%s loads %s" % (address, name))


if __name__ == "__main__":
    unittest.main()
