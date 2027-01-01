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
@brief Tests of the page in a real browser, with the real program.

Firefox is driven without a window through selenium. The tests run when
selenium is installed and ACT_ALEXANDRIA points to the alexandria program;
they are skipped otherwise. With ACT_GUI_SHOTS set to a directory, pictures
of the page are saved there at the main steps.

Selenium Manager, which selenium starts to find the driver of the browser,
sends statistics of its use to plausible.io unless SE_AVOID_STATS is set:
the tests set it, so that running them sends nothing.
"""
import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

# Before selenium starts Selenium Manager, which reads it: no statistics
os.environ["SE_AVOID_STATS"] = "true"

try:
    from selenium import webdriver
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.by import By
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.support.ui import Select, WebDriverWait
    HAVE_SELENIUM = True
except ImportError:
    HAVE_SELENIUM = False

## The program, if it is given
ALEXANDRIA = os.environ.get("ACT_ALEXANDRIA", "")
## Where to save pictures of the page, if anywhere
SHOTS = os.environ.get("ACT_GUI_SHOTS", "")
## The directory src/act/testdata of the source of ACT, if it is given
TESTDATA = os.environ.get("ACT_TESTDATA", "")


def surface_colours(png):
    """!
    @brief How much of a picture is red and how much is blue.
    @param png The picture, as the browser makes it: 8 bits for each
    colour, with or without transparency, not interlaced.
    @return The part of the points that is clearly red and the part that
    is clearly blue.
    """
    import struct  # pylint: disable=import-outside-toplevel
    import zlib  # pylint: disable=import-outside-toplevel
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    place, data, width, height, size = 8, b"", 0, 0, 0
    while place < len(png):
        length, kind = struct.unpack(">I4s", png[place:place + 8])
        chunk = png[place + 8:place + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            assert depth == 8 and colour in (2, 6) and interlace == 0
            size = 3 if colour == 2 else 4
        elif kind == b"IDAT":
            data += chunk
        place += 12 + length
    raw = zlib.decompress(data)
    stride = width * size
    before = bytearray(stride)
    red = blue = 0
    for row in range(height):
        start = row * (stride + 1)
        method, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for n in range(stride):
            left = line[n - size] if n >= size else 0
            up = before[n]
            corner = before[n - size] if n >= size else 0
            if method == 1:
                line[n] = (line[n] + left) & 255
            elif method == 2:
                line[n] = (line[n] + up) & 255
            elif method == 3:
                line[n] = (line[n] + (left + up) // 2) & 255
            elif method == 4:
                guess = left + up - corner
                nearest = min((abs(guess - left), 0, left), (abs(guess - up), 1, up),
                              (abs(guess - corner), 2, corner))[2]
                line[n] = (line[n] + nearest) & 255
        for n in range(0, stride, size):
            r, g, b = line[n], line[n + 1], line[n + 2]
            if r > g + 40 and r > b + 40:
                red += 1
            elif b > g + 25 and b > r + 40:
                blue += 1
        before = line
    return red / (width * height), blue / (width * height)


class NoStatisticsTest(unittest.TestCase):
    """!
    @brief Running the tests in the browser sends no statistics of selenium.
    """

    def test_statistics_are_off(self):
        """!
        @brief The switch of Selenium Manager is set, also when the
        environment had it otherwise.
        """
        self.assertEqual("true", os.environ.get("SE_AVOID_STATS"))


@unittest.skipUnless(HAVE_SELENIUM and ALEXANDRIA, "selenium or ACT_ALEXANDRIA is missing")
class PageTest(unittest.TestCase):
    """!
    @brief A user loads a molecule and runs the four calculations.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Start the server in a thread and a browser without a window.
        """
        import act  # pylint: disable=import-outside-toplevel
        import uvicorn  # pylint: disable=import-outside-toplevel
        from act_gui.app import create_app  # pylint: disable=import-outside-toplevel
        from act_gui.settings import Settings  # pylint: disable=import-outside-toplevel
        from tests.test_alexandria import require_forcefield  # pylint: disable=import-outside-toplevel
        forcefield = require_forcefield()
        cls._executable = act.config.executable
        act.config.executable = ALEXANDRIA
        cls._tmp = tempfile.TemporaryDirectory()
        # The settings of the user go to a file of the test, and a small
        # program stands in for ssh: no test logs in anywhere
        from tests.test_cluster import FakeServer  # pylint: disable=import-outside-toplevel
        cls.cluster = FakeServer(Path(cls._tmp.name) / "cluster")
        cls.config = Path(cls._tmp.name) / "config" / "settings.json"
        cls.settings = Settings(data_dir=Path(cls._tmp.name), token="e2e-token",
                                config_file=cls.config, default_forcefield=forcefield,
                                ssh_program=str(cls.cluster.program),
                                work_dir=Path(cls._tmp.name) / "work")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        config = uvicorn.Config(create_app(cls.settings), host="127.0.0.1", port=cls.port,
                                log_level="error")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.05)
        options = Options()
        # Files that the page saves go to a directory of the test, without
        # a question and without the viewer for PDF files of the browser
        cls.downloads = Path(cls._tmp.name) / "downloads"
        cls.downloads.mkdir()
        options.set_preference("browser.download.folderList", 2)
        options.set_preference("browser.download.dir", str(cls.downloads.resolve()))
        options.set_preference("browser.download.useDownloadDir", True)
        options.set_preference("browser.download.alwaysOpenPanel", False)
        options.set_preference("browser.helperApps.neverAsk.saveToDisk",
                               "application/pdf,application/zip")
        options.set_preference("pdfjs.disabled", True)
        options.add_argument("-headless")
        options.add_argument("--width=1440")
        options.add_argument("--height=1000")
        cls.browser = webdriver.Firefox(options=options)
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Stop the browser and the server.
        """
        import act  # pylint: disable=import-outside-toplevel
        cls.browser.quit()
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        act.config.executable = cls._executable
        cls._tmp.cleanup()

    def wait(self, condition, seconds=60):
        """!
        @brief Wait until a condition on the page holds.
        @param condition A function of the browser that returns something true.
        @param seconds   The longest time to wait.
        @return What the function returned.
        """
        return WebDriverWait(self.browser, seconds).until(condition)

    def click_plot_point(self, number):
        """!
        @brief Click a point of the plot of a comparison, once the page
        stands still: it moves for a while to show what a click gave, and a
        click on a plot that moves misses its point.
        @param number The point, as the so-maniest that is drawn of the
        first series.
        @return The number of points that are drawn of that series.
        """
        script = self.browser.execute_script
        still, last = 0, None
        for _ in range(100):
            script("document.getElementById('evplot').scrollIntoView({ block: 'center' })")
            now = script("return window.scrollY")
            still = still + 1 if now == last else 0
            last = now
            if still >= 3:
                break
            time.sleep(0.1)
        place = script("""
            const svg = document.querySelector('#evplot svg'), box = svg.getBoundingClientRect();
            const scale = box.width / svg.viewBox.baseVal.width;
            const path = [...svg.querySelectorAll('g path')].filter(p => p.getAttribute('stroke-linecap') === 'round')[0];
            const points = path.getAttribute('d').slice(1).split('M').map(d => d.split('h')[0].trim().split(' ').map(Number));
            const [x, y] = points[arguments[0]];
            return [x * scale - box.width / 2, y * scale - box.height / 2, points.length];""", number)
        svg = self.browser.find_element(By.CSS_SELECTOR, "#evplot svg")
        ActionChains(self.browser).move_to_element_with_offset(
            svg, int(round(place[0])), int(round(place[1]))).click().perform()
        return place[2]

    def saved_pdf(self, button, name):
        """!
        @brief Press a button that saves a plot and check the file. Without
        plotXVG the button is not shown, and that is checked instead.
        @param button The identifier of the button.
        @param name   The name the file should get.
        """
        from act_gui import plots  # pylint: disable=import-outside-toplevel
        element = self.browser.find_element(By.ID, button)
        if not plots.available():
            self.assertFalse(element.is_displayed())
            return
        self.assertTrue(element.is_displayed())
        target = self.downloads / name
        if target.exists():
            target.unlink()
        element.click()
        self.confirm_save(name)

        def complete(_browser):
            return (target.is_file() and target.stat().st_size > 2000
                    and not list(self.downloads.glob("*.part")))
        self.wait(complete, 60)
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertEqual("", self.errors())
        self.assertEqual("Save as PDF", element.text)

    def text(self, selector):
        """!
        @brief The text of an element.
        @param selector The CSS selector.
        @return The text.
        """
        return self.browser.find_element(By.CSS_SELECTOR, selector).text

    def click(self, selector):
        """!
        @brief Click an element.
        @param selector The CSS selector.
        """
        self.browser.find_element(By.CSS_SELECTOR, selector).click()

    def shot(self, name):
        """!
        @brief Save a picture of the page, if pictures are asked for. The
        message that comes and goes at the bottom is not in the picture,
        which can then go into the manual as it is.
        @param name The name of the picture.
        """
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            self.browser.execute_script(
                "const t = document.getElementById('toast');"
                "t.classList.remove('on'); t.style.transition = 'none';")
            self.browser.save_screenshot(os.path.join(SHOTS, name + ".png"))
            self.browser.execute_script("document.getElementById('toast').style.transition = '';")

    def errors(self):
        """!
        @brief The error that the page shows above the workspace.
        @return The text, empty if there is none.
        """
        box = self.browser.find_element(By.ID, "alert")
        return "" if box.get_attribute("hidden") else box.text

    def open_page(self):
        """!
        @brief Open the page with the key, as the user does the first time.
        """
        self.browser.get(self.base + "/?token=e2e-token")
        self.wait(lambda b: "version" in b.find_element(By.ID, "status-text").text)

    def test_1_page_needs_the_key(self):
        """!
        @brief Without the key the page says that it is not connected.
        """
        self.browser.delete_all_cookies()
        self.browser.get(self.base + "/")
        self.wait(lambda b: b.find_element(By.ID, "status-text").text == "Not connected")
        self.assertIn("key", self.errors())

    def test_1b_logo(self):
        """!
        @brief The header has the logo of ACT, and the page its icon.
        """
        self.open_page()
        script = self.browser.execute_script
        self.wait(lambda b: script("const i = document.querySelector('.brand img.mark');"
                                   "return i.complete && i.naturalWidth > 0"))
        self.assertEqual(128, script("return document.querySelector('.brand img.mark').naturalWidth"))
        self.assertEqual(32, script("return document.querySelector('.brand img.mark').width"))
        status = self.browser.execute_async_script("const done = arguments[0];"
                        "fetch('/favicon.ico').then(r => done(r.status), () => done(0))")
        self.assertEqual(200, status)
        self.assertEqual("", self.errors())

    def test_2_molecule_workspace(self):
        """!
        @brief Load acetone and run the charges, the minimization, the
        normal modes and a simulation, each with its results on the page.
        """
        self.open_page()
        self.assertEqual("", self.errors())
        self.shot("01-start")
        # Load the molecule that is in the input line
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 10)
        self.assertEqual("", self.errors())
        chips = self.text("#molchips")
        self.assertIn("C3H6O", chips)
        self.assertIn("10 atoms and 10 shells", chips)
        self.assertIn("net charge 0 e", chips)
        # The viewer drew something: there is a canvas with a size
        canvas = self.wait(lambda b: b.find_element(By.CSS_SELECTOR, "#gl canvas"))
        self.assertGreater(canvas.size["width"], 300)
        # The charges add up to zero
        cells = self.browser.find_elements(By.CSS_SELECTOR, "#qtable tr.pick td.n")
        total = sum(float(c.text.replace("−", "-")) for c in cells)
        self.assertAlmostEqual(0.0, total, places=2)
        # Only the panel of the selected tab is shown
        self.assertTrue(self.browser.find_element(By.ID, "tab-charges").is_displayed())
        for other in ("tab-minimize", "tab-modes", "tab-simulate", "tab-openmm"):
            self.assertFalse(self.browser.find_element(By.ID, other).is_displayed(), other)
        self.shot("02-charges")
        # A row selects an atom
        self.click("#qtable tr.pick td")
        self.assertIn("sel", self.browser.find_element(
            By.CSS_SELECTOR, "#qtable tr.pick").get_attribute("class"))

        # Minimize
        self.click('#tasks button[data-tab="minimize"]')
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "min-pill").text == "Converged")
        self.assertEqual("", self.errors())
        self.assertRegex(self.text("#rmsd"), r"^0\.\d{3} Å$")
        self.assertIn("kJ/mol", self.text("#dE"))
        self.assertIn("Potential energy", self.text("#etable"))
        self.assertEqual("Minimized and original", self.text("#scene-title"))
        self.shot("03-minimize")

        # Normal modes
        self.click('#tasks button[data-tab="modes"]')
        self.click("#run-nma")
        self.wait(lambda b: b.find_element(By.ID, "nma-pill").text == "24 modes")
        self.assertEqual("", self.errors())
        self.assertEqual(24, len(self.browser.find_elements(By.CSS_SELECTOR, "#modetable tr.pick")))
        self.assertTrue(self.browser.find_elements(By.CSS_SELECTOR, "#irplot svg path"))
        # The style sheet shows this title in capitals
        self.assertIn("thermochemistry at 298.15 k", self.text("#thermo-title").lower())
        self.assertIn("Zero point energy", self.text("#thermo"))
        # A newer alexandria counts the rotatable bonds: acetone has none
        if self.browser.find_element(By.ID, "nma-sconf-box").is_displayed():
            self.assertIn("Standard entropy, conformation", self.text("#thermo"))
            self.assertIn("no rotatable bonds", self.text("#thermo-note"))
        else:
            self.assertEqual("", self.text("#thermo-note"))
        self.assertRegex(self.text("#scene-title"), r"^Vibration at \d+ cm⁻¹$")
        # Another mode
        self.click("#modetable tr.pick td")
        self.assertIn("sel", self.browser.find_element(
            By.CSS_SELECTOR, "#modetable tr.pick").get_attribute("class"))
        self.shot("04-modes")
        # The spectrum on paper, and as data
        self.saved_pdf("ir-pdf", "nma-ir.pdf")
        spectrum = self.saved_file("#ir-xvg", "nma-ir.xvg", "")
        points = [line.split() for line in spectrum.splitlines()
                  if line.strip() and line.lstrip()[0] not in "#@&"]
        self.assertGreater(len(points), 100)
        self.assertTrue(all(len(point) == 2 for point in points))
        # The wavenumbers from high to low, on the screen and on paper

        def tick(label):
            for text in self.browser.find_elements(By.CSS_SELECTOR, '#irplot svg text[text-anchor="middle"]'):
                if text.text == label:
                    return float(text.get_attribute("x"))
            self.fail("The spectrum has no tick %s" % label)
            return 0.0
        self.assertLess(tick("0"), tick("3000"))
        flip = self.browser.find_element(By.ID, "ir-flip")
        self.assertEqual("false", flip.get_attribute("aria-pressed"))
        flip.click()
        self.assertEqual("true", flip.get_attribute("aria-pressed"))
        self.assertGreater(tick("0"), tick("3000"))
        # The lines under the spectrum still select a mode
        self.click("#modetable tr.pick td")
        self.assertRegex(self.text("#scene-title"), r"^Vibration at \d+ cm⁻¹$")
        self.shot("04b-modes-reversed")
        self.saved_pdf("ir-pdf", "nma-ir-reversed.pdf")
        # The choice is remembered when the page is opened again
        self.assertEqual("1", self.browser.execute_script(
            "return localStorage.getItem('act-spectrum-reverse')"))
        flip.click()
        self.assertLess(tick("0"), tick("3000"))

        # Simulate
        self.click('#tasks button[data-tab="simulate"]')
        steps = self.browser.find_element(By.ID, "nsteps")
        steps.clear()
        steps.send_keys("400")
        # Nothing to save before there is a simulation
        self.assertFalse(self.browser.find_element(By.ID, "e-pdf").is_displayed())
        self.click("#run-sim")
        self.wait(lambda b: b.find_element(By.ID, "scene-title").text == "Trajectory")
        self.assertEqual("", self.errors())
        self.assertTrue(self.browser.find_elements(By.CSS_SELECTOR, "#eplot svg path"))
        self.assertIn("ps", self.text("#simtime"))
        self.click('#eseries button[data-v="T"]')
        self.assertIn("Temperature (K)", self.browser.find_element(
            By.CSS_SELECTOR, "#eplot svg").get_attribute("aria-label"))
        self.shot("05-simulate")
        # The plot on paper has the series that is on the screen
        self.saved_pdf("e-pdf", "simulate-e-TEMPERATURE.pdf")

    def test_2b_openmm_package(self):
        """!
        @brief The archive for OpenMM of the molecule that was loaded is
        saved, with the settings of the form.
        """
        import zipfile  # pylint: disable=import-outside-toplevel
        self.open_page()
        # Nothing to make before a molecule is loaded
        self.assertFalse(self.browser.find_element(By.ID, "run-omm").is_enabled())
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 10)
        self.click('#tasks button[data-tab="openmm"]')
        self.assertTrue(self.browser.find_element(By.ID, "tab-openmm").is_displayed())
        self.assertEqual("Structure", self.text("#scene-title"))
        steps = self.browser.find_element(By.ID, "omm-steps")
        steps.clear()
        steps.send_keys("2500")
        self.shot("05b-openmm")
        target = self.downloads / "act-openmm.zip"
        if target.exists():
            target.unlink()
        self.click("#run-omm")
        self.confirm_save("act-openmm.zip")
        self.wait(lambda b: b.find_element(By.ID, "omm-pill").text == "Saved")
        self.wait(lambda b: target.is_file() and not list(self.downloads.glob("*.part")))
        self.assertEqual("", self.errors())
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(5, len(archive.namelist()))
            self.assertIn("= 2500\n", archive.read("act-openmm/simulation.dat").decode())
            self.assertIn("<ForceField", archive.read("act-openmm/openmm.xml").decode())
            # The atoms of acetone; OpenMM adds the shells
            atoms = [line for line in archive.read("act-openmm/conf.pdb").decode().splitlines()
                     if line.startswith(("ATOM", "HETATM"))]
            self.assertEqual(10, len(atoms))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_2b2_forcefield_file_of_molecule(self):
        """!
        @brief The force field file for a molecule is opened with a button,
        is then the choice, and can be chosen again after another.
        """
        self.open_page()
        self.assertTrue(self.browser.find_element(By.ID, "ffopen").is_displayed())
        choice = Select(self.browser.find_element(By.ID, "ffsel"))
        self.assertFalse(self.browser.find_element(By.CSS_SELECTOR, '#ffsel option[value="upload"]').is_enabled())
        self.browser.find_element(By.ID, "fffile").send_keys(str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
        self.assertEqual("ACS-g1.xml", choice.first_selected_option.text)
        self.click("#load")
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "molchips").text)
        choice.select_by_value("default")
        self.click("#load")
        self.wait(lambda b: "ACS-g1.xml" not in b.find_element(By.ID, "molchips").text
                  and "force field" in b.find_element(By.ID, "molchips").text)
        choice.select_by_value("upload")
        self.click("#load")
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "molchips").text)
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_2b3_shells_sites_and_charge_distributions(self):
        """!
        @brief The shells and virtual sites of a molecule, and the
        distributions of its charges, are drawn in the viewer when they are
        switched on: for the structure, the minimized one, a vibration and
        a trajectory.
        """
        self.open_page()

        def key():
            return self.browser.execute_script(
                "const k = document.getElementById('xlegend');"
                "return k.hidden ? '' : [...k.children].filter(c => !c.hidden)"
                ".map(c => c.textContent.trim()).join(' | ')")

        def drawn(tab):
            self.wait(lambda b: b.find_element(By.ID, "xlegend").get_attribute("data-tab") == tab)
            return key()
        # Without shells and virtual sites there is nothing to switch on
        self.browser.find_element(By.ID, "fffile").send_keys(
            str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
        box = self.browser.find_element(By.ID, "smiles")
        box.clear()
        box.send_keys("O")
        self.click("#load")
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "molchips").text)
        self.assertFalse(self.browser.find_element(By.ID, "extras-label").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "clouds-label").is_displayed())
        self.assertEqual("", key())
        # The charges are Gaussian: one distribution on each atom
        self.click("#clouds")
        self.wait(lambda b: key() != "")
        self.assertEqual("3 charge distributions, radius 1/ζ", key())
        self.assertEqual("", self.errors())
        # Water with shells and three virtual sites
        self.browser.find_element(By.ID, "fffile").send_keys(
            str(Path(TESTDATA) / "forcefields" / "ACS-pg-vs3.xml"))
        self.click("#load")
        self.wait(lambda b: "ACS-pg-vs3.xml" in b.find_element(By.ID, "molchips").text)
        label = self.browser.find_element(By.ID, "extras-label")
        self.assertTrue(label.is_displayed())
        self.assertEqual("Shells and sites", label.text)
        # The distributions of the other force field are fetched by themselves
        self.wait(lambda b: "charge distribution" in key())
        self.assertNotIn("shell", key())
        self.click("#extras")
        found = drawn("charges")
        # The shells are relaxed: an arrow on each atom shows where its
        # shell went, magnified, since they move very little
        arrows = r", arrows: displacement ×\d+, at most 0\.\d{3} Å"

        def moved(text):
            """The largest displacement of a shell in Å that the key tells"""
            return float(re.search(r"at most (0\.\d{3}) Å", text).group(1))
        # One distribution on each atom, with that of its shell in it: the
        # halos of the shells are left out then
        self.assertRegex(found, "^3 shells" + arrows +
                         r" \| 3 virtual sites \| 3 charge distributions, radius 1/ζ$")
        self.assertGreater(moved(found), 0.001)
        self.assertLess(moved(found), 0.1)
        # The table has the charges of the cores and the shells, each with
        # the width of its distribution
        self.wait(lambda b: b.find_element(By.ID, "q-dist-note").is_displayed())
        heads = [h.text for h in self.browser.find_elements(By.CSS_SELECTOR, "#qtable th")]
        self.assertEqual(["Atom", "Type", "Charge (e)", "Core (e)", "1/ζ (Å)", "Shell (e)", "1/ζ (Å)"], heads)
        rows = self.browser.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")
        self.assertEqual(3, len(rows))
        cells = [c.text for c in rows[0].find_elements(By.CSS_SELECTOR, "td.n")]
        # Core and shell add up to the net charge of the oxygen
        self.assertAlmostEqual(float(cells[0].replace("−", "-")),
                               float(cells[1].replace("−", "-")) + float(cells[3].replace("−", "-")), delta=0.002)
        # A picked atom stays to be seen: solid, in its own colour, with its label in front
        self.click("#qtable tr.pick td")
        self.wait(lambda b: "sel" in b.find_element(By.CSS_SELECTOR, "#qtable tr.pick").get_attribute("class"))
        self.assertEqual("", self.errors())
        self.shot("02c2-picked-in-distributions")
        self.click("#qtable tr.pick td")
        self.assertEqual("", self.errors())
        self.shot("02c-sites-distributions")
        self.click("#clouds")
        found = drawn("charges")
        self.assertRegex(found, "^3 shells" + arrows + r" \| 3 virtual sites$")
        # The wall of this force field is at 0.2 Å, no shell is there
        self.assertNotIn("wall", found)
        self.shot("02b-shells-sites")
        # The minimized structure has them too, with its own displacements;
        # a vibration and a trajectory move, and have no arrows
        self.click('#tasks button[data-tab="minimize"]')
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "min-pill").text != "Minimizing…", 60)
        self.assertRegex(drawn("minimize"), "^3 shells" + arrows + r" \| 3 virtual sites$")
        found = "3 shells | 3 virtual sites"
        self.click('#tasks button[data-tab="modes"]')
        self.click("#run-nma")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#modetable tr.pick")) > 0, 60)
        self.assertEqual(found, drawn("modes"))
        self.click('#tasks button[data-tab="simulate"]')
        steps = self.browser.find_element(By.ID, "nsteps")
        steps.clear()
        steps.send_keys("200")
        self.click("#run-sim")
        self.wait(lambda b: b.find_element(By.ID, "run-sim").is_enabled()
                  and b.find_element(By.ID, "simbar").get_attribute("style").find("100%") >= 0, 60)
        self.assertEqual("", self.errors())
        self.assertEqual(found, drawn("simulate"))
        self.shot("02d-trajectory-with-shells")
        self.click("#clouds")
        self.wait(lambda b: key() == "3 virtual sites | 3 charge distributions, radius 1/ζ")
        # Switched off, the viewer has the atoms only
        self.click("#extras")
        self.click("#clouds")
        self.wait(lambda b: key() == "")
        # A force field that lets its shells go no further than 0.02 Å:
        # the shells of the carbons of ethanol, which would go further,
        # are held at that wall, which the key tells
        with tempfile.TemporaryDirectory() as tmp:
            text = (Path(TESTDATA) / "forcefields" / "ACS-pg1.xml").read_text(encoding="latin-1")
            start = text.index('<interaction type="POLARIZATION"')
            end = text.index(">", start) + 1
            near = Path(tmp) / "near-wall.xml"
            near.write_text(text[:end] + '\n    <option key="shellmaxdistance" value="0.002"/>'
                            + text[end:], encoding="latin-1")
            self.browser.find_element(By.ID, "fffile").send_keys(str(near))
            box = self.browser.find_element(By.ID, "smiles")
            box.clear()
            box.send_keys("CCO")
            self.click("#load")
            self.wait(lambda b: "near-wall.xml" in b.find_element(By.ID, "molchips").text)
        self.click('#tasks button[data-tab="charges"]')
        self.click("#extras")
        self.wait(lambda b: "wall" in key())
        self.assertEqual("", self.errors())
        found = drawn("charges")
        # The positions have three decimals, so a distance is known to 0.002 Å
        self.assertRegex(found, r"^9 shells, arrows: displacement ×50, at most 0\.0(19|2[012]) Å \| "
                         r"[1-9] shells? at the wall, 0\.020 Å from (its atom|their atoms)$")
        self.shot("02e-shells-at-the-wall")
        self.click("#extras")

    def test_2b3b_rotatable_bonds(self):
        """!
        @brief The thermochemistry of a flexible compound tells the number of
        rotatable bonds and the entropy that is added for them, in the normal
        mode analysis and in a simulation, and both can leave it out.
        """
        self.open_page()
        shown = lambda ident: self.browser.find_element(By.ID, ident).is_displayed()  # noqa: E731
        # 1-Butanol has two rotatable bonds
        box = self.browser.find_element(By.ID, "smiles")
        box.clear()
        box.send_keys("CCCCO")
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 15)
        self.click('#tasks button[data-tab="modes"]')
        if not shown("nma-sconf-box"):
            self.skipTest("This alexandria program does not count rotatable bonds")
        self.assertTrue(self.browser.find_element(By.ID, "nma-sconf").is_selected())

        def entropy(part):
            row = [line for line in self.text("#thermo").splitlines()
                   if line.startswith("Standard entropy, " + part)][0]
            return float(row.split()[3].replace("−", "-"))

        def modes():
            self.click("#run-nma")
            self.wait(lambda b: b.find_element(By.ID, "run-nma").is_enabled()
                      and b.find_element(By.ID, "nma-pill").text == "39 modes")
            self.assertEqual("", self.errors())

        modes()
        self.assertAlmostEqual(16.63, entropy("conformation"), places=2)
        total = entropy("total")
        note = self.text("#thermo-note")
        self.assertIn("The compound has 2 rotatable bonds", note)
        self.assertIn("the standard entropy includes 16.63 J/mol K", note)
        self.shot("04b-rotatable-bonds")
        # Without the entropy of the other conformations
        self.click("#nma-sconf")
        modes()
        self.assertEqual(0, entropy("conformation"))
        self.assertAlmostEqual(total - 16.63, entropy("total"), places=1)
        note = self.text("#thermo-note")
        self.assertIn("The compound has 2 rotatable bonds", note)
        self.assertIn("is not added", note)
        self.click("#nma-sconf")

        # A simulation: the choice comes with the thermochemistry
        self.click('#tasks button[data-tab="simulate"]')
        self.click('#ensemble button[data-v="nvt"]')
        self.assertTrue(shown("thermo-field"))
        if not self.browser.find_element(By.ID, "sim-thermo-on").is_selected():
            self.assertFalse(shown("sconf-field"))
            self.click("#sim-thermo-on")
        self.assertTrue(shown("sconf-field"))
        self.assertTrue(self.browser.find_element(By.ID, "sim-sconf").is_selected())
        for ident, value in (("nbeads", "1"), ("nsteps", "2000"), ("dt", "0.25")):
            field = self.browser.find_element(By.ID, ident)
            field.clear()
            field.send_keys(value)
        self.click("#run-sim")
        self.wait(lambda b: b.find_element(By.ID, "run-sim").is_enabled()
                  and b.find_element(By.ID, "simbar").get_attribute("style").find("100%") >= 0, 180)
        self.assertEqual("", self.errors())
        note = self.text("#sim-thermo-note")
        self.assertIn("The compound has 2 rotatable bonds", note)
        self.assertIn("include 16.629 J/mol K for its other conformations", note)
        # The entropy that was added is told, it is no quantity of the table
        self.assertNotIn("Conformational", self.text("#sim-thermo"))
        self.click("#sim-thermo-on")
        self.assertFalse(shown("sconf-field"))
        self.click('#ensemble button[data-v="nve"]')
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_2b3c_lowest_minimum_among_conformations(self):
        """!
        @brief The minimization and the normal mode analysis look for the
        lowest minimum among conformations when that is ticked, and tell
        what they found; the thermochemistry of a simulation does so unless
        it is switched off.
        """
        self.open_page()
        shown = lambda ident: self.browser.find_element(By.ID, ident).is_displayed()  # noqa: E731
        ticked = lambda ident: self.browser.find_element(By.ID, ident).is_selected()  # noqa: E731
        # A structure of 1-butanol of which the minimum is not the lowest one
        data = Path(TESTDATA)
        self.browser.find_element(By.ID, "fffile").send_keys(str(data / "forcefields" / "ACS-pg1.xml"))
        self.browser.find_element(By.ID, "molfile").send_keys(str(data / "molecules" / "1-butanol.pdb"))
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 15
                  and "ACS-pg1.xml" in b.find_element(By.ID, "molchips").text)
        self.click('#tasks button[data-tab="minimize"]')
        if not shown("min-conf-box"):
            self.skipTest("This alexandria program does not search conformations")
        self.assertFalse(ticked("min-conf"))

        def change():
            """The change in potential energy of the minimization, kJ/mol"""
            return float(self.text("#dE").split()[0].replace("−", "-"))

        # Without the search: the minimum next to the structure
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "min-pill").text == "Converged")
        self.assertEqual("", self.errors())
        self.assertEqual("", self.text("#min-conf-note"))
        first = change()
        self.click("#min-conf")
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "run-min").is_enabled()
                  and b.find_element(By.ID, "min-conf-note").text != "", 120)
        self.assertEqual("", self.errors())
        self.assertEqual("Converged", self.text("#min-pill"))
        note = self.text("#min-conf-note")
        self.assertRegex(note, r"^Search among conformations: \d+ conformations of \d+ minim(um|a), "
                               r"made by rotation around 3 bonds, were minimized\. ")
        self.assertRegex(note, r"The lowest minimum is 3\.\d\d kJ/mol below the minimum next to "
                               r"the structure that was given")
        # The shortest distances, with the atoms as the table of charges names them
        self.assertRegex(note, r"The shortest distance between two atoms without a bond or an angle "
                               r"between them is \d\.\d\d Å between [CHO]\d+ and [CHO]\d+ "
                               r"\(\d\.\d\d Å between [CHO]\d+ and [CHO]\d+ in the first minimum\); "
                               r"without hydrogens \d\.\d\d Å between [CO]\d+ and [CO]\d+ "
                               r"\(\d\.\d\d Å between [CO]\d+ and [CO]\d+ in the first minimum\)\.$")
        self.assertAlmostEqual(first - 3.6, change(), delta=0.15)
        self.shot("03b-minimize-conformations")
        # Without the search again the note is gone
        self.click("#min-conf")
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "run-min").is_enabled()
                  and b.find_element(By.ID, "min-conf-note").text == "")
        self.assertAlmostEqual(first, change(), delta=0.05)

        # The normal modes of the lowest minimum
        self.click('#tasks button[data-tab="modes"]')
        self.assertTrue(shown("nma-conf-box"))
        self.assertFalse(ticked("nma-conf"))
        self.click("#nma-conf")
        self.click("#run-nma")
        self.wait(lambda b: b.find_element(By.ID, "run-nma").is_enabled()
                  and b.find_element(By.ID, "nma-pill").text == "39 modes", 120)
        self.assertEqual("", self.errors())
        note = self.text("#nma-conf-note")
        self.assertIn("made by rotation around 3 bonds", note)
        self.assertRegex(note, r"The lowest minimum is 3\.\d\d kJ/mol below")
        self.click("#nma-conf")
        self.click("#run-nma")
        self.wait(lambda b: b.find_element(By.ID, "run-nma").is_enabled()
                  and b.find_element(By.ID, "nma-conf-note").text == "", 120)
        self.assertEqual("39 modes", self.text("#nma-pill"))

        # A simulation: the search comes with the thermochemistry, and is on
        self.click('#tasks button[data-tab="simulate"]')
        self.assertFalse(shown("sim-conf-field"))
        self.click('#ensemble button[data-v="nvt"]')
        if not ticked("sim-thermo-on"):
            self.assertFalse(shown("sim-conf-field"))
            self.click("#sim-thermo-on")
        self.assertTrue(shown("sim-conf-field"))
        self.assertTrue(ticked("sim-conf"))
        for ident, value in (("nbeads", "1"), ("nsteps", "2000"), ("dt", "0.25")):
            field = self.browser.find_element(By.ID, ident)
            field.clear()
            field.send_keys(value)
        self.click("#run-sim")
        self.wait(lambda b: b.find_element(By.ID, "run-sim").is_enabled()
                  and b.find_element(By.ID, "simbar").get_attribute("style").find("100%") >= 0, 300)
        self.assertEqual("", self.errors())
        self.assertRegex(self.text("#sim-thermo-note"),
                         r"A lower minimum was found, among the conformations or by a simulation: "
                         r"the thermochemistry is that of a minimum \d+\.\d\d kJ/mol below the one "
                         r"next to the structure that was given\.")
        self.click("#sim-thermo-on")
        self.assertFalse(shown("sim-conf-field"))
        self.click('#ensemble button[data-v="nve"]')
        self.assertFalse(shown("sim-conf-field"))
        self.assertEqual("", self.errors())

        # Water has nothing to turn
        box = self.browser.find_element(By.ID, "smiles")
        box.clear()
        box.send_keys("O")
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 3)
        self.click('#tasks button[data-tab="minimize"]')
        self.assertEqual("", self.text("#min-conf-note"))
        self.click("#min-conf")
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "run-min").is_enabled()
                  and b.find_element(By.ID, "min-conf-note").text != "")
        self.assertIn("There are no conformations to search", self.text("#min-conf-note"))
        self.click("#min-conf")
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_2b4_simulation_at_constant_temperature(self):
        """!
        @brief A simulation with beads: the thermochemistry of a compound next
        to that of the normal modes, and a dimer in a wall with its binding
        energy and the distribution of the distance.
        """
        self.open_page()
        self.click("#load")
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick"))
        self.click('#tasks button[data-tab="simulate"]')
        shown = lambda ident: self.browser.find_element(By.ID, ident).is_displayed()  # noqa: E731
        if not shown("sim-beads"):
            self.skipTest("This alexandria program has no simulations with beads")

        def fill(ident, value):
            box = self.browser.find_element(By.ID, ident)
            box.clear()
            box.send_keys(value)

        def run():
            self.click("#run-sim")
            self.wait(lambda b: b.find_element(By.ID, "run-sim").is_enabled()
                      and b.find_element(By.ID, "simbar").get_attribute("style").find("100%") >= 0, 120)
            self.assertEqual("", self.errors())

        # At constant energy there is nothing to choose
        for ident in ("nbeads-field", "rwall-field", "monomers-field", "thermo-field"):
            self.assertFalse(shown(ident), ident)
        self.assertEqual("", self.text("#sim-note"))
        self.click('#ensemble button[data-v="nvt"]')
        # One compound: beads and thermochemistry, no wall
        self.assertTrue(shown("nbeads-field"))
        self.assertTrue(shown("thermo-field"))
        self.assertFalse(shown("rwall-field"))
        self.assertFalse(shown("monomers-field"))
        self.assertIn("Classical dynamics with a thermostat", self.text("#sim-note"))
        fill("nbeads", "8")
        self.assertIn("ring polymer of 8 beads", self.text("#sim-note"))
        # The entropy of the other conformations is part of the thermochemistry
        self.assertFalse(shown("sconf-field"))
        self.click("#sim-thermo-on")
        self.assertIn("eight more simulations", self.text("#sim-note"))
        self.assertEqual(self.browser.find_element(By.ID, "nma-sconf-box").get_attribute("hidden") is None,
                         shown("sconf-field"))
        fill("nsteps", "2000")
        fill("dt", "0.25")
        run()
        self.assertTrue(shown("sim-results"))
        self.assertEqual("averages at 300 k with 8 beads", self.text("#sim-avg-title").lower())
        self.assertEqual("thermochemistry at 300 k and 1 bar", self.text("#sim-thermo-title").lower())
        averages = self.text("#sim-averages")
        for quantity in ("Potential energy", "Kinetic energy", "Total energy", "Spread of the beads"):
            self.assertIn(quantity, averages)
        self.assertIn("±", averages)
        self.assertNotIn("Distance", averages)
        self.assertNotIn("Binding", averages)
        self.assertTrue(shown("sim-thermo-box"))
        table = self.text("#sim-thermo")
        for quantity in ("Zero point energy", "Internal energy", "Enthalpy", "Heat capacity cV",
                         "Heat capacity cP", "Standard entropy", "Gibbs energy"):
            self.assertIn(quantity, table)
        self.assertIn("Harmonic", table)
        self.assertIn("J/mol K", table)
        note = self.text("#sim-thermo-note")
        self.assertIn("what harmonic oscillators lack with 8 beads", note)
        # A newer alexandria counts the rotatable bonds: acetone has none
        if shown("sconf-field"):
            self.assertIn("no rotatable bonds", note)
        else:
            self.assertNotIn("rotatable", note)
        self.assertIn("thermodynamic integration", note)
        self.assertIn("quantum effects", note)
        # A newer alexandria gives the zero point energy of the simulation
        # and the enthalpy of formation
        if "Enthalpy of formation" in table:
            self.assertIn("enthalpy of formation of the simulation", note)
            self.assertIn("separated atoms", note)
            row = [line for line in table.splitlines() if line.startswith("Zero point energy")][0]
            self.assertIn("±", row)
        self.assertFalse(shown("sim-hist-box"))
        # The spread of the beads can be plotted, a distance not
        self.assertTrue(shown("e-spread"))
        self.assertFalse(shown("e-distance"))
        self.click('#eseries button[data-v="RG"]')
        self.assertIn("Spread of the beads (nm)", self.browser.find_element(
            By.CSS_SELECTOR, "#eplot svg").get_attribute("aria-label"))
        self.shot("05b-simulate-thermochemistry")
        # The plot on paper has the column of the energy file for it
        self.saved_pdf("e-pdf", "simulate-e-RGYR.pdf")

        # A dimer: a wall and the binding energy, no thermochemistry
        self.browser.find_element(By.ID, "molfile").send_keys(
            str(Path(TESTDATA) / "molecules" / "water_dimer.pdb"))
        self.wait(lambda b: b.find_element(By.ID, "rwall-field").is_displayed())
        self.assertFalse(shown("sim-results"))
        self.assertTrue(shown("monomers-field"))
        self.assertFalse(shown("thermo-field"))
        self.assertIn("a wall keeps them together", self.text("#sim-note"))
        fill("nbeads", "4")
        fill("rwall", "0.6")
        self.click("#monomers")
        fill("temp", "100")
        fill("nsteps", "1000")
        run()
        averages = self.text("#sim-averages")
        for text in ("All compounds", "Compound 1", "Compound 2", "Distance", "Binding energy",
                     "Binding enthalpy"):
            self.assertIn(text, averages)
        self.assertIn("at the wall in", self.text("#sim-avg-note"))
        self.assertFalse(shown("sim-thermo-box"))
        self.assertTrue(shown("sim-hist-box"))
        self.assertTrue(self.browser.find_elements(By.CSS_SELECTOR, "#histplot svg path"))
        self.assertIn("Probability density", self.browser.find_element(
            By.CSS_SELECTOR, "#histplot svg").get_attribute("aria-label"))
        self.click('#histseries button[data-v="w"]')
        self.assertIn("Potential of mean force", self.browser.find_element(
            By.CSS_SELECTOR, "#histplot svg").get_attribute("aria-label"))
        self.assertTrue(shown("e-distance"))
        self.click('#eseries button[data-v="R"]')
        self.assertIn("Distance between the compounds (nm)", self.browser.find_element(
            By.CSS_SELECTOR, "#eplot svg").get_attribute("aria-label"))
        self.shot("05c-simulate-dimer")
        # Back at constant energy the series of the beads is gone
        self.click('#ensemble button[data-v="nve"]')
        self.assertFalse(shown("nbeads-field"))
        fill("nsteps", "200")
        run()
        self.assertFalse(shown("sim-results"))
        self.assertFalse(shown("e-distance"))
        self.assertIn("Potential energy", self.browser.find_element(
            By.CSS_SELECTOR, "#eplot svg").get_attribute("aria-label"))

    def test_2c_dimer_scan(self):
        """!
        @brief The interaction energy of a water dimer at three distances,
        with the atoms that are closest chosen; a click on a point shows the
        minimized dimer, and the energies can be saved.
        """
        self.open_page()
        # A single compound cannot be scanned
        self.click("#load")
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick"))
        self.click('#tasks button[data-tab="scan"]')
        self.assertIn("needs a structure of two compounds", self.text("#scan-note"))
        self.assertFalse(self.browser.find_element(By.ID, "run-scan").is_enabled())
        self.browser.find_element(By.ID, "molfile").send_keys(
            str(Path(TESTDATA) / "molecules" / "water_dimer.pdb"))
        self.wait(lambda b: "compounds of 3 and 3 atoms" in b.find_element(By.ID, "scan-note").text)
        # The closest atoms, a hydrogen of the first and the oxygen of the second
        first = Select(self.browser.find_element(By.ID, "scan-atom1"))
        second = Select(self.browser.find_element(By.ID, "scan-atom2"))
        self.assertEqual(["1", "2", "3"], [o.get_attribute("value") for o in first.options])
        self.assertEqual(["4", "5", "6"], [o.get_attribute("value") for o in second.options])
        self.assertEqual(("3", "4"), (first.first_selected_option.get_attribute("value"),
                                      second.first_selected_option.get_attribute("value")))
        for field, value in (("scan-rmin", "0.25"), ("scan-rmax", "0.35"), ("scan-step", "0.05")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.click("#run-scan")
        self.wait(lambda b: b.find_element(By.ID, "scan-pill").text in ("Done", "Failed"), 300)
        self.assertEqual("Done", self.text("#scan-pill"), self.errors())
        self.assertIn("3 distances", self.text("#scan-plotnote"))
        # A click on the point at the shortest distance shows that structure
        self.browser.execute_script("document.getElementById('scanplot').scrollIntoView({ block: 'center' })")
        place = self.browser.execute_script("""
            const svg = document.querySelector('#scanplot svg'), box = svg.getBoundingClientRect();
            const scale = box.width / svg.viewBox.baseVal.width;
            const path = [...svg.querySelectorAll('g path')].filter(p => p.getAttribute('stroke-linecap') === 'round')[0];
            const [x, y] = path.getAttribute('d').slice(1).split('h')[0].split(' ').map(Number);
            return [x * scale - box.width / 2, y * scale - box.height / 2];""")
        ActionChains(self.browser).move_to_element_with_offset(
            self.browser.find_element(By.CSS_SELECTOR, "#scanplot svg"),
            int(round(place[0])), int(round(place[1]))).click().perform()
        self.wait(lambda b: "Minimized at 0.250 nm" in b.find_element(By.ID, "scene-title").text)
        self.assertEqual("", self.errors())
        self.shot("05c-dimer-scan")
        # The minimized dimer has its shells, which can be shown
        self.browser.execute_script("window.scrollTo(0, 0)")
        self.assertEqual("Shells", self.text("#extras-label"))
        self.click("#extras")
        self.wait(lambda b: b.find_element(By.ID, "xl-nshells").text.startswith("6 shells"))
        # Where the shells of the minimized dimer went
        self.assertRegex(self.text("#xl-nshells"),
                         r"^6 shells, arrows: displacement ×\d+, at most 0\.\d{3} Å$")
        self.assertEqual("scan", self.browser.find_element(By.ID, "xlegend").get_attribute("data-tab"))
        self.assertEqual("", self.errors())
        self.shot("05d-dimer-scan-shells")
        self.click("#extras")
        saved = self.saved_file("#scan-xvg", "dimer-scan.xvg", "@")
        self.assertIn('legend "EPOT"', saved)
        self.assertEqual(3, len([line for line in saved.splitlines() if line and line[0] not in "#@"]))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_2d_second_virial(self):
        """!
        @brief The second virial coefficient of a water dimer with SPC/E at
        three temperatures, here; a single compound cannot have one.
        """
        self.open_page()
        self.click("#load")
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick"))
        self.click('#tasks button[data-tab="b2"]')
        self.assertIn("this structure has 1", self.text("#b2-note"))
        self.assertFalse(self.browser.find_element(By.ID, "run-b2").is_enabled())
        self.browser.find_element(By.ID, "fffile").send_keys(str(Path(TESTDATA) / "forcefields" / "SPCE.xml"))
        self.browser.find_element(By.ID, "molfile").send_keys(str(Path(TESTDATA) / "molecules" / "water_dimer.pdb"))
        self.wait(lambda b: b.find_element(By.ID, "run-b2").is_enabled())
        for field, value in (("b2-t1", "300"), ("b2-t2", "400"), ("b2-dt", "50"), ("b2-maxdimer", "16")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.click("#run-b2")
        self.wait(lambda b: b.find_element(By.ID, "b2-pill").text in ("Done", "Failed"), 300)
        self.assertEqual("Done", self.text("#b2-pill"), self.errors())
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#b2-table tbody tr')].map(r => r.cells[0].textContent)")
        self.assertEqual(["300", "350", "400"], rows)
        self.assertIn("3 temperatures", self.text("#b2-plotnote"))
        self.assertEqual(["Total", "Classical"], [g.text for g in self.browser.find_elements(
            By.CSS_SELECTOR, "#b2plot g.legend")])
        self.shot("05d-second-virial")
        saved = self.saved_file("#b2-xvg", "B2T.xvg", "")
        self.assertEqual(3, len([line for line in saved.splitlines()
                                 if line.strip() and line.lstrip()[0] not in "#@&"]))
        # The Mayer functions: a line for each temperature, the lowest and the highest named
        self.wait(lambda b: b.find_element(By.ID, "b2-mayer").is_displayed())
        self.assertEqual(["300 K", "400 K"], [g.text for g in self.browser.find_elements(
            By.CSS_SELECTOR, "#b2mayerplot g.legend")])
        self.assertEqual(3, len(self.browser.find_elements(
            By.CSS_SELECTOR, "#b2mayerplot svg > g[clip-path] > path")))
        self.assertIn("at 3 temperatures", self.text("#b2-mayernote"))
        # A calculation on this computer puts no files in the working directory
        self.assertEqual("", self.text("#b2-files"))
        self.browser.execute_script("document.getElementById('b2plot').scrollIntoView()")
        self.shot("05e-mayer-functions")
        saved = self.saved_file("#b2-mayer-xvg", "mayer.xvg", "")
        self.assertIn('legend "T = 350 K"', saved)

    def test_3_wrong_smiles_gives_a_message(self):
        """!
        @brief A string that is no molecule gives the message of the program.
        """
        self.open_page()
        box = self.browser.find_element(By.ID, "smiles")
        box.clear()
        box.send_keys("C(C")
        self.click("#load")
        self.wait(lambda b: not b.find_element(By.ID, "alert").get_attribute("hidden"))
        self.assertIn("SMILES", self.errors())
        self.shot("06-error")

    def test_4_no_messages_in_the_console(self):
        """!
        @brief The content security policy blocks nothing that the page needs.
        """
        self.open_page()
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 10)
        # A style attribute that the policy refused would leave the bars without width
        width = self.browser.execute_script(
            "return document.querySelector('#qtable .qbar i').style.width")
        self.assertTrue(width.endswith("%"))
        blocked = self.browser.execute_script(
            "return window.__cspViolations ? window.__cspViolations.length : 0")
        self.assertEqual(0, blocked)

    # --- the force field workspace ---

    def open_force_fields(self):
        """!
        @brief Open the page and go to the force field workspace.
        """
        self.open_page()
        self.click('#nav button[data-view="force-field"]')
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#g-types tbody tr")) > 50)
        self.assertEqual("", self.errors())

    def confirm_save(self, name, rename=None):
        """!
        @brief Answer the dialog in which the name of a file that is saved
        is chosen.
        @param name   The name the dialog should propose.
        @param rename Another name to type, None to take the one proposed.
        """
        self.wait(lambda b: b.find_element(By.ID, "save-dialog").get_attribute("open") is not None)
        box = self.browser.find_element(By.ID, "save-name")
        self.assertEqual(name, box.get_attribute("value"))
        if rename:
            box.clear()
            box.send_keys(rename)
        self.click('#save-form button[value="save"]')

    def confirm_cancel(self):
        """!
        @brief Cancel the dialog of a file that is saved: it closes, and no
        file is saved.
        """
        self.wait(lambda b: b.find_element(By.ID, "save-dialog").get_attribute("open") is not None)
        before = sorted(p.name for p in self.downloads.iterdir())
        self.click('#save-form button[value="cancel"]')
        self.wait(lambda b: b.find_element(By.ID, "save-dialog").get_attribute("open") is None)
        self.assertEqual(before, sorted(p.name for p in self.downloads.iterdir()))

    def zoomed_out_of_sight(self, target, ticks):
        """!
        @brief Zoom a plot far in and far out with the wheel, and drag the
        data out of sight: the plot keeps numbers on its axes, and its
        button Reset zoom shows all of it again.
        @param target The id of the element of the plot.
        @param ticks  The function that gives the numbers on the axes.
        """
        whole = ticks()

        def wheel(delta, times):
            self.browser.execute_script("""
                const host = document.getElementById(arguments[0]);
                for (let k = 0; k < arguments[2]; k++) {
                  const box = host.firstChild.getBoundingClientRect();
                  host.dispatchEvent(new WheelEvent("wheel", { deltaY: arguments[1], deltaMode: 0, bubbles: true,
                    cancelable: true, clientX: box.left + box.width / 2, clientY: box.top + box.height / 2 }));
                }""", target, delta, times)

        def numbers():
            return [float(t.replace("−", "-")) for t in ticks().split()
                    if t.replace("−", "-").replace(".", "", 1).lstrip("-").replace("e-", "", 1).isdigit()]
        reset = "#%s .plot-reset" % target
        for delta in (-100, 100):
            wheel(delta, 400)
            # Still numbers on the axes, which are finite and not all the same
            shown = numbers()
            self.assertGreaterEqual(len(shown), 4, ticks())
            self.assertNotIn("NaN", ticks())
            self.assertNotIn("Infinity", ticks())
            self.assertTrue(self.browser.find_element(By.CSS_SELECTOR, reset).is_displayed())
            self.click(reset)
            self.assertEqual(whole, ticks())
            self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, reset))
        # A touchpad sends many small turns: these zoom a little
        wheel(-2, 1)
        self.assertTrue(self.browser.find_element(By.CSS_SELECTOR, reset).is_displayed())
        self.click(reset)
        # Dragged far away, the data are out of sight; the button is there, and
        # a click on it is no drag and no click on a point
        host = self.browser.find_element(By.ID, target)
        self.browser.execute_script("arguments[0].scrollIntoView({ block: 'center' })", host)
        for _ in range(3):
            ActionChains(self.browser).move_to_element(host).click_and_hold().move_by_offset(
                -300, 120).release().perform()
        self.assertNotEqual(whole, ticks())
        self.assertTrue(self.browser.find_element(By.CSS_SELECTOR, reset).is_displayed())
        self.shot("plot-reset-%s" % target)
        self.click(reset)
        self.assertEqual(whole, ticks())
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, reset))
        self.assertEqual("", self.errors())

    def fits_the_window(self, box):
        """!
        @brief The page is not wider than the window, also with a box with
        long lines, such as the script of a job: the box scrolls sideways
        instead.
        @param box The id of the box.
        """
        sizes = self.browser.execute_script(
            "const page = document.documentElement, box = document.getElementById(arguments[0]);"
            "return [page.scrollWidth, page.clientWidth, box.scrollWidth, box.clientWidth];", box)
        self.assertLessEqual(sizes[0], sizes[1], "the page is wider than the window: %s" % sizes)
        return sizes

    def saved_file(self, selector, name, start, rename=None):
        """!
        @brief Press a button that saves a file, take or change the name
        that the dialog proposes, and check the file.
        @param selector The CSS selector of the button.
        @param name     The name the dialog should propose.
        @param start    What the file starts with.
        @param rename   Another name to type in the dialog, None to take the
        one that is proposed.
        @return The text of the file.
        """
        target = self.downloads / (rename or name)
        if target.exists():
            target.unlink()
        self.click(selector)
        self.confirm_save(name, rename)
        self.wait(lambda b: target.is_file() and target.stat().st_size > 0
                  and not list(self.downloads.glob("*.part")))
        text = target.read_text(errors="replace")
        self.assertTrue(text.startswith(start), text[:80])
        self.assertEqual("", self.errors())
        return text

    def parameter_rows(self):
        """!
        @brief The table of parameters as it is on the page.
        @return For each row the texts of its cells.
        """
        return self.browser.execute_script(
            "return [...document.querySelectorAll('#p-table tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")

    def show_parameters(self, interaction, find):
        """!
        @brief Choose what the table of parameters shows.
        @param interaction The interaction.
        @param find        The text that the types must contain.
        """
        Select(self.browser.find_element(By.ID, "p-filter")).select_by_value(interaction)
        box = self.browser.find_element(By.ID, "p-search")
        box.clear()
        box.send_keys(find)

    def test_5_generate_a_force_field(self):
        """!
        @brief A force field is made from choices in the form, saved, and
        one of its parameters is changed.
        """
        self.open_force_fields()
        self.assertTrue(self.browser.find_element(By.ID, "fftab-gen").is_displayed())
        for other in ("fftab-geom", "fftab-edit"):
            self.assertFalse(self.browser.find_element(By.ID, other).is_displayed(), other)
        selected = self.text("#g-ntypes")
        self.assertRegex(selected, r"^\d+ of \d+ selected$")
        self.shot("10-ff-start")
        # Without atom types there is nothing to make
        self.click("#g-none")
        self.assertTrue(self.text("#g-ntypes").startswith("0 of"))
        self.assertFalse(self.browser.find_element(By.ID, "run-gen").is_enabled())
        for name in ("hc", "c3", "o1", "cl"):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % name)
        self.assertTrue(self.text("#g-ntypes").startswith("4 of"))
        # Carbon gets a shell; the boxes of types that are not selected are off
        self.click('#g-types input[data-name="c3"][data-key="shell"]')
        self.assertFalse(self.browser.find_element(
            By.CSS_SELECTOR, '#g-types input[data-name="hw"][data-key="shell"]').is_enabled())
        # Another potential brings its own combination rules
        Select(self.browser.find_element(By.ID, "g-vdw")).select_by_value("LJ14_7")
        self.assertIn("Halgren", self.text("#g-vdwhelp"))
        rules = self.browser.execute_script(
            "return [...document.querySelectorAll('#g-vdwrules select')]"
            ".map(s => s.dataset.param + ':' + s.value)")
        self.assertEqual(["sigma:Volumetric", "epsilon:Geometric", "gamma:Arithmetic",
                          "delta:Arithmetic"], rules)
        self.browser.execute_script(
            "const s = document.querySelector('#g-vdwrules select[data-param=\"delta\"]');"
            "s.value = 'Geometric';")
        # The charge model with a second charge on each atom ticks those boxes
        self.click('#g-qmodel button[data-v="P+G"]')
        self.assertTrue(self.browser.find_element(
            By.CSS_SELECTOR, '#g-types input[data-name="cl"][data-key="vsite"]').is_selected())
        # The predefined virtual sites are chosen in the tab Virtual sites,
        # with what they are, the charge of a site and which of the sites
        # have Van der Waals parameters
        self.assertIn("None", self.text("#g-ownsites"))
        self.assertIn("have none", self.text("#g-vdwsites"))
        self.click("#g-tovsites")
        self.assertTrue(self.browser.find_element(By.ID, "fftab-vsite").is_displayed())
        self.assertEqual(7, len(self.browser.find_elements(By.CSS_SELECTOR, "#vs-files .vsfile")))
        self.assertIn("Kriz and van der Spoel", self.text("#vs-files"))
        self.assertFalse(self.browser.find_element(By.ID, "vs-exchange").is_enabled())
        self.assertFalse(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.assertEqual(("-4", "4"), tuple(self.browser.find_element(By.ID, name)
                                              .get_attribute("value")
                                              for name in ("vs-qmin", "vs-qmax")))

        def offered():
            return self.browser.execute_script(
                "return [...document.querySelectorAll('#vs-vdw label')]"
                ".map(l => l.textContent.trim())")
        # The second charges of the four atom types can have them as well
        self.assertEqual(["Second charges of the atoms (4)"], offered())
        self.click('#vs-files input[data-name="vsite2_halogen_sigma_holes"]')
        self.assertEqual("1 of 7", self.text("#vs-nfiles"))
        self.assertTrue(self.browser.find_element(By.ID, "vs-exchange").is_enabled())
        self.assertEqual(["v2f1", "v2cl1", "v2br1", "v2i1", "Second charges of the atoms (4)"],
                         offered())
        self.assertTrue(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.click('#vs-vdw input[data-site="v2cl1"]')
        # With a program that can do it, a site uses the parameters of an
        # atom type: the choice is only open while the site is ticked
        share = self.browser.find_elements(By.CSS_SELECTOR, '#vs-vdw select[data-share="v2i1"]')
        if share:
            self.assertFalse(share[0].is_enabled())
            self.click('#vs-vdw input[data-site="v2i1"]')
            self.assertTrue(share[0].is_enabled())
            self.assertEqual(["", "hc", "c3", "o1", "cl"],
                             [o.get_attribute("value") for o in Select(share[0]).options])
            Select(share[0]).select_by_value("cl")
        self.shot("11b-ff-predefined-sites")
        self.click('#fftabs button[data-tab="gen"]')
        self.assertIn("1 predefined set", self.text("#g-ownsites"))
        self.assertIn("Virtual sites: v2cl1", self.text("#g-vdwsites"))
        if share:
            self.assertIn("v2i1 (as cl)", self.text("#g-vdwsites"))
        self.shot("11-ff-choices")
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertFalse(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        chips = self.text("#ffchips")
        self.assertIn("New force field", chips)
        self.assertIn("polarizable", chips)
        self.assertNotIn("not polarizable", chips)
        made = self.text("#g-inter")
        self.assertIn("LJ14_7", made)
        self.assertIn("delta: Geometric", made)
        self.assertIn("VSITE2", made)
        self.assertIn("shell types 1", self.text("#g-facts"))
        self.browser.execute_script("document.getElementById('g-result').scrollIntoView()")
        self.shot("12-ff-generated")
        # The files
        saved = self.saved_file("#ff-save", "forcefield.xml", "<?xml")
        self.assertIn("<alexandria_chemistry>", saved)
        table = self.saved_file("#g-save-f", "atomtypes.csv", "#atomtype|")
        self.assertEqual(["v2f1", "v2cl1", "v2br1", "v2i1", "hc", "c3", "c3_s", "o1", "cl"],
                         [line.split("|")[0] for line in table.splitlines()[1:]])
        header = table.splitlines()[0].split("|")
        made_rows = {line.split("|")[0]: dict(zip(header, line.split("|")))
                     for line in table.splitlines()[1:]}
        # The charge of a site has either sign; only the site that was ticked
        # has Van der Waals parameters that are trained
        self.assertEqual(("-4", "4"), (made_rows["v2f1"][":q:min"], made_rows["v2f1"][":q:max"]))
        self.assertEqual(("Bounded", "Fixed"), (made_rows["v2cl1"]["VANDERWAALS:epsilon:mut"],
                                                made_rows["v2f1"]["VANDERWAALS:epsilon:mut"]))
        # The name that is proposed can be changed, and a save can be cancelled
        self.saved_file("#g-save-vs", "vsites.json", "{", rename="halogen-sites.json")
        self.click("#g-save-vs")
        self.confirm_cancel()
        self.assertEqual("", self.errors())

        # Its parameters, and a change of one of them
        self.click('#fftabs button[data-tab="edit"]')
        self.assertTrue(self.browser.find_element(By.ID, "fftab-edit").is_displayed())
        self.assertEqual("Valid", self.text("#v-pill"))
        self.assertIn("No problems found", self.text("#v-list"))
        self.show_parameters("ELECTRONEGATIVITYEQUALIZATION", "hc")
        rows = self.parameter_rows()
        self.assertEqual(["hc_z", "chi"], rows[0][:2])
        self.assertEqual(("4", "eV/e", "4", "12"), tuple(rows[0][2:6]))
        self.assertEqual("1 type", self.text("#p-count"))
        self.assertFalse(self.browser.find_element(By.ID, "p-edit").is_displayed())
        self.click("#p-table tbody tr.pick td")
        self.assertTrue(self.browser.find_element(By.ID, "p-edit").is_displayed())
        self.assertIn("hc_z", self.text("#p-what"))
        # Applying without a change does nothing
        self.click("#p-apply")
        self.wait(lambda b: "Nothing was changed" in b.find_element(By.ID, "toast").text)
        value = self.browser.find_element(By.ID, "p-val")
        value.clear()
        value.send_keys("6.25")
        self.shot("13-ff-edit")
        self.click("#p-apply")
        self.wait(lambda b: "(1 change)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        self.assertEqual("6.25", self.parameter_rows()[0][2])
        self.assertFalse(self.browser.find_element(By.ID, "p-edit").is_displayed())
        self.assertIn("6.25", self.saved_file("#ff-save", "forcefield.xml", "<?xml"))
        # Of a particle type the charge and its width can be changed, not the mass
        self.show_parameters("@particles", "c3_s")
        rows = self.parameter_rows()
        self.assertEqual("c3_s", rows[0][0])
        kinds = [row[1] for row in rows]
        picks = self.browser.execute_script(
            "return [...document.querySelectorAll('#p-table tbody tr')]"
            ".map(r => r.classList.contains('pick'))")
        self.assertEqual([kind != "mass" for kind in kinds], picks)
        self.assertIn("charge", kinds)
        self.browser.execute_script(
            "document.querySelectorAll('#p-table tbody tr')[arguments[0]].click()",
            kinds.index("charge"))
        self.assertTrue(self.browser.find_element(By.ID, "p-edit").is_displayed())
        self.assertIn("Particle type", self.text("#p-what"))
        low = self.browser.find_element(By.ID, "p-min")
        before = float(low.get_attribute("value"))
        low.clear()
        low.send_keys(str(before - 1.5))
        self.click("#p-apply")
        self.wait(lambda b: "(2 changes)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        charge = self.parameter_rows()[kinds.index("charge")]
        self.assertAlmostEqual(before - 1.5, float(charge[4].replace("\u2212", "-")), places=6)
        # A parameter that training does not change can be made one that it does
        self.show_parameters("VANDERWAALS", "v2f1")
        rows = self.parameter_rows()
        epsilon = [row[1] for row in rows].index("epsilon")
        self.assertEqual("Fixed", rows[epsilon][7])
        self.browser.execute_script(
            "document.querySelectorAll('#p-table tbody tr')[arguments[0]].click()", epsilon)
        self.assertIn("Training does not change", self.text("#p-note"))
        Select(self.browser.find_element(By.ID, "p-mut")).select_by_value("Bounded")
        self.assertIn("it will, within the bounds", self.text("#p-note"))
        self.click("#p-apply")
        self.wait(lambda b: "(3 changes)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        self.assertEqual("Bounded", self.parameter_rows()[epsilon][7])
        # Another choice of sites is told, and the force field is made again
        # from the tab where they are chosen
        self.click('#fftabs button[data-tab="vsite"]')
        self.assertFalse(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.click('#vs-vdw input[data-site="v2f1"]')
        self.assertTrue(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        low = self.browser.find_element(By.ID, "vs-qmin")
        low.clear()
        low.send_keys("-1.5")
        self.assertFalse(self.browser.find_element(By.ID, "vs-regeo-label").is_displayed())
        self.click("#vs-gen")
        self.wait(lambda b: b.find_element(By.ID, "vs-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertFalse(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.assertNotIn("change", self.text("#ffchips"))
        self.shot("12b-ff-sites-generated")
        self.click('#fftabs button[data-tab="gen"]')
        table = self.saved_file("#g-save-f", "atomtypes.csv", "#atomtype|")
        made_rows = {line.split("|")[0]: dict(zip(header, line.split("|")))
                     for line in table.splitlines()[1:]}
        self.assertEqual(("-1.5", "4"), (made_rows["v2f1"][":q:min"], made_rows["v2f1"][":q:max"]))
        self.assertEqual(("Bounded", "Bounded", "Fixed"),
                         tuple(made_rows[name]["VANDERWAALS:epsilon:mut"]
                               for name in ("v2cl1", "v2f1", "v2br1")))
        if share:
            # It has the Van der Waals parameters of chlorine, none of its own
            self.assertEqual(("cl", ""), (made_rows["v2i1"]["vdwtype"],
                                          made_rows["v2i1"]["VANDERWAALS:epsilon:mut"]))
        self.click('#fftabs button[data-tab="edit"]')
        self.show_parameters("@particles", "no such type")
        self.assertIn("No type", self.text("#p-empty"))

    def test_5b_virtual_sites_by_picking_atoms(self):
        """!
        @brief Atoms of a molecule are picked, a site is defined on them and
        a force field is made with it.
        """
        import json  # pylint: disable=import-outside-toplevel
        self.open_force_fields()
        self.click('#fftabs button[data-tab="vsite"]')
        self.assertTrue(self.browser.find_element(By.ID, "fftab-vsite").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "vs-add").is_enabled())
        box = self.browser.find_element(By.ID, "vs-smiles")
        box.clear()
        box.send_keys("CO")
        self.click("#vs-load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#vs-atoms tbody tr")) == 6)
        self.assertEqual("", self.errors())
        # The shells that the force field gives the molecule can be shown
        existing = self.browser.find_element(By.ID, "vs-existing-label")
        self.assertTrue(existing.is_displayed())
        self.assertEqual("Show the shells it has", existing.text)
        self.click("#vs-existing")
        self.assertEqual("", self.errors())
        self.shot("17b-ff-vsite-shells")
        self.click("#vs-existing")
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#vs-atoms tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual(["", "C1"], rows[0][:2])
        oxygen = [i for i, row in enumerate(rows) if row[1].startswith("O")][0]
        hydroxyl = [i for i, row in enumerate(rows) if row[1].startswith("H")
                    and rows[oxygen][1] in row[3].split(", ")][0]
        types = [rows[i][2] for i in (0, oxygen, hydroxyl)]

        def pick(i):
            self.browser.execute_script(
                "document.querySelectorAll('#vs-atoms tbody tr')[arguments[0]].cells[1].click()", i)

        def kinds():
            return [o.text for o in Select(self.browser.find_element(By.ID, "vs-kind")).options]

        def order(i):
            return self.browser.execute_script(
                "return document.querySelectorAll('#vs-atoms tbody tr')[arguments[0]]"
                ".cells[0].textContent", i)
        # Two atoms: a site on their line
        pick(oxygen)
        self.assertEqual([], kinds())
        pick(0)
        self.assertEqual(["VSITE2", "VSITE2FD"], kinds())
        self.assertIn("line", self.text("#vs-help"))
        self.assertEqual(["vs2a"], [e.text for e in self.browser.find_elements(
            By.CSS_SELECTOR, "#vs-params .name")])
        # A third atom: sites in or out of the plane. An atom that is
        # picked again is let go of.
        pick(hydroxyl)
        self.assertEqual(["1", "2", "3"], [order(i) for i in (oxygen, 0, hydroxyl)])
        self.assertEqual(["VSITE3S", "VSITE3", "VSITE3FD", "VSITE3FAD", "VSITE3OUTS", "VSITE3OUT"],
                         kinds())
        pick(0)
        self.assertEqual(["1", "", "2"], [order(i) for i in (oxygen, 0, hydroxyl)])
        self.click("#vs-clear")
        self.assertEqual([], kinds())
        # The lone pairs of the oxygen: carbon, oxygen in the middle, hydrogen
        for atom in (0, oxygen, hydroxyl):
            pick(atom)
        # The default force field has a hydrogen type that a new force field
        # has not: one of its own is proposed, and the user chooses another
        choice = Select(self.browser.find_element(
            By.CSS_SELECTOR, '#vs-atoms select[data-atom="%d"]' % hydroxyl))
        self.assertEqual("hc", choice.first_selected_option.text)
        self.assertIn("ho", [o.text for o in choice.options])
        self.assertNotIn("c3", [o.text for o in choice.options])
        choice.select_by_value("ho")
        # Choosing a type does not let go of the atom
        self.assertEqual("3", order(hydroxyl))
        types = [types[0], types[1], "ho"]
        Select(self.browser.find_element(By.ID, "vs-kind")).select_by_value("VSITE3OUTS")
        self.assertEqual(["vs3outs_a", "vs3outs_c"], [e.text for e in self.browser.find_elements(
            By.CSS_SELECTOR, "#vs-params .name")])
        low = self.browser.find_element(
            By.CSS_SELECTOR, '#vs-params input[data-name="vs3outs_a"][data-part="min"]')
        low.clear()
        low.send_keys("-0.3")
        name = self.browser.find_element(By.ID, "vs-type")
        name.clear()
        name.send_keys("not a name")
        self.click("#vs-add")
        self.wait(lambda b: "name of the site type" in b.find_element(By.ID, "toast").text)
        name.clear()
        name.send_keys("v3lp")
        self.shot("17-ff-vsite")
        self.click("#vs-add")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#vs-list li button")) == 1)
        listed = self.text("#vs-list")
        self.assertIn("v3lp · VSITE3OUTS · %s" % ", ".join(t + "_b" for t in types), listed)
        self.assertIn("vs3outs_a −0.3 to 0.4", listed)
        saved = json.loads(self.saved_file("#vs-save", "vsites.json", "{"))
        self.assertEqual([{"type": "v3lp", "interaction": "VSITE3OUTS",
                           "atoms": [t + "_b" for t in types],
                           "parameters": {"vs3outs_a": {"min": -0.3, "max": 0.4},
                                          "vs3outs_c": {"min": -12, "max": 12}}}],
                         saved["virtual_sites"])
        # The force field is made with it, if it has the types of these atoms
        self.click('#fftabs button[data-tab="gen"]')
        self.assertIn("1 of your own", self.text("#g-ownsites"))
        self.assertNotIn("predefined", self.text("#g-ownsites"))
        self.click("#g-none")
        for atomtype in sorted(set(types) | {"hc"}):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % atomtype)
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text in ("Done", "Failed"))
        self.assertEqual("", self.errors())
        self.assertIn("VSITE3OUTS", self.text("#g-inter"))
        self.assertIn("v3lp", self.saved_file("#g-save-vs", "vsites.json", "{"))
        # Without one of its atom types the site cannot be made, which is said
        self.click('#g-types input[data-name="%s"][data-key="on"]' % types[1])
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text == "Failed")
        self.assertIn("v3lp", self.errors())
        self.assertIn("not the bond type", self.errors())
        # Taking the site off the list
        self.click('#fftabs button[data-tab="vsite"]')
        self.click("#vs-list li button")
        self.assertIn("None yet", self.text("#vs-list"))
        self.assertFalse(self.browser.find_element(By.ID, "vs-save").is_displayed())
        # Sites of a file, as this page saves them and gen_ff -vs reads them
        sites = [{"type": "v2f1", "interaction": "VSITE2", "atoms": ["f_b", "hf_b"],
                  "parameters": {"vs2a": {"min": -1, "max": 0.5}}},
                 {"type": "v3ow", "interaction": "VSITE3OUTS", "atoms": ["hw_b", "ow_b", "hw_b"],
                  "parameters": {"vs3outs_a": {"min": -0.3, "max": 0.3},
                                 "vs3outs_c": {"min": -12, "max": 12}}}]
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "my-sites.json"
            good.write_text(json.dumps({"description": "Two sites", "virtual_sites": sites}))
            chooser = self.browser.find_element(By.ID, "vs-file")
            chooser.send_keys(str(good))
            self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#vs-list li button")) == 2)
            self.assertEqual("", self.errors())
            listed = self.text("#vs-list")
            self.assertIn("v2f1 · VSITE2 · f_b, hf_b · vs2a −1 to 0.5", listed)
            self.assertIn("v3ow · VSITE3OUTS · hw_b, ow_b, hw_b", listed)
            self.assertTrue(self.browser.find_element(By.ID, "vs-save").is_displayed())
            # The same file again adds nothing
            chooser.send_keys(str(good))
            self.wait(lambda b: "were there already" in b.find_element(By.ID, "toast").text)
            self.assertEqual(2, len(self.browser.find_elements(By.CSS_SELECTOR,
                                                               "#vs-list li button")))
            # What is no file with sites is told, and changes nothing
            wrong = {"no-list.json": json.dumps({"sites": sites}),
                     "no-json.json": "<vsites/>",
                     "kind.json": json.dumps({"virtual_sites": [dict(sites[0],
                                                                     interaction="VSITE9")]}),
                     "atoms.json": json.dumps({"virtual_sites": [dict(sites[0],
                                                                      atoms=["f_b"])]}),
                     "bounds.json": json.dumps({"virtual_sites": [dict(
                         sites[0], parameters={"vs2a": {"min": 2, "max": 1}})]})}
            for name, text in wrong.items():
                bad = Path(tmp) / name
                bad.write_text(text)
                chooser.send_keys(str(bad))
                self.wait(lambda b, name=name: name in self.errors())
                self.assertIn("could not be read", self.errors())
            self.assertEqual(2, len(self.browser.find_elements(By.CSS_SELECTOR,
                                                               "#vs-list li button")))

    def test_5b2_second_charges_of_a_charge_model(self):
        """!
        @brief The charge model with a second charge on every atom ticks the
        boxes of the second charges; another model puts back what was
        chosen before (issue 58 of ACT-GUI).
        """
        self.open_force_fields()
        self.click('#fftabs button[data-tab="gen"]')
        self.click('#g-qmodel button[data-v="GAUSSIAN"]')
        self.click("#g-none")
        for name in ("hc", "c3", "cl"):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % name)

        def second():
            return {name: self.browser.find_element(
                By.CSS_SELECTOR, '#g-types input[data-name="%s"][data-key="vsite"]' % name).is_selected()
                for name in ("hc", "c3", "cl")}
        # One of the types with a second charge of its own
        self.click('#g-types input[data-name="cl"][data-key="vsite"]')
        self.assertEqual({"hc": False, "c3": False, "cl": True}, second())
        self.click('#g-qmodel button[data-v="P+G"]')
        self.assertEqual({"hc": True, "c3": True, "cl": True}, second())
        # Choosing it again changes nothing
        self.click('#g-qmodel button[data-v="P+G"]')
        self.assertEqual({"hc": True, "c3": True, "cl": True}, second())
        self.click('#g-qmodel button[data-v="POINT"]')
        self.assertEqual({"hc": False, "c3": False, "cl": True}, second())
        # Another model keeps them
        self.click('#g-qmodel button[data-v="SLATER"]')
        self.assertEqual({"hc": False, "c3": False, "cl": True}, second())
        self.assertEqual("", self.errors())
        # As the tests after this one expect it
        self.click('#g-types input[data-name="cl"][data-key="vsite"]')
        self.click('#g-qmodel button[data-v="GAUSSIAN"]')

    def test_5c_fixed_parameters(self):
        """!
        @brief Parameters of a file, as actgui read them, are fixed at their
        value in the force field that is made; a file that is not one is
        told, and a parameter that a type does not have stops the generator.
        """
        self.open_force_fields()
        self.click('#fftabs button[data-tab="gen"]')
        # Without the sites of the test before
        self.click('#fftabs button[data-tab="vsite"]')
        while self.browser.find_elements(By.CSS_SELECTOR, "#vs-list li button"):
            self.click("#vs-list li button")
        self.click('#fftabs button[data-tab="gen"]')
        self.click("#g-none")
        for name in ("hc", "c3"):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % name)
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "fixed.csv"
            good.write_text("# interaction|potential|atomtype|parameter|value|unit\n"
                            "VANDERWAALS|WANG_BUCKINGHAM|c3|sigma|0.35|nm\n"
                            "VANDERWAALS|WANG_BUCKINGHAM|oh|sigma|0.3|nm\n")
            chooser = self.browser.find_element(By.ID, "g-fixed-file")
            chooser.send_keys(str(good))
            self.wait(lambda b: "fixed.csv: 2 parameters" in b.find_element(By.ID, "g-fixed").text)
            self.assertEqual("", self.errors())
            # What is no such file is told, and changes nothing
            bad = Path(tmp) / "bad.csv"
            bad.write_text("VANDERWAALS|WANG_BUCKINGHAM|c3|sigma|small|nm\n")
            chooser.send_keys(str(bad))
            self.wait(lambda b: "bad.csv" in self.errors())
            self.assertIn("not a number", self.errors())
            self.assertEqual(1, len(self.browser.find_elements(By.CSS_SELECTOR, "#g-fixed li")))
            self.click("#run-gen")
            self.wait(lambda b: b.find_element(By.ID, "gen-pill").text in ("Done", "Failed"))
            self.assertEqual("", self.errors())
            table = self.saved_file("#g-save-f", "atomtypes.csv", "#atomtype|")
            lines = table.splitlines()
            header = lines[0].split("|")
            rows = {line.split("|")[0]: dict(zip(header, line.split("|"))) for line in lines[1:]}
            self.assertEqual(["hc", "c3"], list(rows))
            self.assertEqual(("0.35", "0.35", "Fixed"),
                             tuple(rows["c3"]["VANDERWAALS:sigma:" + k] for k in ("min", "max", "mut")))
            self.assertEqual("Bounded", rows["hc"]["VANDERWAALS:sigma:mut"])
            # The force field has it so
            self.click('#fftabs button[data-tab="edit"]')
            self.show_parameters("VANDERWAALS", "c3")
            # Only c3 is shown, its name is on its first row
            self.wait(lambda b: self.parameter_rows() and self.parameter_rows()[0][0] == "c3")
            sigma = [r for r in self.parameter_rows() if r[1] == "sigma"][0]
            self.assertEqual("0.35", sigma[2])
            self.assertIn("Fixed", sigma)
            # It can be given back to the training, which needs room for it
            index = [r[1] for r in self.parameter_rows()].index("sigma")
            self.browser.execute_script(
                "document.querySelectorAll('#p-table tbody tr')[arguments[0]].click()", index)
            Select(self.browser.find_element(By.ID, "p-mut")).select_by_value("Bounded")
            self.assertIn("minimum and the maximum are the same", self.text("#p-note"))
            for name, value in (("p-min", "0.3"), ("p-max", "0.4")):
                box = self.browser.find_element(By.ID, name)
                box.clear()
                box.send_keys(value)
            self.assertIn("it will, within the bounds", self.text("#p-note"))
            self.click("#p-apply")
            self.wait(lambda b: "(1 change)" in b.find_element(By.ID, "ffchips").text)
            self.assertEqual("", self.errors())
            sigma = self.parameter_rows()[index]
            self.assertEqual(("0.35", "0.3", "0.4", "Bounded"),
                             (sigma[2], sigma[4], sigma[5], sigma[7]))
            # A parameter that the type does not have
            self.click('#fftabs button[data-tab="gen"]')
            other = Path(tmp) / "kappa.csv"
            other.write_text("VANDERWAALS|WANG_BUCKINGHAM|hc|kappa|1|nm\n")
            chooser.send_keys(str(other))
            self.wait(lambda b: "kappa.csv: 1 parameter" in b.find_element(By.ID, "g-fixed").text)
            self.click("#run-gen")
            self.wait(lambda b: b.find_element(By.ID, "gen-pill").text == "Failed")
            self.assertIn("kappa", self.errors())
        # Taking the files off the list
        while self.browser.find_elements(By.CSS_SELECTOR, "#g-fixed li button"):
            self.click("#g-fixed li button")
        self.assertEqual("", self.text("#g-fixed"))

    def test_5d_force_constants_of_the_shells(self):
        """!
        @brief A force field is made with a fixed force constant of its
        shells, from which the charge of the shell follows; the edit tab
        shows it, releases it and fixes it again with alpha following.
        """
        self.open_force_fields()
        # Without the sites of the tests before
        self.click('#fftabs button[data-tab="vsite"]')
        while self.browser.find_elements(By.CSS_SELECTOR, "#vs-list li button"):
            self.click("#vs-list li button")
        self.click('#fftabs button[data-tab="gen"]')
        self.click("#g-none")
        for name in ("hc", "c3"):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % name)
        self.click('#g-types input[data-name="c3"][data-key="shell"]')
        # The field of the force constant is only there if it is fixed
        self.assertFalse(self.browser.find_element(By.ID, "g-kshell-field").is_displayed())
        Select(self.browser.find_element(By.ID, "g-kshell-follows")).select_by_value("charge")
        self.assertTrue(self.browser.find_element(By.ID, "g-kshell-field").is_displayed())
        self.browser.find_element(By.ID, "g-kshell").send_keys("300000")
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text in ("Done", "Failed"))
        self.assertEqual("", self.errors())
        self.assertEqual("Done", self.text("#gen-pill"))
        # The edit tab tells how it is
        self.click('#fftabs button[data-tab="edit"]')
        self.assertTrue(self.browser.find_element(By.ID, "k-card").is_displayed())
        self.assertIn("c3_s: 300000 kJ/mol nm², the charge follows", self.text("#k-state"))
        self.assertEqual(["c3_s"], self.browser.execute_script(
            "return [...document.querySelectorAll('#k-types input')].map(b => b.dataset.name)"))
        self.assertTrue(self.browser.find_element(By.ID, "k-apply").is_enabled())
        self.shot("13b-ff-shells")
        # Released, there is no force constant to give
        Select(self.browser.find_element(By.ID, "k-action")).select_by_value("release")
        self.assertFalse(self.browser.find_element(By.ID, "k-value-field").is_displayed())
        self.click("#k-apply")
        self.wait(lambda b: "(1 change)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        self.assertIn("Each force constant follows", self.text("#k-state"))
        # Fixed again, at another value, with the polarizability following
        Select(self.browser.find_element(By.ID, "k-action")).select_by_value("alpha")
        self.assertTrue(self.browser.find_element(By.ID, "k-value-field").is_displayed())
        self.browser.find_element(By.ID, "k-value").send_keys("500000")
        self.click("#k-apply")
        self.wait(lambda b: "(2 changes)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        self.assertIn("c3_s: 500000 kJ/mol nm², the polarizability follows", self.text("#k-state"))
        self.show_parameters("POLARIZATION", "c3_s")
        alpha = [r for r in self.parameter_rows() if r[1] == "alpha"][0]
        self.assertIn("Dependent", alpha)
        # A force field without shells has no such card
        self.click('#fftabs button[data-tab="gen"]')
        self.click('#g-types input[data-name="c3"][data-key="shell"]')
        Select(self.browser.find_element(By.ID, "g-kshell-follows")).select_by_value("no")
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text in ("Done", "Failed"))
        self.click('#fftabs button[data-tab="edit"]')
        self.assertFalse(self.browser.find_element(By.ID, "k-card").is_displayed())

    def test_5e_cross_term_angles(self):
        """!
        @brief The functions for angles that the program has can be chosen,
        the harmonic angle first. A force field is made with the cross terms
        of the bonds and the angle, if the program has them.
        """
        self.open_force_fields()
        self.click('#fftabs button[data-tab="gen"]')
        choice = Select(self.browser.find_element(By.ID, "g-angles"))
        offered = [o.get_attribute("value") for o in choice.options]
        self.assertEqual(["HARMONIC_ANGLES", "UREY_BRADLEY_ANGLES"], offered[:2])
        self.assertEqual("HARMONIC_ANGLES", choice.first_selected_option.get_attribute("value"))
        if "CROSS_BOND_ANGLES" not in offered:
            self.skipTest("This alexandria has no CROSS_BOND_ANGLES")
        self.click("#g-none")
        for name in ("hc", "c3"):
            self.click('#g-types input[data-name="%s"][data-key="on"]' % name)
        choice.select_by_value("CROSS_BOND_ANGLES")
        try:
            self.click("#run-gen")
            self.wait(lambda b: b.find_element(By.ID, "gen-pill").text in ("Done", "Failed"))
            self.assertEqual("", self.errors())
            self.assertEqual("Done", self.text("#gen-pill"))
            functions = dict(self.browser.execute_script(
                "return [...document.querySelectorAll('#g-inter tbody tr')]"
                ".map(r => [r.cells[0].textContent, r.cells[1].textContent])"))
            self.assertEqual("CROSS_BOND_ANGLES", functions["ANGLES"])
            self.assertEqual("LINEAR_ANGLES", functions["LINEAR_ANGLES"])
            self.shot("13c-ff-cross-term-angles")
        finally:
            # The tests after this one make force fields with harmonic angles
            Select(self.browser.find_element(By.ID, "g-angles")).select_by_value(
                "HARMONIC_ANGLES")

    def test_6_change_a_force_field_and_use_it(self):
        """!
        @brief The default force field is opened, one parameter is fixed,
        and the molecule workspace computes with the result.
        """
        self.open_force_fields()
        self.click("#ff-default")
        self.wait(lambda b: "particle types" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        # The default cannot be saved: the user did not change it
        self.assertFalse(self.browser.find_element(By.ID, "ff-save").is_displayed())
        self.click('#fftabs button[data-tab="edit"]')
        self.show_parameters("VANDERWAALS", "")
        rows = self.parameter_rows()
        self.assertGreater(len(rows), 10)
        target = [row for row in rows if row[7] == "Bounded"][0]
        index = rows.index(target)
        self.browser.execute_script(
            "document.querySelectorAll('#p-table tbody tr')[arguments[0]].click()", index)
        Select(self.browser.find_element(By.ID, "p-mut")).select_by_value("Fixed")
        self.click("#p-apply")
        self.wait(lambda b: "(1 change)" in b.find_element(By.ID, "ffchips").text)
        self.assertEqual("", self.errors())
        self.assertEqual("Fixed", self.parameter_rows()[index][7])
        self.assertTrue(self.browser.find_element(By.ID, "ff-save").is_displayed())
        self.shot("14-ff-default-changed")
        # Compared with the default: the one parameter that is fixed now
        self.click('#fftabs button[data-tab="diff"]')
        self.assertFalse(self.browser.find_element(By.ID, "fd-result").is_displayed())
        self.click("#run-diff")
        self.wait(lambda b: b.find_element(By.ID, "fd-pill").text == "Done")
        self.assertEqual("", self.errors())

        def chips():
            return self.browser.execute_script(
                "return [...document.querySelectorAll('#fd-chips .chip')].map(c => c.textContent)")

        def differences():
            return self.browser.execute_script(
                "return [...document.querySelectorAll('#fd-table tbody tr')]"
                ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual(["another value 0", "only other bounds or training 1"], chips()[:2])
        self.assertEqual("0", chips()[2].split()[-1])
        self.assertEqual("0", chips()[3].split()[-1])
        self.assertGreater(int(chips()[4].split()[-1]), 100)
        found = differences()
        self.assertEqual(1, len(found))
        self.assertEqual(("VANDERWAALS", target[0] or found[0][1], target[1]), tuple(found[0][:3]))
        self.assertEqual(found[0][3], found[0][4])
        self.assertEqual("", found[0][5])
        self.assertEqual("training: Bounded and Fixed", found[0][7])
        self.shot("14b-ff-compared")
        if os.path.isdir(TESTDATA):
            # With another force field, of which the file is chosen with a
            # button, and then is the choice
            self.assertTrue(self.browser.find_element(By.ID, "fd-open").is_displayed())
            self.browser.find_element(By.ID, "fd-file").send_keys(
                str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
            self.assertEqual("upload", Select(self.browser.find_element(
                By.ID, "fd-other")).first_selected_option.get_attribute("value"))
            self.assertEqual("ACS-g1.xml", self.text('#fd-other option[value="upload"]'))
            self.click("#run-diff")
            self.wait(lambda b: b.find_element(By.ID, "fd-pill").text == "Done")
            self.assertEqual("", self.errors())
            self.assertIn("only in ACS-g1.xml", chips()[2])
            listed = len(differences())
            only = int(chips()[2].split()[-1]) + int(chips()[3].split()[-1])
            self.assertGreater(only, 0)
            self.click("#fd-all")
            self.assertEqual(min(500, listed + only), len(differences()))
            self.click("#fd-all")
        # In the molecule workspace
        self.click('#nav button[data-view="molecule"]')
        choice = self.browser.find_element(By.CSS_SELECTOR, '#ffsel option[value="workspace"]')
        self.assertIn("(1 change)", choice.text)
        Select(self.browser.find_element(By.ID, "ffsel")).select_by_value("workspace")
        self.click("#load")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#qtable tr.pick")) == 10)
        self.assertEqual("", self.errors())
        self.assertIn("(1 change)", self.text("#molchips"))
        self.click('#tasks button[data-tab="minimize"]')
        self.click("#run-min")
        self.wait(lambda b: b.find_element(By.ID, "min-pill").text == "Converged")
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_7c_structure_of_a_value_with_virtual_sites(self):
        """!
        @brief With a force field that puts a virtual site on bromine, the
        structure of the bond length of hydrogen bromide marks bromine and
        hydrogen, the atoms of the molprop file.
        """
        data = Path(TESTDATA)
        self.open_force_fields()
        self.click('#fftabs button[data-tab="geom"]')
        self.browser.find_element(By.ID, "ff-openfile").send_keys(
            str(data / "forcefields" / "ACS-pg-vs2.xml"))
        self.wait(lambda b: "ACS-pg-vs2.xml" in b.find_element(By.ID, "ffchips").text)
        self.browser.find_element(By.ID, "mp-file").send_keys(str(data / "molprop" / "hbr-vsite.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mp-name").text == "hbr-vsite.xml")
        self.click("#run-geo")
        self.wait(lambda b: b.find_element(By.ID, "geo-pill").text == "Done")
        self.assertEqual("1", self.text("#geo-ncomp"))
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#geoplot svg"))
        self.assertEqual("br_b~h_b", self.browser.find_element(By.ID, "geo-hid").get_attribute("value"))
        # The one bar, by its point
        self.browser.execute_script("document.getElementById('geoplot').scrollIntoView({ block: 'center' })")
        place = self.browser.execute_script("""
            const svg = document.querySelector('#geoplot svg'), box = svg.getBoundingClientRect();
            const scale = box.width / svg.viewBox.baseVal.width;
            const path = [...svg.querySelectorAll('g path')].filter(p => p.getAttribute('stroke-linecap') === 'round')[0];
            const [x, y] = path.getAttribute('d').slice(1).split('h')[0].split(' ').map(Number);
            return [x * scale - box.width / 2, y * scale - box.height / 2];""")
        ActionChains(self.browser).move_to_element_with_offset(
            self.browser.find_element(By.CSS_SELECTOR, "#geoplot svg"),
            int(round(place[0])), int(round(place[1]))).click().perform()
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#geo-samples tbody tr"))
        self.assertIn(self.text("#geo-samples tbody tr td:nth-child(3)"), ("H2-Br1", "Br1-H2"))
        self.click("#geo-samples tbody tr td")
        self.wait(lambda b: b.find_element(By.ID, "geo-molnote").text.startswith("Bond br_b~h_b between "))
        self.assertNotIn("do not match", self.text("#geo-molnote"))
        self.assertIn("2 atoms in all", self.text("#geo-molnote"))
        self.assertEqual("hydrogen-bromide", self.text("#geo-molname"))
        self.assertEqual("", self.errors())

    def test_7_geometry_from_a_molprop_file(self):
        """!
        @brief A force field file is opened and gets its bonds from the
        compounds of a molprop file. A force field with other atom types
        than the compounds is left as it is, with a message.
        """
        data = Path(TESTDATA)
        self.open_force_fields()
        self.click('#fftabs button[data-tab="geom"]')
        run = self.browser.find_element(By.ID, "run-geo")
        self.assertFalse(run.is_enabled())
        self.browser.find_element(By.ID, "ff-openfile").send_keys(
            str(data / "forcefields" / "ACS-g1.xml"))
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "ffchips").text)
        self.assertFalse(run.is_enabled())
        self.browser.find_element(By.ID, "mp-file").send_keys(str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mp-name").text == "molprop.xml")
        self.assertEqual("", self.errors())
        self.assertTrue(run.is_enabled())
        run.click()
        self.wait(lambda b: b.find_element(By.ID, "geo-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertEqual("3", self.text("#geo-ncomp"))
        self.assertIn("BONDS", self.text("#geo-table"))
        self.assertIn("(1 change)", self.text("#ffchips"))
        # The distributions of the bond lengths and angles: how many types
        # of each kind are not normal or wide, and those with a warning
        self.assertTrue(self.browser.find_element(By.ID, "geo-analysis").is_displayed())
        self.assertIn("Anderson-Darling test, significance level 0.01", self.text("#geo-ananote"))
        kinds = self.browser.execute_script(
            "return [...document.querySelectorAll('#geo-anatable tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual(["Bond lengths", "Angles"], [row[0] for row in kinds[:2]])
        failed = sum(int(row[3]) for row in kinds)
        self.assertEqual(str(failed), self.text("#geo-nnotnormal"))
        self.assertEqual(str(sum(int(row[4]) for row in kinds)), self.text("#geo-nwide"))
        self.assertGreater(sum(int(row[2]) for row in kinds), 0)
        self.assertEqual("8 pm", kinds[0][5])
        # These few compounds give no warning
        self.assertEqual(0, failed)
        self.assertIn("No warnings: none of the %d types that were tested" % sum(int(row[2]) for row in kinds),
                      self.text("#geo-warnnote"))
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#geo-warnings tbody tr"))
        self.browser.execute_script("document.getElementById('geo-analysis').scrollIntoView()")
        self.shot("15b-ff-geometry-analysis")
        self.browser.execute_script("window.scrollTo(0, 0)")
        self.shot("15-ff-geometry")
        # The bond lengths are those of the compounds, and with SQE the
        # electronegativity of hydrogen is fixed
        self.click('#fftabs button[data-tab="edit"]')
        self.show_parameters("BONDS", "c3_b~h_b")
        length = [row for row in self.parameter_rows() if row[1] == "bondlength"][0]
        self.assertAlmostEqual(109.4, float(length[2]), delta=0.1)
        self.assertEqual("24", length[8])
        self.show_parameters("ELECTRONEGATIVITYEQUALIZATION", "h_z")
        chi = [row for row in self.parameter_rows() if row[1] == "chi"][0]
        self.assertEqual("Fixed", chi[7])
        self.shot("16-ff-parameters")
        # A new force field has the atom types of the generator, which the
        # compounds of this file do not have
        self.click('#fftabs button[data-tab="gen"]')
        self.click("#run-gen")
        self.wait(lambda b: b.find_element(By.ID, "gen-pill").text == "Done")
        self.click('#fftabs button[data-tab="geom"]')
        self.click('#geo-qalg button[data-v="EEM"]')
        run.click()
        self.wait(lambda b: b.find_element(By.ID, "geo-pill").text == "No compound could be used")
        self.assertIn("None of the compounds", self.errors())
        self.assertEqual("0", self.text("#geo-ncomp"))
        self.assertIn("New force field", self.text("#ffchips"))
        self.assertNotIn("change", self.text("#ffchips"))
        # The log, while the page still says what went wrong
        log = self.downloads / "geometry_ff.log"
        if log.exists():
            log.unlink()
        self.click("#geo-log")
        self.confirm_save("geometry_ff.log")
        self.wait(lambda b: log.is_file() and log.stat().st_size > 0)
        self.assertIn("Cannot find atomtype", log.read_text(errors="replace"))
        # With other virtual sites the force field is made again in the tab
        # where they are chosen, and the geometries are extracted again from
        # the same file; here that file does not fit, which is said
        self.click('#fftabs button[data-tab="vsite"]')
        again = self.browser.find_element(By.ID, "vs-regeo-label")
        self.assertTrue(again.is_displayed())
        self.assertIn("from molprop.xml", again.text)
        self.assertTrue(self.browser.find_element(By.ID, "vs-regeo").is_selected())
        self.click('#vs-files input[data-name="vsite3_water_bisector"]')
        self.assertTrue(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.click("#vs-gen")
        self.wait(lambda b: b.find_element(By.ID, "vs-pill").text.startswith("Made, but"))
        self.assertIn("None of the compounds", self.errors())
        self.assertFalse(self.browser.find_element(By.ID, "vs-stale").is_displayed())
        self.click('#fftabs button[data-tab="gen"]')
        self.assertIn("VSITE3S", self.text("#g-inter"))
        # Without the box only the force field is made
        self.click('#fftabs button[data-tab="vsite"]')
        self.click("#vs-regeo")
        self.click("#vs-gen")
        self.wait(lambda b: b.find_element(By.ID, "vs-pill").text == "Done")
        self.assertEqual("", self.errors())

    # --- the molprop workspace ---

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")

    def test_7b_bond_type_that_is_not_normal(self):
        """!
        @brief A bond type of which the values are not normally distributed
        is listed with its p-value, skewness and kurtosis; a click shows its
        histogram, which says the same. The compounds of the test give no
        such type, so the result of the server is changed on its way to
        the page: one bond type that was tested is said to be not normal
        and wide.
        """
        data = Path(TESTDATA)
        self.open_force_fields()
        self.click('#fftabs button[data-tab="geom"]')
        self.browser.find_element(By.ID, "ff-openfile").send_keys(
            str(data / "forcefields" / "ACS-g1.xml"))
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "ffchips").text)
        self.browser.find_element(By.ID, "mp-file").send_keys(str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mp-name").text == "molprop.xml")
        self.browser.execute_script("""
            const send = window.fetch;
            window.fetch = async (url, init) => {
              const answer = await send(url, init);
              if (!/\\/api\\/jobs\\/[0-9a-f]+$/.test(new URL(String(url)).pathname)) return answer;
              const job = await answer.clone().json();
              if (job.task !== "geometry_ff" || !job.result || !job.result.analysis) return answer;
              const type = job.result.histograms.BONDS.find(h => h.analysis && h.analysis.tested);
              Object.assign(type.analysis, { normal: false, wide: true, pvalue: 2.7e-6, skewness: 0.01, kurtosis: -1.99 });
              job.result.analysis.kinds.BONDS.not_normal += 1;
              job.result.analysis.kinds.BONDS.wide += 1;
              window.changedType = type.identifier;
              return new Response(JSON.stringify(job), { status: 200, headers: { "Content-Type": "application/json" } });
            };""")
        self.click("#run-geo")
        self.wait(lambda b: b.find_element(By.ID, "geo-pill").text == "Done")
        self.assertEqual("", self.errors())
        changed = self.browser.execute_script("return window.changedType")
        self.assertTrue(changed)
        self.assertEqual(("1", "1"), (self.text("#geo-nnotnormal"), self.text("#geo-nwide")))
        warned = self.browser.execute_script(
            "return [...document.querySelectorAll('#geo-warnings tbody tr')]"
            ".map(r => [r.dataset.kind, r.dataset.id].concat([...r.cells].map(c => c.textContent)))")
        self.assertEqual(1, len(warned))
        kind, identifier, shown, kindname, _values, _average, _sigma, pvalue, skewness, kurtosis, warning = warned[0]
        self.assertEqual(("BONDS", changed, changed, "Bond lengths"), (kind, identifier, shown, kindname))
        self.assertEqual(("2.7e-6", "0.01", "−1.99"), (pvalue, skewness, kurtosis))
        self.assertEqual("not normal wide", warning)
        self.assertIn("1 type with a warning", self.text("#geo-warnnote"))
        self.browser.execute_script("document.getElementById('geo-analysis').scrollIntoView()")
        self.shot("15c-ff-geometry-not-normal")
        # Its histogram says the same, and the list of types marks it
        self.click("#geo-warnings tbody tr td")
        self.wait(lambda b: "Not a normal distribution (p 2.7e-6, skewness 0.01, kurtosis −1.99), and sigma is above the tolerance."
                  in b.find_element(By.ID, "geo-histnote").text)
        self.assertEqual(changed, self.browser.find_element(By.ID, "geo-hid").get_attribute("value"))
        chosen = Select(self.browser.find_element(By.ID, "geo-hid")).first_selected_option.text
        self.assertTrue(chosen.endswith(" · not normal · wide"), chosen)
        # A type that passed says so, one with few values that it was not tested
        notes = set()
        for option in Select(self.browser.find_element(By.ID, "geo-hid")).options:
            if option.get_attribute("value") == changed:
                continue
            Select(self.browser.find_element(By.ID, "geo-hid")).select_by_value(option.get_attribute("value"))
            self.wait(lambda b: option.get_attribute("value") in b.find_element(By.ID, "geo-histnote").text
                      or "values in bins" in b.find_element(By.ID, "geo-histnote").text)
            time.sleep(0.2)
            note = self.text("#geo-histnote")
            notes.add("not tested" if "Not tested for a normal distribution" in note
                      else "passed" if "A normal distribution is not rejected (p " in note else note)
        self.assertEqual({"not tested"}, notes - {"passed"})
        self.assertEqual("", self.errors())

    def test_8_molprop_file(self):
        """!
        @brief A molprop file is opened: what is in it, the details of a
        compound and the result of the validation.
        """
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.assertFalse(self.browser.find_element(By.ID, "mpw-content").is_displayed())
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mpw-content").is_displayed())
        self.assertEqual("", self.errors())
        chips = self.text("#mpw-chips")
        self.assertIn("mpdimer.xml", chips)
        self.assertIn("3 entries", chips)
        self.assertIn("dimers 3", chips)
        self.assertNotIn("monomers", chips)
        self.assertEqual("Valid", self.text("#mpw-vpill"))
        self.assertEqual("3 compounds", self.text("#mpw-count"))
        self.assertIn("InteractionEnergy", self.text("#mpw-props"))
        self.assertEqual("Valid", self.text("#mpw-vpill"))
        self.assertTrue(self.browser.find_element(By.ID, "mpw-pickhint").is_displayed())
        rows = self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tbody tr")
        self.assertEqual(3, len(rows))
        self.assertIn("1-propanol#ethane", rows[0].text)
        # The details of a compound
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())
        self.click("#mpw-table tbody tr.pick td:nth-child(2)")
        self.assertEqual("1-propanol#ethane", self.text("#mpw-dname"))
        self.assertEqual(2, len(self.browser.find_elements(By.CSS_SELECTOR, "#mpw-dfrag tbody tr")))
        self.assertIn("InChI=1S/C2H6", self.text("#mpw-dfrag"))
        self.assertFalse(self.browser.find_element(By.ID, "mpw-pickhint").is_displayed())
        self.shot("20-molprop")
        # The details are under the table, not next to it
        table = self.browser.find_element(By.ID, "mpw-table").rect
        detail = self.browser.find_element(By.ID, "mpw-detail").rect
        self.assertGreater(detail["y"], table["y"] + table["height"] - 1)
        self.assertLess(abs(detail["x"] - table["x"]), 40)
        self.click("#mpw-dclose")
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "mpw-pickhint").is_displayed())
        self.assertEqual(0, len(self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tr.sel")))
        # A property shows the compounds that have it, and again all of them
        chip = '#mpw-props button[data-prop="InteractionEnergy"]'
        self.click(chip)
        self.assertEqual("true", self.browser.find_element(By.CSS_SELECTOR, chip).get_attribute("aria-pressed"))
        self.assertEqual("InteractionEnergy", self.browser.find_element(By.ID, "mpw-prop").get_attribute("value"))
        self.assertEqual(3, len(self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tbody tr")))
        self.click(chip)
        self.assertEqual("", self.browser.find_element(By.ID, "mpw-prop").get_attribute("value"))
        self.assertEqual("false", self.browser.find_element(By.CSS_SELECTOR, chip).get_attribute("aria-pressed"))
        # Finding a compound
        box = self.browser.find_element(By.ID, "mpw-search")
        box.send_keys("no such compound")
        self.assertTrue(self.browser.find_element(By.ID, "mpw-empty").is_displayed())
        box.clear()
        box.send_keys("ETHANE")
        self.assertGreaterEqual(len(self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tbody tr")), 1)
        # Another file takes its place
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "molprop.xml"))
        self.wait(lambda b: "molprop.xml" in b.find_element(By.ID, "mpw-chips").text)
        self.assertIn("monomers 3", self.text("#mpw-chips"))
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())
        # A file that is no molprop file is refused with a message
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
        self.wait(lambda b: "not" in self.errors())
        self.assertIn("molprop", self.errors())
        self.assertIn("monomers 3", self.text("#mpw-chips"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_8c_electrostatic_potential(self):
        """!
        @brief The electrostatic potential of a compound of a molprop file
        is shown on a surface around it: that of the quantum chemistry,
        that of the force field and the difference, in red and blue.
        """
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "testAlcohol.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mpw-content").is_displayed())
        self.assertEqual("", self.errors())
        self.assertFalse(self.browser.find_element(By.ID, "esp-card").is_displayed())
        # A force field without shells, with the charges of these alcohols
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
        rows = self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tbody tr.pick")
        ethanol = [row for row in rows if row.text.startswith("ethanol")]
        self.assertEqual(1, len(ethanol), [row.text for row in rows])
        ethanol[0].find_element(By.CSS_SELECTOR, "td:nth-child(2)").click()
        self.assertEqual("ethanol", self.text("#mpw-dname"))
        # The file has a potential for it
        self.assertIn("potential", self.text("#mpw-dprop"))
        button = self.browser.find_element(By.ID, "mpw-esp")
        self.assertTrue(button.is_displayed())
        button.click()
        card = self.browser.find_element(By.ID, "esp-card")
        self.wait(lambda b: card.is_displayed() or self.errors(), 120)
        self.assertEqual("", self.errors())
        self.assertEqual("Electrostatic potential of ethanol", self.text("#esp-name"))
        told = self.text("#esp-what")
        self.assertIn("B3LYP/aug-cc-pVTZ", told)
        self.assertIn("ACS-g1.xml", told)
        # One calculation: nothing to choose
        self.assertFalse(self.browser.find_element(By.ID, "esp-calcfield").is_displayed())
        stage = self.browser.find_element(By.ID, "esp-stage")

        def drawn():
            return (stage.get_attribute("data-shown"), int(stage.get_attribute("data-corners") or 0),
                    float(stage.get_attribute("data-range") or 0))
        self.wait(lambda b: drawn()[1] > 0)
        what, corners, full = drawn()
        self.assertEqual("qm", what)
        self.assertGreater(corners, 1000)
        self.assertIn("9 atoms", self.text("#esp-note"))
        self.assertRegex(self.text("#esp-note"), r"at 1\.\d+ times the Van der Waals radii")
        # The key has the range of the colours, which fits the potential
        self.assertEqual(f"−{full:g}", self.text("#esp-low"))
        self.assertEqual(f"+{full:g} kJ/mol e", self.text("#esp-high"))
        self.assertEqual(full, float(self.browser.find_element(By.ID, "esp-range").get_attribute("value")))
        table = [[cell.text for cell in row.find_elements(By.TAG_NAME, "td")]
                 for row in self.browser.find_elements(By.CSS_SELECTOR, "#esp-tab tbody tr")]
        self.assertEqual(["Quantum chemistry", "Force field", "Force field − quantum chemistry"],
                         [row[0] for row in table])
        number = lambda text: float(text.replace("−", "-"))  # noqa: E731
        low, high = number(table[0][1]), number(table[0][2])
        self.assertLess(low, -20)
        self.assertGreater(high, 20)
        # The full colour is for the strongest potentials, not only the very strongest
        self.assertLess(full, max(-low, high))
        self.assertGreater(full, 0.2 * max(-low, high))
        self.assertRegex(self.text("#esp-points"),
                         r"At the 831 points .* root mean square difference is [\d.]+ kJ/mol e")
        # The surface is red where the potential is negative and blue where
        # it is positive, around atoms that stay visible
        self.browser.execute_script("document.getElementById('esp-card').scrollIntoView({ block: 'center' })")
        self.shot("21-potential")
        red, blue = surface_colours(stage.screenshot_as_png)
        # The potential of the force field, in the same colours
        self.click('#esp-show button[data-v="act"]')
        self.wait(lambda b: drawn()[0] == "act")
        self.assertEqual(full, drawn()[2])
        self.assertIn("plotted", self.browser.find_elements(
            By.CSS_SELECTOR, "#esp-tab tbody tr")[1].get_attribute("class"))
        # The difference has a range of its own
        self.click('#esp-show button[data-v="diff"]')
        self.wait(lambda b: drawn()[0] == "diff")
        difference = drawn()[2]
        self.assertGreater(difference, 0)
        self.assertLess(difference, max(abs(number(table[2][1])), abs(number(table[2][2]))))
        self.shot("22-potential-difference")
        # A range of the user, and back to the one that fits
        def give(ident, value):
            """Fill in a field as a user does who replaces what is there"""
            self.browser.execute_script(
                "const f = document.getElementById(arguments[0]); f.value = arguments[1];"
                "f.dispatchEvent(new Event('change', { bubbles: true }));", ident, value)
        give("esp-range", "500")
        self.wait(lambda b: drawn()[2] == 500)
        self.assertEqual("+500 kJ/mol e", self.text("#esp-high"))
        # With that range the surface has no colour left, only the oxygen
        # atom inside it is red; the first picture had much more of both
        pale = surface_colours(stage.screenshot_as_png)
        self.assertLess(pale[1], 0.001)
        self.assertGreater(red, pale[0] + 0.004)
        self.assertGreater(blue, 0.004)
        self.click("#esp-auto")
        self.wait(lambda b: drawn()[2] == difference)
        # The potentials keep their own range
        self.click('#esp-show button[data-v="qm"]')
        self.wait(lambda b: drawn()[0] == "qm")
        self.assertEqual(full, drawn()[2])
        give("esp-opacity", "300")
        self.assertEqual("100", self.browser.find_element(By.ID, "esp-opacity").get_attribute("value"))
        self.assertEqual("", self.errors())
        self.click("#esp-close")
        self.assertFalse(card.is_displayed())
        # A dimer has no potential to show
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: "mpdimer.xml" in b.find_element(By.ID, "mpw-chips").text)
        self.click("#mpw-table tbody tr.pick td:nth-child(2)")
        self.assertFalse(self.browser.find_element(By.ID, "mpw-esprow").is_displayed())
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_8d_points_of_single_compounds(self):
        """!
        @brief In the comparison of the electrostatic potential a click on
        a point shows the potential of its compound on a surface, with the
        point marked, and in that of the potential energy the structure of
        the calculation with its energies.
        """
        script = self.browser.execute_script
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "testAlcohol.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(Path(TESTDATA) / "forcefields" / "ACS-g1.xml"))
        # The potential first, then the energy, and nothing else
        for box in self.browser.find_elements(By.CSS_SELECTOR, "#ev-observables input[type=checkbox]"):
            if box.is_selected():
                box.click()
        self.click('#ev-observables input[data-name="esp"]')
        self.click('#ev-observables input[data-name="epot"]')
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"), 120)
        self.assertEqual("", self.errors())
        plots = Select(self.browser.find_element(By.ID, "ev-plotsel"))
        self.assertEqual(["espcorr", "epotcorr"], [o.get_attribute("value") for o in plots.options])
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evplot svg path")) >= 2)
        if "Click a point" not in self.text("#ev-plotnote"):
            self.skipTest("The program does not tell which compound a point is of")
        self.assertIn("3638 Train", self.text("#ev-plotnote"))
        self.assertIn("potential of its compound on a surface", self.text("#ev-plotnote"))

        click_point = self.click_plot_point

        # The compounds are in the order of the file: 1-butanol has the first points
        self.assertEqual(3638, click_point(0))
        card = self.browser.find_element(By.ID, "esp-card")
        self.wait(lambda b: card.is_displayed() or self.errors(), 120)
        self.assertEqual("", self.errors())
        # The point of the molprop file is the one of the plot
        self.assertNotIn("another potential", self.text("#toast"))
        name = self.text("#esp-name")
        self.assertTrue(name.startswith("Electrostatic potential of "), name)
        self.assertIn("force field of the comparison", self.text("#esp-what"))
        stage = self.browser.find_element(By.ID, "esp-stage")
        self.wait(lambda b: int(stage.get_attribute("data-corners") or 0) > 1000)
        told = self.text("#esp-marked")
        self.assertRegex(told, r"^The orange sphere is point \d+ of the \d+: quantum chemistry "
                               r"[−\d.]+, force field [−\d.]+, difference [−\d.]+ kJ/mol e\.$")
        marked = int(stage.get_attribute("data-marked"))
        self.assertEqual(marked + 1, int(told.split()[5]))
        self.assertEqual(1, len(self.browser.find_elements(By.CSS_SELECTOR, "#evplot circle.marked")))
        script("document.getElementById('esp-card').scrollIntoView({ block: 'center' })")
        self.shot("23-potential-of-a-point")
        # Another point of the same compound: its potential is there, so
        # nothing is computed, and what is shown stays as it was left
        self.assertEqual("1", card.get_attribute("data-computed"))
        self.click('#esp-show button[data-v="act"]')
        self.wait(lambda b: stage.get_attribute("data-shown") == "act")
        click_point(5)
        self.wait(lambda b: stage.get_attribute("data-marked") != str(marked) or self.errors())
        self.assertEqual("", self.errors())
        self.assertEqual("1", card.get_attribute("data-computed"))
        self.assertEqual(name, self.text("#esp-name"))
        self.assertEqual("act", stage.get_attribute("data-shown"))
        self.assertNotEqual(told, self.text("#esp-marked"))
        self.assertEqual(int(stage.get_attribute("data-marked")) + 1,
                         int(self.text("#esp-marked").split()[5]))
        self.assertNotIn("another potential", self.text("#toast"))
        # A point of another compound: the potential of that one
        self.click("#esp-close")
        click_point(3000)
        self.wait(lambda b: (card.is_displayed() and b.find_element(By.ID, "esp-name").text != "")
                  or self.errors(), 120)
        self.assertEqual("", self.errors())
        self.assertNotEqual(name, self.text("#esp-name"))
        self.assertEqual("2", card.get_attribute("data-computed"))
        self.assertEqual("qm", stage.get_attribute("data-shown"))
        # The point of the molprop file is the one of the plot
        self.assertNotIn("another potential", self.text("#toast"))
        # Back to the first compound: its potential was kept
        click_point(0)
        self.wait(lambda b: b.find_element(By.ID, "esp-name").text == name or self.errors())
        self.assertEqual("", self.errors())
        self.assertEqual("2", card.get_attribute("data-computed"))
        self.assertEqual(str(marked), stage.get_attribute("data-marked"))
        self.assertEqual(told, self.text("#esp-marked"))
        self.click("#esp-close")

        # The potential energy: the structure of the calculation and its energies
        plots.select_by_value("epotcorr")
        self.wait(lambda b: "Potential energy" in b.find_element(
            By.CSS_SELECTOR, "#evplot svg").get_attribute("aria-label"))
        self.assertIn("1 Train", self.text("#ev-plotnote"))
        self.assertIn("its structure and its energies", self.text("#ev-plotnote"))
        self.assertEqual(1, click_point(0))
        self.wait(lambda b: b.find_element(By.ID, "ev-calc").is_displayed() or self.errors())
        self.assertEqual("", self.errors())
        self.assertEqual("1-butanol", self.text("#ev-calcname"))
        self.assertIn("Train, calculation 1-butanol", self.text("#ev-calcwhat"))
        self.assertEqual(["Term", "Reference", "ACT", "ACT − Reference"],
                         script("return [...document.querySelectorAll('#ev-calctab thead th')]"
                                ".map(c => c.textContent)"))
        self.assertEqual([["Potential energy", "plotted"]],
                         script("return [...document.querySelectorAll('#ev-calctab tbody tr')]"
                                ".map(r => [r.cells[0].textContent, r.className])"))
        self.assertEqual("15 atoms.", self.text("#ev-calcnote"))
        self.assertIn("the reference of the molprop file", self.text("#ev-calcabout"))
        script("document.getElementById('ev-calc').scrollIntoView({ block: 'center' })")
        self.shot("24-structure-of-an-energy")

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_8e_one_structure_after_another(self):
        """!
        @brief In the comparison of the potential energy the points are
        clicked one after another, and each shows its own structure.
        """
        script = self.browser.execute_script
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(Path(TESTDATA) / "molprop" / "booze-mono.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(Path(TESTDATA) / "forcefields" / "halgren-PG.xml"))
        for box in self.browser.find_elements(By.CSS_SELECTOR, "#ev-observables input[type=checkbox]"):
            if box.is_selected():
                box.click()
        self.click('#ev-observables input[data-name="epot"]')
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"), 120)
        self.assertEqual("", self.errors())
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evplot svg path")) >= 2)
        if "Click a point" not in self.text("#ev-plotnote"):
            self.skipTest("The program does not tell which calculation a point is of")
        self.assertIn("16 Train", self.text("#ev-plotnote"))

        click_point = self.click_plot_point

        seen = []
        for number in (0, 15, 7, 3):
            self.assertEqual(16, click_point(number))
            self.wait(lambda b: (b.find_element(By.ID, "ev-calc").is_displayed()
                                 and b.find_element(By.ID, "ev-calcwhat").text not in seen[-1:])
                      or self.errors())
            self.assertEqual("", self.errors(), number)
            self.assertIn(self.text("#ev-calcname"), ("methanol", "ethanol"))
            self.assertRegex(self.text("#ev-calcnote"), r"^\d+ atoms\.$")
            seen.append(self.text("#ev-calcwhat"))
        self.assertEqual(4, len(set(seen)), seen)

    def test_9_compare_a_force_field_with_a_molprop_file(self):
        """!
        @brief A force field is compared with the interaction energies in
        a molprop file: the statistics, the plot and the files.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.assertFalse(self.browser.find_element(By.ID, "ev-card").is_displayed())
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        # A file with dimers offers the properties of dimers, the first is ticked
        offered = self.browser.execute_script(
            "return [...document.querySelectorAll('#ev-observables input[type=checkbox]')]"
            ".map(b => b.dataset.name + (b.checked ? '*' : ''))")
        self.assertEqual("inter*", offered[0])
        self.assertIn("elec", offered)
        self.assertNotIn("epot", offered)
        self.click('#ev-observables input[data-name="elec"]')
        # The force field of the test data, since the default is for other
        # compounds. The file is chosen with a button, as a choice in the list
        # cannot open the file chooser in every browser, and is then chosen.
        choice = Select(self.browser.find_element(By.ID, "ev-ff"))
        upload_option = '#ev-ff option[value="upload"]'
        self.assertFalse(self.browser.find_element(By.CSS_SELECTOR, upload_option).is_enabled())
        self.assertTrue(self.browser.find_element(By.ID, "ev-ffopen").is_displayed())
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-g1.xml"))
        self.assertEqual("upload", choice.first_selected_option.get_attribute("value"))
        self.assertEqual("ACS-g1.xml", self.browser.find_element(By.CSS_SELECTOR, upload_option).text)
        # Another file takes its place; after another choice it can be chosen again
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        self.assertEqual("ACS-pol.xml", self.browser.find_element(By.CSS_SELECTOR, upload_option).text)
        choice.select_by_value("default")
        choice.select_by_value("upload")
        self.assertEqual("ACS-pol.xml", choice.first_selected_option.text)
        self.assertFalse(self.browser.find_element(By.ID, "ev-result").is_displayed())
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertTrue(self.browser.find_element(By.ID, "ev-result").is_displayed())
        self.assertEqual("3 compounds", self.text("#ev-ncomp"))
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#ev-stats tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        interaction = [row for row in rows if row[0] == "Interaction energy"][0]
        self.assertEqual(["Train", "243"], interaction[1:3])
        self.assertEqual("kJ/mol", interaction[6])
        self.assertGreater(float(interaction[3]), 0)
        # Four digits are enough for a deviation
        self.assertLessEqual(len(interaction[3].replace(".", "")), 4)
        # The plot: the line where both are equal, and the points
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evplot svg path")) >= 2)
        self.assertIn("243 Train", self.text("#ev-plotnote"))
        self.assertIn("Interaction energy", self.browser.find_element(
            By.CSS_SELECTOR, "#evplot svg").get_attribute("aria-label"))
        self.browser.execute_script("document.getElementById('ev-result').scrollIntoView()")
        self.shot("21-molprop-comparison")
        # The energies of one compound: how often which value, for the
        # reference and for the force field
        self.assertTrue(self.browser.find_element(By.ID, "ev-comp").is_displayed())
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evhist svg path")) >= 2)
        compounds = Select(self.browser.find_element(By.ID, "ev-compsel"))
        listed = [option.text for option in compounds.options]
        self.assertEqual(3, len(listed))
        self.assertEqual({"37", "52", "154"}, {text.split()[-2] for text in listed})
        first = listed[0].split()[-2]
        self.assertTrue(self.text("#ev-compnote").startswith(first + " structures"))
        self.assertIn("RMSD", self.text("#ev-compnote"))
        terms = Select(self.browser.find_element(By.ID, "ev-compterm"))
        self.assertEqual("INTERACTION", terms.first_selected_option.get_attribute("value"))
        self.assertIn("COULOMB", [option.get_attribute("value") for option in terms.options])
        terms.select_by_value("COULOMB")
        self.wait(lambda b: "Electrostatics (kJ/mol)" in b.find_element(By.ID, "evhist").text)
        compounds.select_by_index(1)
        second = listed[1].split()[-2]
        self.wait(lambda b: b.find_element(By.ID, "ev-compnote").text.startswith(
            second + " structures"))
        # The term stays the one that was chosen
        self.assertEqual("COULOMB", Select(self.browser.find_element(
            By.ID, "ev-compterm")).first_selected_option.get_attribute("value"))
        self.assertEqual("", self.errors())
        self.browser.execute_script("document.getElementById('ev-comp').scrollIntoView()")
        self.shot("21b-compound-energies")
        # Another property
        Select(self.browser.find_element(By.ID, "ev-plotsel")).select_by_value("COULOMB")
        self.wait(lambda b: "Electrostatics" in b.find_element(
            By.CSS_SELECTOR, "#evplot svg").get_attribute("aria-label"))
        # The files
        saved = self.saved_file("#ev-data", "evaluate-COULOMB.xvg", "#")
        self.assertIn('legend "Train"', saved)
        log = self.saved_file("#ev-log", "evaluate.log", "")
        self.assertIn("train_ff", log)
        from act_gui import plots  # pylint: disable=import-outside-toplevel
        if plots.available():
            target = self.downloads / "evaluate-COULOMB.pdf"
            if target.exists():
                target.unlink()
            self.click("#ev-pdf")
            self.confirm_save("evaluate-COULOMB.pdf")
            self.wait(lambda b: target.is_file() and target.stat().st_size > 2000
                      and not list(self.downloads.glob("*.part")))
            self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        else:
            self.assertFalse(self.browser.find_element(By.ID, "ev-pdf").is_displayed())
        self.assertEqual("", self.errors())
        # Nothing chosen, nothing computed
        for name in ("inter", "elec"):
            self.click('#ev-observables input[data-name="%s"]' % name)
        self.click("#run-ev")
        self.wait(lambda b: "at least one property" in b.find_element(By.ID, "toast").text)
        # The default force field has other atom types than these compounds
        self.click('#ev-observables input[data-name="inter"]')
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("default")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text == "Failed")
        self.assertIn("None of the compounds", self.errors())
        # The result of the comparison before this one is gone
        self.assertFalse(self.browser.find_element(By.ID, "ev-result").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "ev-comp").is_displayed())
        self.shot("22-molprop-default")

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9b_train_a_force_field(self):
        """!
        @brief A force field is trained on the energies of the compounds in
        a molprop file: the page asks what to train, follows the training,
        lists the trained parameters, compares the trained force field with
        the data and hands it to the force field workspace.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "booze-mono.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "tr-opts").is_displayed())
        self.assertEqual("Compare", self.text("#run-ev"))
        self.click('#ev-what button[data-v="train"]')
        self.assertTrue(self.browser.find_element(By.ID, "tr-opts").is_displayed())
        self.assertEqual("Train", self.text("#run-ev"))
        self.assertEqual("Properties to train on", self.text("#ev-obslab"))
        # Monte Carlo is one generation on one process, the genetic
        # algorithm has generations and needs two processes
        optimizer = Select(self.browser.find_element(By.ID, "tr-optimizer"))
        self.assertEqual("MCMC", optimizer.first_selected_option.get_attribute("value"))
        self.assertFalse(self.browser.find_element(By.ID, "tr-genfield").is_displayed())
        optimizer.select_by_value("HYBRID")
        self.assertTrue(self.browser.find_element(By.ID, "tr-genfield").is_displayed())
        self.assertGreaterEqual(int(self.browser.find_element(By.ID, "tr-procs").get_attribute("value")), 2)
        self.assertIn("an even number", self.text("#tr-note"))
        optimizer.select_by_value("MCMC")
        procs = self.browser.find_element(By.ID, "tr-procs")
        procs.clear()
        procs.send_keys("1")
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "halgren-PG.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        # Nothing to train, nothing started
        self.click("#run-ev")
        self.wait(lambda b: "kinds of parameters" in b.find_element(By.ID, "toast").text)
        self.assertFalse(self.browser.find_element(By.ID, "tr-run").is_displayed())
        # The force field tells which kinds of parameters can be changed
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#tr-kinds button")) > 0)

        def kinds(pressed=False):
            return self.browser.execute_script(
                "return [...document.querySelectorAll('#tr-kinds button')]"
                ".filter(b => !arguments[0] || b.getAttribute('aria-pressed') === 'true')"
                ".map(b => b.dataset.kind)", pressed)
        wanted = ["De", "b", "c", "bondlength", "angle", "kt"]
        self.assertLessEqual(set(wanted), set(kinds()))
        self.assertEqual([], kinds(True))
        self.assertIn("Click the kinds", self.text("#tr-kindnote"))
        counts = self.text('#tr-kinds button[data-kind="De"]').split()
        self.assertEqual("De", counts[0])
        self.assertGreater(int(counts[1]), 0)
        # By a click or typed, and a click takes a kind away again
        fit = self.browser.find_element(By.ID, "tr-fit")
        for kind in ("De", "b"):
            self.click('#tr-kinds button[data-kind="%s"]' % kind)
        self.assertEqual("De b", fit.get_attribute("value"))
        fit.send_keys(" c bondlength angle kt charge")
        self.assertEqual(set(wanted), set(kinds(True)))
        self.click('#tr-kinds button[data-kind="De"]')
        self.assertEqual("b c bondlength angle kt charge", fit.get_attribute("value"))
        fit.clear()
        fit.send_keys("De b c bondlength angle kt")
        self.assertEqual(wanted, sorted(kinds(True), key=wanted.index))
        for field, value in (("tr-iter", "5"), ("tr-seed", "1993")):
            element = self.browser.find_element(By.ID, field)
            element.clear()
            element.send_keys(value)
        self.shot("23-train-form")
        # More settings: each optimizer has those that it uses
        self.click("#tr-more > summary")
        shown = "return [...document.querySelectorAll('#tr-more input')].filter(i => i.offsetParent !== null).map(i => i.id)"
        self.assertEqual(["tr-temp", "tr-abegin", "tr-aend", "tr-boltz"], self.browser.execute_script(shown))
        optimizer.select_by_value("HYBRID")
        self.assertEqual(["tr-temp", "tr-abegin", "tr-aend", "tr-gbegin", "tr-gend", "tr-ncross",
                          "tr-prcross", "tr-prmut", "tr-boltz"], self.browser.execute_script(shown))
        self.assertIn("Over the generations", self.text("#tr-annealnote"))
        optimizer.select_by_value("GA")
        self.assertEqual(["tr-ncross", "tr-prcross", "tr-prmut", "tr-boltz"],
                         self.browser.execute_script(shown))
        # What train_ff uses by itself is shown in grey, with what it says about the setting
        self.wait(lambda b: "crossover" in (b.find_element(By.ID, "tr-prcross").get_attribute("title") or "").lower())
        self.assertEqual("0.35", self.browser.find_element(By.ID, "tr-prcross").get_attribute("placeholder"))
        self.assertIn("train_ff -n_crossovers", self.browser.find_element(By.ID, "tr-ncross").get_attribute("title"))
        # A setting of another optimizer is not sent: the crossovers stay behind with Monte Carlo
        self.browser.find_element(By.ID, "tr-prcross").send_keys("0.5")
        self.assertEqual("· 1 set", self.text("#tr-moreset").strip())
        optimizer.select_by_value("MCMC")
        self.assertEqual("", self.text("#tr-moreset").strip())
        # One process again, as before the other optimizers were looked at
        procs.clear()
        procs.send_keys("1")
        self.assertEqual("no annealing", self.browser.find_element(By.ID, "tr-abegin").get_attribute("placeholder"))
        # Annealing that ends before it starts, or that has no start, is not sent
        for field, value in (("tr-abegin", "0.8"), ("tr-aend", "0.4")):
            self.browser.find_element(By.ID, field).send_keys(value)
        self.click("#run-ev")
        self.wait(lambda b: "The end of the annealing is before its start" in b.find_element(By.ID, "toast").text)
        self.browser.find_element(By.ID, "tr-abegin").clear()
        self.click("#run-ev")
        self.wait(lambda b: "Give where the annealing starts" in b.find_element(By.ID, "toast").text)
        self.browser.find_element(By.ID, "tr-abegin").send_keys("1.5")
        self.click("#run-ev")
        self.wait(lambda b: "The start of the annealing is a number between 0 and 1" in b.find_element(By.ID, "toast").text)
        self.assertFalse(self.browser.find_element(By.ID, "tr-run").is_displayed())
        # Annealing over the second half, a temperature and Boltzmann weighting of the energies
        for field, value in (("tr-abegin", "0.5"), ("tr-aend", "1"), ("tr-temp", "2"), ("tr-boltz", "300")):
            element = self.browser.find_element(By.ID, field)
            element.clear()
            element.send_keys(value)
        self.assertEqual("· 4 set", self.text("#tr-moreset").strip())
        self.browser.execute_script("document.getElementById('tr-more').scrollIntoView({ block: 'center' })")
        self.shot("23b-train-more-settings")
        self.browser.execute_script(
            "window.asked = []; const send = window.fetch;"
            " window.fetch = (url, init) => { if (init && init.method === 'POST' && init.body)"
            " window.asked.push(init.body); return send(url, init); };")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text == "Done")
        self.assertEqual("", self.errors())
        # The settings went to train_ff, without the crossover of another optimizer
        asked = [body for body in map(json.loads, self.browser.execute_script("return window.asked"))
                 if body.get("task") == "train"]
        self.assertEqual(1, len(asked))
        self.assertEqual({"optimizer": "MCMC", "max_iter": 5, "random_init": True, "seed": 1993,
                          "temp": 2, "anneal_begin": 0.5, "anneal_end": 1, "ener_boltz_temp": 300},
                         asked[0]["options"])
        # How it went
        self.assertTrue(self.browser.find_element(By.ID, "tr-run").is_displayed())
        status = self.text("#tr-status")
        self.assertIn("MCMC", status)
        self.assertIn("5 iterations", status)
        self.assertIn("χ²", status)
        self.assertEqual("100%", self.browser.execute_script(
            "return document.getElementById('tr-bar').style.width"))
        self.assertGreaterEqual(len(self.browser.find_elements(By.CSS_SELECTOR, "#trplot svg path, #trplot svg polyline")), 1)
        self.assertFalse(self.browser.find_element(By.ID, "tr-stop").is_displayed())
        # The parameters and the comparison of the trained force field
        self.assertTrue(self.browser.find_element(By.ID, "tr-result").is_displayed())
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#tr-params tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertGreater(len(rows), 0)
        self.assertEqual("%d parameters" % len(rows), self.text("#tr-count"))
        self.assertLessEqual({row[0] for row in rows},
                             {"De", "b", "c", "bondlength", "angle", "kt"})
        self.assertTrue(all(row[2] for row in rows))
        self.assertIn("Sensitivity analysis", self.text("#tr-sens"))
        self.assertTrue(self.browser.find_element(By.ID, "ev-result").is_displayed())
        self.assertIn("trained force field", self.text("#ev-source"))
        self.assertIn("Potential energy", self.text("#ev-stats"))
        self.browser.execute_script("document.getElementById('tr-run').scrollIntoView()")
        self.shot("24-train-done")
        # What the training changed: the trained force field against the one it started from
        self.browser.execute_script("document.getElementById('tr-result').scrollIntoView()")
        self.click("#tr-diff")
        self.wait(lambda b: b.find_element(By.ID, "fd-result").is_displayed() or self.errors())
        self.assertEqual("", self.errors())
        self.assertTrue(self.browser.find_element(By.ID, "view-force-field").is_displayed())
        self.assertIn("Trained force field", self.text("#ffchips"))
        heads = self.browser.execute_script(
            "return [...document.querySelectorAll('#fd-table thead th')].map(c => c.textContent)")
        self.assertEqual(["halgren-PG.xml", "Trained force field", "Difference"], heads[3:6])
        changed = self.browser.execute_script(
            "return [...document.querySelectorAll('#fd-table tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertGreater(len(changed), 0)
        self.assertLessEqual({row[2] for row in changed},
                             {"De", "b", "c", "bondlength", "angle", "kt"})
        self.assertTrue(all(row[5] for row in changed))
        self.shot("24b-train-changed")
        # The trained force field in the force field workspace
        self.click('#nav button[data-view="molprop"]')
        self.browser.execute_script("document.getElementById('tr-result').scrollIntoView()")
        self.click("#tr-use")
        self.wait(lambda b: b.find_element(By.ID, "view-force-field").is_displayed()
                  or self.errors())
        self.assertEqual("", self.errors())
        self.assertIn("Trained force field", self.text("#ffchips"))
        self.assertEqual("", self.errors())
        # Back to comparing, the form for training is gone
        self.click('#nav button[data-view="molprop"]')
        self.click('#ev-what button[data-v="compare"]')
        self.assertFalse(self.browser.find_element(By.ID, "tr-opts").is_displayed())
        self.assertEqual("Compare", self.text("#run-ev"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9bb_continue_a_training(self):
        """!
        @brief After a training the next one continues from the trained
        force field, without random values, and can start anew.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "booze-mono.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.click('#ev-what button[data-v="train"]')
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "halgren-PG.xml"))
        choice = Select(self.browser.find_element(By.ID, "ev-ff"))
        choice.select_by_value("upload")
        self.assertFalse(self.browser.find_element(By.ID, "tr-contnote").is_displayed())
        fit = self.browser.find_element(By.ID, "tr-fit")
        fit.send_keys("sigma epsilon")
        iterations = self.browser.find_element(By.ID, "tr-iter")
        iterations.clear()
        iterations.send_keys("3")
        script = self.browser.execute_script
        script("window.asked = []; const send = window.fetch;"
               "window.fetch = (url, init) => { if (init && typeof init.body === 'string')"
               " window.asked.push(init.body); return send(url, init); };")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        random = self.browser.find_element(By.ID, "tr-random")
        self.assertTrue(random.is_selected())

        # Further from where this training ended
        script("document.getElementById('tr-continue').click()")
        self.wait(lambda b: b.find_element(By.ID, "tr-contnote").is_displayed())
        self.assertEqual("trained", choice.first_selected_option.get_attribute("value"))
        self.assertIn("The trained force field of the training that ended at",
                      choice.first_selected_option.text)
        self.assertFalse(random.is_selected())
        note = self.text("#tr-conttext")
        self.assertIn("from its trained force field", note)
        self.assertNotIn("individuals", note)
        # The genetic algorithm would need individuals, which Monte Carlo alone does not leave
        optimizer = Select(self.browser.find_element(By.ID, "tr-optimizer"))
        optimizer.select_by_value("HYBRID")
        self.assertIn("no individuals to continue from", self.text("#tr-conttext"))
        optimizer.select_by_value("MCMC")
        self.shot("24b-training-continued")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#tr-kinds button")) > 0)
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: len([body for body in b.execute_script("return window.asked")
                                 if '"train"' in body]) == 2)
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        requests = [body for body in map(json.loads, script("return window.asked"))
                    if body.get("task") == "train"]
        self.assertIn("file", requests[0]["forcefield"])
        self.assertIn("job", requests[1]["forcefield"])
        self.assertFalse(requests[1]["options"]["random_init"])
        self.assertNotIn("continue", requests[1]["training"])
        # What changed is told against the force field it continued from
        self.assertTrue(self.browser.find_element(By.ID, "tr-diff").is_displayed())

        # Or anew
        script("document.getElementById('ev-card').scrollIntoView()")
        script("document.getElementById('tr-anew').click()")
        self.assertFalse(self.browser.find_element(By.ID, "tr-contnote").is_displayed())
        self.assertEqual("default", choice.first_selected_option.get_attribute("value"))
        self.assertTrue(random.is_selected())

        # With the genetic algorithm the individuals go along, where
        # several processes can be started
        import act  # pylint: disable=import-outside-toplevel
        try:
            act.config.launcher_words(2)
        except act.ActError:
            return
        procs = self.browser.find_element(By.ID, "tr-procs")
        if int(procs.get_attribute("max")) < 2:
            return
        choice.select_by_value("upload")
        optimizer.select_by_value("HYBRID")
        generations = self.browser.find_element(By.ID, "tr-gen")
        generations.clear()
        generations.send_keys("2")
        procs.clear()
        procs.send_keys("2")
        # The individuals: an even number of them, here more than processes,
        # which then compute them in turn
        individuals = self.browser.find_element(By.ID, "tr-pop")
        self.assertEqual("", individuals.get_attribute("value"))
        individuals.send_keys("3")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: "even number of individuals" in b.find_element(By.ID, "toast").text)
        individuals.clear()
        individuals.send_keys("4")
        script("window.asked = []")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: any('"train"' in body for body in b.execute_script("return window.asked")))
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        request = [body for body in map(json.loads, script("return window.asked"))
                   if body.get("task") == "train"][0]
        self.assertEqual((2, 4), (request["processes"], request["training"]["population"]))
        script("document.getElementById('tr-continue').click()")
        self.wait(lambda b: "4 individuals" in b.find_element(By.ID, "tr-conttext").text)
        self.assertIn("That needs 4 individuals", self.text("#tr-conttext"))
        self.assertEqual("4", individuals.get_attribute("value"))
        self.assertEqual("2", procs.get_attribute("value"))
        self.shot("24c-training-continued-population")
        # Another number of individuals than the training ended with
        individuals.clear()
        individuals.send_keys("2")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: "needs 4 individuals" in b.find_element(By.ID, "toast").text)
        individuals.clear()
        individuals.send_keys("4")
        script("window.asked = []")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: any('"train"' in body for body in b.execute_script("return window.asked")))
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        request = [body for body in map(json.loads, script("return window.asked"))
                   if body.get("task") == "train"][0]
        self.assertEqual(request["forcefield"]["job"], request["training"]["continue"])
        self.assertEqual((2, 4), (request["processes"], request["training"]["population"]))
        # Monte Carlo alone leaves the individuals where they are
        optimizer.select_by_value("MCMC")
        self.assertIn("does not use the 4 individuals", self.text("#tr-conttext"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9f_sorted_table_own_selection_and_points(self):
        """!
        @brief The table of compounds is sorted by a column. A comparison
        uses a selection file of the user as it is, shows only the
        properties that were chosen, the first one first, tells training
        and testing apart, zooms, and shows the structure and the energies
        of a point that is clicked.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        script = self.browser.execute_script

        def column(index):
            return script("return [...document.querySelectorAll('#mpw-table tbody tr')]"
                          ".map(r => r.cells[arguments[0]].textContent)", index)
        in_file = column(1)
        self.assertEqual(["1-propanol#ethane", "guanidinium#water", "water#1-butanol"], in_file)
        # By the number of atoms, up, down and back to the order of the file
        # The number of atoms, after the name, the use, the weight and the formula
        atoms = [int(n) for n in column(5)]
        self.click('#mpw-table button[data-sort="natom"]')
        self.assertEqual(sorted(atoms), [int(n) for n in column(5)])
        self.assertIn("Atoms", self.text('#mpw-table th[aria-sort="ascending"]'))
        self.click('#mpw-table button[data-sort="natom"]')
        self.assertEqual(sorted(atoms, reverse=True), [int(n) for n in column(5)])
        self.click('#mpw-table button[data-sort="natom"]')
        self.assertEqual(in_file, column(1))
        self.click('#mpw-table button[data-sort="name"]')
        self.assertEqual(sorted(in_file), column(1))
        self.shot("28b-sorted-table")

        # A selection file of the user: one that is not one is told
        with tempfile.TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "wrong.dat"
            wrong.write_text("1-propanol#ethane Train\n")
            chooser = self.browser.find_element(By.ID, "ev-selfile")
            chooser.send_keys(str(wrong))
            self.wait(lambda b: "wrong.dat" in self.errors())
            self.assertEqual("table", Select(self.browser.find_element(By.ID, "ev-sel"))
                             .first_selected_option.get_attribute("value"))
            mine = Path(tmp) / "mine.dat"
            mine.write_text("1-propanol#ethane|Train\nguanidinium#water|Test\nnobody|Train\n")
            chooser.send_keys(str(mine))
            self.wait(lambda b: "1 for training" in b.find_element(By.ID, "ev-selnote").text)
        note = self.text("#ev-selnote")
        self.assertIn("1 for testing, 1 of the molprop file not used", note)
        self.assertIn("1 name is not in the molprop file", note)
        self.assertEqual("mine.dat", Select(self.browser.find_element(By.ID, "ev-sel"))
                         .first_selected_option.text)

        # Dispersion first, then electrostatics; not the interaction energy
        self.click('#ev-observables input[data-name="inter"]')
        self.click('#ev-observables input[data-name="disp"]')
        self.click('#ev-observables input[data-name="elec"]')
        self.browser.find_element(By.ID, "ev-fffile").send_keys(str(data / "forcefields" / "ACS-pol.xml"))
        script("window.asked = []; const send = window.fetch;"
               "window.fetch = (url, init) => { if (init && init.body) window.asked.push(init.body);"
               " return send(url, init); };")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        request = [json.loads(body) for body in script("return window.asked")
                   if '"evaluate"' in body][0]
        self.assertEqual(["disp", "elec"], request["observables"])
        self.assertEqual("1-propanol#ethane|Train\nguanidinium#water|Test\nnobody|Train\n",
                         request["molprop"]["selection"])
        self.assertNotIn("sets", request["molprop"])
        # Only what was chosen, the first one first
        plots = Select(self.browser.find_element(By.ID, "ev-plotsel"))
        self.assertEqual(["DISPERSION", "COULOMB"],
                         [o.get_attribute("value") for o in plots.options])
        self.assertEqual("DISPERSION", plots.first_selected_option.get_attribute("value"))
        rows = script("return [...document.querySelectorAll('#ev-stats tbody tr')]"
                      ".map(r => [r.cells[0].textContent, r.cells[1].textContent])")
        self.assertEqual({"Dispersion", "Electrostatics"}, {row[0] for row in rows})
        self.assertEqual("Dispersion", rows[0][0])
        self.assertEqual({"Train", "Test"}, {row[1] for row in rows})
        # Training and testing in the legend
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evplot g.legend")) == 2)
        self.assertEqual(["Train", "Test"], [g.text for g in self.browser.find_elements(
            By.CSS_SELECTOR, "#evplot g.legend")])

        # Zooming in shows other numbers on the axes, Reset zoom shows all again
        def ticks():
            return script("return [...document.querySelectorAll('#evplot svg > text')]"
                          ".map(t => t.textContent).join(' ')")
        whole = ticks()
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#evplot .plot-reset"))
        self.click("#ev-zoomin")
        self.click("#ev-zoomin")
        self.assertNotEqual(whole, ticks())
        self.click("#ev-zoomall")
        self.assertEqual(whole, ticks())
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#evplot .plot-reset"))
        self.zoomed_out_of_sight("evplot", ticks)
        self.shot("28c-comparison-chosen")

        # A click on a point of the training: its structure and its energies
        script("document.getElementById('evplot').scrollIntoView({ block: 'center' })")
        place = script("""
            const svg = document.querySelector('#evplot svg'), box = svg.getBoundingClientRect();
            const scale = box.width / svg.viewBox.baseVal.width;
            const path = [...svg.querySelectorAll('g path')].filter(p => p.getAttribute('stroke-linecap') === 'round')[0];
            const [x, y] = path.getAttribute('d').slice(1).split('h')[0].split(' ').map(Number);
            return [x * scale - box.width / 2, y * scale - box.height / 2];""")
        svg = self.browser.find_element(By.CSS_SELECTOR, "#evplot svg")
        ActionChains(self.browser).move_to_element_with_offset(
            svg, int(round(place[0])), int(round(place[1]))).click().perform()
        self.wait(lambda b: b.find_element(By.ID, "ev-calc").is_displayed())
        self.assertEqual("", self.errors())
        self.assertEqual("1-propanol#ethane", self.text("#ev-calcname"))
        self.assertIn("Train, calculation", self.text("#ev-calcwhat"))
        energies = script("return [...document.querySelectorAll('#ev-calctab tbody tr')]"
                          ".map(r => [r.cells[0].textContent, r.className])")
        self.assertIn(["Dispersion", "plotted"], energies)
        self.assertIn("Interaction energy", [row[0] for row in energies])
        self.assertIn("atoms, the second compound with green carbons", self.text("#ev-calcnote"))
        self.assertIn("the reference (SAPT)", self.text("#ev-calcabout"))
        self.assertEqual(["Term", "SAPT", "ACT", "ACT − SAPT"],
                         script("return [...document.querySelectorAll('#ev-calctab thead th')]"
                                ".map(c => c.textContent)"))
        self.assertEqual(1, len(self.browser.find_elements(By.CSS_SELECTOR, "#evplot circle.marked")))
        self.shot("28d-structure-of-a-point")
        # The shells and the charge distributions of the force field, as in the molecule workspace
        self.assertTrue(self.browser.find_element(By.ID, "ev-calcboxes").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "ev-xlegend").is_displayed())
        self.click("#ev-extras")
        self.wait(lambda b: b.find_element(By.ID, "ev-xlegend").is_displayed())
        self.assertEqual("", self.errors())
        # The shells are relaxed, but with this force field they stay on
        # their atoms in this dimer: no arrows, and none at the wall
        self.assertRegex(self.text("#ev-xl-nshells"), r"^\d+ shells$")
        self.assertFalse(self.browser.find_element(By.ID, "ev-xl-wall").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "ev-xl-clouds").is_displayed())
        self.click("#ev-clouds")
        self.wait(lambda b: b.find_element(By.ID, "ev-xl-clouds").is_displayed())
        self.assertEqual("", self.errors())
        self.assertRegex(self.text("#ev-xl-nclouds"), r"^\d+ charge distributions, radius 1/ζ$")
        # The shells are in the charge distributions then, see particles.js
        self.assertFalse(self.browser.find_element(By.ID, "ev-xl-shells").is_displayed())
        self.shot("28e-shells-of-a-point")
        self.click("#ev-clouds")
        self.click("#ev-extras")
        self.assertFalse(self.browser.find_element(By.ID, "ev-xlegend").is_displayed())
        self.click("#ev-calcclose")
        self.assertFalse(self.browser.find_element(By.ID, "ev-calc").is_displayed())
        self.assertEqual(0, len(self.browser.find_elements(By.CSS_SELECTOR, "#evplot circle.marked")))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_8b_calculations_twice(self):
        """!
        @brief A molprop file with a calculation that is there twice: the
        validation says so, and the file is saved without it, under the
        name of the file or another.
        """
        original = (Path(TESTDATA) / "molprop" / "water-forces.xml").read_text()
        begin, end = original.index("<experiment "), original.index("</experiment>") + 13
        with tempfile.TemporaryDirectory() as tmp:
            twice = Path(tmp) / "twice.xml"
            twice.write_text(original[:end] + "\n    " + original[begin:end] + original[end:])
            self.open_page()
            self.click('#nav button[data-view="molprop"]')
            self.browser.find_element(By.ID, "mpw-file").send_keys(str(twice))
            self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.wait(lambda b: "twice" in b.find_element(By.ID, "mpw-vlist").text)
        told = self.text("#mpw-vlist")
        self.assertIn("1 calculation is in the file twice", told)
        self.assertIn("in 1 compound: water", told)
        self.assertEqual("Valid, with duplicates", self.text("#mpw-vpill"))
        self.shot("29b-calculations-twice")
        # Saved without it, under the name of the file or another
        saved = self.saved_file("#mpw-clean", "twice.xml", "<?xml", rename="water-once.xml")
        self.assertEqual(original.count("<experiment "), saved.count("<experiment "))
        self.assertIn('molname="water"', saved)
        self.assertEqual("", self.errors())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9c_compounds_and_weights(self):
        """!
        @brief The user says in the table what each compound is used for:
        training, testing or nothing, one by one or for all that the table
        shows. A comparison then has both data sets, and a training gets
        them with the weights of the properties.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.assertEqual("3 for training", self.text("#mpw-sets"))

        def uses():
            return self.browser.execute_script(
                "return [...document.querySelectorAll('#mpw-table button[data-use]')]"
                ".map(b => b.textContent)")

        def use(row, times=1):
            for _ in range(times):
                self.browser.execute_script(
                    "document.querySelectorAll('#mpw-table button[data-use]')[arguments[0]].click()",
                    row)
        self.assertEqual(["Training"] * 3, uses())
        use(0)
        use(1, 2)
        self.assertEqual(["Testing", "Not used", "Training"], uses())
        self.assertEqual("1 for training, 1 for testing, 1 not used", self.text("#mpw-sets"))
        # A click on the button does not open the details of the compound
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())

        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertEqual("2 compounds", self.text("#ev-ncomp"))
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#ev-stats tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual({"Train", "Test"}, {row[1] for row in rows})
        self.shot("25-compounds-chosen")

        # In a training the compounds for testing are those of the table,
        # and each property that is chosen has a weight
        self.browser.execute_script("document.getElementById('ev-card').scrollIntoView()")
        self.click('#ev-what button[data-v="train"]')
        percent = self.browser.find_element(By.ID, "tr-test")
        self.assertFalse(percent.is_enabled())
        self.assertTrue(self.browser.find_element(By.ID, "tr-testnote").is_displayed())
        weight = self.browser.find_element(By.CSS_SELECTOR, '#ev-observables input[data-weight="inter"]')
        other = self.browser.find_element(By.CSS_SELECTOR, '#ev-observables input[data-weight="elec"]')
        self.assertTrue(weight.is_displayed())
        self.assertEqual("1", weight.get_attribute("value"))
        self.assertFalse(other.is_displayed())
        self.click('#ev-observables input[data-name="elec"]')
        self.assertTrue(other.is_displayed())
        weight.clear()
        weight.send_keys("2.5")
        # What the page asks the server for
        self.browser.execute_script(
            "window.asked = []; const send = window.fetch;"
            "window.fetch = (url, init) => { if (init && init.body && typeof init.body === 'string')"
            " window.asked.push(init.body); return send(url, init); };")
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#tr-kinds button")) > 0)
        self.browser.execute_script("document.querySelector('#tr-kinds button').click()")
        iterations = self.browser.find_element(By.ID, "tr-iter")
        iterations.clear()
        iterations.send_keys("2")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        asked = [json.loads(body) for body in self.browser.execute_script("return window.asked")]
        request = [body for body in asked if body.get("task") == "train"][0]
        self.assertEqual({"inter": 2.5}, request["weights"])
        self.assertEqual(["inter", "elec"], request["observables"])
        self.assertEqual(0, request["training"]["test"])
        sets = request["molprop"]["sets"]
        self.assertEqual((1, 1), (len(sets["test"]), len(sets["ignore"])))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())

        # All that the table shows at once: those with a name that is found
        self.browser.execute_script("document.getElementById('mpw-content').scrollIntoView()")
        self.click('#mpw-setbar button[data-set="ignore"]')
        self.assertEqual(["Not used"] * 3, uses())
        self.assertEqual("0 for training, 3 not used", self.text("#mpw-sets"))
        self.browser.execute_script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: "No compound is left" in b.find_element(By.ID, "toast").text)
        self.click('#mpw-setbar button[data-set="train"]')
        self.assertEqual("3 for training", self.text("#mpw-sets"))
        self.assertTrue(percent.is_enabled())
        self.assertFalse(self.browser.find_element(By.ID, "tr-testnote").is_displayed())
        # Another file starts with all compounds for training
        use(0)
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: "molprop.xml" in b.find_element(By.ID, "mpw-chips").text)
        self.assertNotIn("testing", self.text("#mpw-sets"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9d_selection_file(self):
        """!
        @brief The user makes a selection file: compounds are ticked one by
        one or by the monomers they consist of, a part is drawn for testing,
        and the file is saved.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "booze-inter.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.assertEqual("", self.errors())
        script = self.browser.execute_script

        def ticked():
            return script("return [...document.querySelectorAll('#mpw-table tbody tr')]"
                          ".filter(r => r.querySelector('input[data-tick]').checked)"
                          ".map(r => r.cells[1].textContent)")

        def monomer(name):
            script("[...document.querySelectorAll('#sel-list input[data-mono]')]"
                   ".find(b => b.dataset.mono === arguments[0]).click()", name)
        everything = ["methanol#methanol", "methanol#water", "water#water"]
        self.assertEqual(everything, ticked())
        # The monomers of the dimers, with the number of compounds each is in
        self.assertTrue(self.browser.find_element(By.ID, "sel-mono").is_displayed())
        self.assertEqual(["methanol2", "water2"], script(
            "return [...document.querySelectorAll('#sel-list label')].map(l => l.textContent)"))
        # Choosing a monomer chooses the dimers it is in, and no others
        self.click("#sel-none")
        self.assertEqual([], ticked())
        self.assertEqual("0 for training, 3 not used", self.text("#mpw-sets"))
        monomer("water")
        self.assertEqual(["methanol#water", "water#water"], ticked())
        self.assertIn("1 of 2 monomers ticked", self.text("#sel-mononote"))
        self.assertIn("2 of 3 compounds are used", self.text("#sel-mononote"))
        # Or only the dimers of which all monomers are ticked
        self.click('#sel-mode button[data-v="every"]')
        self.assertEqual(["water#water"], ticked())
        self.click('#sel-mode button[data-v="any"]')
        self.click("#sel-all")
        self.assertEqual(everything, ticked())
        self.shot("26-selection-monomers")

        # One by one, and all that the table shows
        script("document.querySelector('#mpw-table input[data-tick]').click()")
        self.assertEqual(everything[1:], ticked())
        self.assertEqual("2 for training, 1 not used", self.text("#mpw-sets"))
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())
        header = "document.querySelector('#mpw-table input[data-all]')"
        self.assertTrue(script("return %s.indeterminate" % header))
        script(header + ".click()")
        self.assertEqual(everything, ticked())
        # The compounds with data for a property
        options = [o.get_attribute("value") for o in
                   self.browser.find_elements(By.CSS_SELECTOR, "#mpw-prop option")]
        self.assertIn("InteractionEnergy", options)
        Select(self.browser.find_element(By.ID, "mpw-prop")).select_by_value("InteractionEnergy")
        self.assertEqual("3 compounds", self.text("#mpw-count"))

        # A part for testing is drawn from the compounds that are ticked
        script("document.querySelector('#mpw-table input[data-tick]').click()")
        percent = self.browser.find_element(By.ID, "sel-percent")
        percent.clear()
        percent.send_keys("50")
        self.click("#sel-draw")
        self.assertEqual("1 for training, 1 for testing, 1 not used", self.text("#mpw-sets"))
        self.click("#sel-clear")
        self.assertEqual("2 for training, 1 not used", self.text("#mpw-sets"))
        self.click("#sel-draw")
        self.shot("27-selection-file")

        # The file that is saved has what the table says
        script("window.saved = []; const send = window.fetch;"
               "window.fetch = (url, init) => send(url, init).then(answer => {"
               " if (String(url).includes('/api/selection')) answer.clone().text()"
               ".then(text => window.saved.push(text)); return answer; });")
        self.click("#sel-save")
        # Named after the molprop file
        self.confirm_save("booze-inter.dat")
        self.wait(lambda b: len(b.execute_script("return window.saved")) == 1)
        self.wait(lambda b: "Saved booze-inter.dat" in b.find_element(By.ID, "toast").text)
        self.assertEqual("", self.errors())
        lines = script("return window.saved")[0].splitlines()
        self.assertEqual(["methanol#water", "water#water"], [line.split("|")[0] for line in lines])
        self.assertEqual(["Test", "Train"], sorted(line.split("|")[1] for line in lines))
        uses = script("return [...document.querySelectorAll('#mpw-table tbody tr')]"
                      ".map(r => r.querySelector('button[data-use]').textContent)")
        self.assertEqual("Not used", uses[0])
        self.assertEqual([("Testing" if line.endswith("Test") else "Training") for line in lines],
                         uses[1:])
        # Nothing ticked: no file
        self.click("#sel-none")
        self.click("#sel-save")
        self.wait(lambda b: "No compound is for training" in b.find_element(By.ID, "toast").text)
        self.assertEqual(1, len(script("return window.saved")))

        # A selection file of the user is opened: the table says what the file says
        self.browser.find_element(By.ID, "sel-file").send_keys(
            str(data / "molprop" / "booze-inter.dat"))
        self.wait(lambda b: "booze-inter.dat" in b.find_element(By.ID, "sel-read").text)
        self.assertEqual("", self.errors())
        self.assertEqual("booze-inter.dat: 2 for training, 1 for testing.",
                         self.text("#sel-read"))
        self.assertEqual("2 for training, 1 for testing", self.text("#mpw-sets"))
        self.assertEqual(everything, ticked())
        self.assertEqual(["Training", "Training", "Testing"], script(
            "return [...document.querySelectorAll('#mpw-table button[data-use]')]"
            ".map(b => b.textContent)"))
        self.shot("28-selection-opened")
        # A comparison uses it, as a training does
        script("window.asked = []; const post = window.fetch;"
               "window.fetch = (url, init) => { if (init && typeof init.body === 'string')"
               " window.asked.push(init.body); return post(url, init); };")
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        request = [body for body in map(json.loads, script("return window.asked"))
                   if body.get("task") == "evaluate"][0]
        self.assertEqual({"test": ["water#water"], "ignore": []}, request["molprop"]["sets"])
        rows = script("return [...document.querySelectorAll('#ev-stats tbody tr')]"
                      ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual({"Train", "Test"}, {row[1] for row in rows})
        # A file that is no selection of these compounds changes nothing
        script("document.getElementById('mpw-content').scrollIntoView()")
        self.browser.find_element(By.ID, "sel-file").send_keys(
            str(data / "molprop" / "booze-mono.dat"))
        self.wait(lambda b: "could not be read" in self.errors())
        self.assertIn("none of the compounds", self.errors())
        self.assertEqual("2 for training, 1 for testing", self.text("#mpw-sets"))

        # A file with single compounds has no monomers to choose from
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: "molprop.xml" in b.find_element(By.ID, "mpw-chips").text)
        self.assertFalse(self.browser.find_element(By.ID, "sel-mono").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "sel-save").is_displayed())

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9d_weights_of_compounds(self):
        """!
        @brief A compound gets a weight in the table of compounds: the
        selection file that is saved and a comparison have it, a selection
        file with weights that is opened fills the table, and a compound
        with weight zero is not used.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "booze-inter.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.assertEqual("", self.errors())
        script = self.browser.execute_script

        def weights():
            return script("return [...document.querySelectorAll("
                          "'#mpw-table input[data-cweight]')].map(f => f.value)")

        def give(row, weight):
            script("const f = document.querySelectorAll('#mpw-table input[data-cweight]')"
                   "[arguments[0]]; f.value = arguments[1];"
                   "f.dispatchEvent(new Event('change', { bubbles: true }));", row, weight)

        def names():
            return script("return [...document.querySelectorAll('#mpw-table tbody tr')]"
                          ".map(r => r.cells[1].textContent)")
        everything = ["methanol#methanol", "methanol#water", "water#water"]
        self.assertEqual(everything, names())
        # Every compound counts once, until the user says otherwise
        self.assertEqual(["1", "1", "1"], weights())
        self.assertEqual("3 for training", self.text("#mpw-sets"))
        give(1, "2.5")
        self.assertEqual("3 for training, 1 with a weight that is not one",
                         self.text("#mpw-sets"))
        # A click in the field does not open the details of the compound
        self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table input[data-cweight]")[1].click()
        self.assertEqual(0, len(self.browser.find_elements(By.CSS_SELECTOR, "#mpw-table tr.sel")))
        self.assertFalse(self.browser.find_element(By.ID, "mpw-detail").is_displayed())
        # No weight below zero, and no text
        for wrong in ("-3", ""):
            give(0, wrong)
            self.wait(lambda b: "number above zero" in b.find_element(By.ID, "toast").text)
            self.assertEqual(["1", "2.5", "1"], weights())
        # The table is sorted by the weights as by the other columns
        self.click('#mpw-table button[data-sort="weight"]')
        self.assertEqual(["1", "1", "2.5"], weights())
        self.assertEqual(["methanol#methanol", "water#water", "methanol#water"], names())
        self.click('#mpw-table button[data-sort="weight"]')
        self.assertEqual(["2.5", "1", "1"], weights())
        self.click('#mpw-table button[data-sort="weight"]')
        self.assertEqual(everything, names())
        self.shot("28b-weights")

        # The file that is saved has the weight, after the data set
        script("window.saved = []; const send = window.fetch;"
               "window.fetch = (url, init) => send(url, init).then(answer => {"
               " if (String(url).includes('/api/selection') && !String(url).includes('/read'))"
               " answer.clone().text().then(text => window.saved.push(text)); return answer; });")
        self.click("#sel-save")
        self.confirm_save("booze-inter.dat")
        self.wait(lambda b: len(b.execute_script("return window.saved")) == 1)
        self.assertEqual("", self.errors())
        self.assertEqual(["methanol#methanol|Train", "methanol#water|Train|2.5",
                          "water#water|Train"], script("return window.saved")[0].splitlines())

        # A comparison gets the weights of the table
        script("window.asked = []; const post = window.fetch;"
               "window.fetch = (url, init) => { if (init && typeof init.body === 'string')"
               " window.asked.push(init.body); return post(url, init); };")
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-pill").text in ("Done", "Failed"))
        self.assertEqual("Done", self.text("#ev-pill"), self.errors())
        request = [body for body in map(json.loads, script("return window.asked"))
                   if body.get("task") == "evaluate"][0]
        self.assertEqual({"methanol#water": 2.5}, request["molprop"]["weights"])
        self.assertNotIn("sets", request["molprop"])
        # A train_ff that knows the weights of compounds tells them in its result
        counted = self.text("#ev-ncomp")
        if "weight" in counted:
            self.assertEqual("3 compounds, 1 with a weight that is not one", counted)
            self.assertIn("methanol#water (Train, weight 2.5, ", "\n".join(
                o.text for o in self.browser.find_elements(By.CSS_SELECTOR,
                                                           "#ev-compsel option")))

        # Weight zero: the compound is not used, as train_ff does
        script("document.getElementById('mpw-content').scrollIntoView()")
        give(1, "0")
        self.wait(lambda b: "has weight zero" in b.find_element(By.ID, "toast").text)
        self.assertEqual("2 for training, 1 not used", self.text("#mpw-sets"))
        self.assertEqual(["1", "1", "1"], weights())
        self.assertEqual([False, True, False], script(
            "return [...document.querySelectorAll('#mpw-table input[data-cweight]')]"
            ".map(f => f.disabled)"))

        # A selection file with weights is opened: the table says what the file says
        with tempfile.TemporaryDirectory() as tmp:
            mine = Path(tmp) / "weighted.dat"
            mine.write_text("methanol#water|Train|50\nmethanol#methanol | Test | 2.5e-1\n"
                            "water#water|Train|0\n")
            self.browser.find_element(By.ID, "sel-file").send_keys(str(mine))
            self.wait(lambda b: "weighted.dat" in b.find_element(By.ID, "sel-read").text)
            self.assertEqual("", self.errors())
            self.assertEqual(["0.25", "50", "1"], weights())
            told = self.text("#sel-read")
            self.assertIn("1 for training, 1 for testing, 1 of the molprop file not used, "
                          "2 with a weight that is not one.", told)
            self.assertIn("1 compound has weight zero and is not used: water#water.", told)
            self.assertEqual("1 for training, 1 for testing, 1 not used, "
                             "2 with a weight that is not one", self.text("#mpw-sets"))
            # And it is saved as it was read
            self.click("#sel-save")
            self.confirm_save("booze-inter.dat")
            self.wait(lambda b: len(b.execute_script("return window.saved")) == 2)
            self.assertEqual(["methanol#methanol|Test|0.25", "methanol#water|Train|50"],
                             script("return window.saved")[1].splitlines())
            # A weight that is no number: the compound is not used, as
            # train_ff does with a warning
            other = Path(tmp) / "wrong.dat"
            other.write_text("methanol#water|Train|many\nwater#water|Train|3\n"
                             "methanol#methanol|Test\n")
            self.browser.find_element(By.ID, "sel-file").send_keys(str(other))
            self.wait(lambda b: "wrong.dat" in b.find_element(By.ID, "sel-read").text)
            self.assertEqual("", self.errors())
            self.assertIn("1 compound has a weight that is not a number that is zero or larger "
                          "and is not used: methanol#water.", self.text("#sel-read"))
            self.assertEqual(["1", "1", "3"], weights())
            self.assertEqual("1 for training, 1 for testing, 1 not used, "
                             "1 with a weight that is not one", self.text("#mpw-sets"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_9e_geometry_of_chosen_compounds(self):
        """!
        @brief The force field workspace takes its geometries from the
        molprop file of the molprop workspace, and from the compounds that
        are ticked there.
        """
        data = Path(TESTDATA)
        self.open_force_fields()
        self.click('#fftabs button[data-tab="geom"]')
        shared = self.browser.find_element(By.ID, "mp-shared")
        run = self.browser.find_element(By.ID, "run-geo")
        self.assertFalse(shared.is_displayed())
        self.browser.find_element(By.ID, "ff-openfile").send_keys(
            str(data / "forcefields" / "ACS-g1.xml"))
        self.wait(lambda b: "ACS-g1.xml" in b.find_element(By.ID, "ffchips").text)
        # A molprop file is opened in its own workspace, and a compound is left out
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.click('#nav button[data-view="force-field"]')
        self.assertTrue(shared.is_displayed())
        self.assertFalse(run.is_enabled())
        shared.click()
        self.assertEqual("molprop.xml · all 3 compounds", self.text("#mp-name"))
        self.assertFalse(shared.is_displayed())
        self.assertTrue(run.is_enabled())
        self.browser.execute_script(
            "document.querySelector('#mpw-table input[data-tick]').click()")
        self.assertEqual("molprop.xml · the 2 of 3 compounds that are ticked in Molprop data",
                         self.text("#mp-name"))
        self.browser.execute_script(
            "window.asked = []; const send = window.fetch;"
            "window.fetch = (url, init) => { if (init && typeof init.body === 'string')"
            " window.asked.push(init.body); return send(url, init); };")
        run.click()
        self.wait(lambda b: b.find_element(By.ID, "geo-pill").text == "Done")
        self.assertEqual("", self.errors())
        self.assertEqual("2", self.text("#geo-ncomp"))
        request = [body for body in map(json.loads, self.browser.execute_script(
            "return window.asked")) if body.get("task") == "geometry_ff"][0]
        self.assertEqual(1, len(request["molprop"]["sets"]["ignore"]))
        self.shot("29-geometry-chosen")
        # The histograms of the geometries, and where the values of a bar come from
        self.wait(lambda b: b.find_element(By.ID, "geo-hist").is_displayed())
        kinds = Select(self.browser.find_element(By.ID, "geo-htype"))
        self.assertTrue(kinds.first_selected_option.text.startswith("Bond lengths"))
        self.assertIn("Angles", [o.text.split(" (")[0] for o in kinds.options])
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#geoplot svg"))
        self.assertIn("values in bins of 1 pm", self.text("#geo-histnote"))
        self.browser.execute_script("document.getElementById('geoplot').scrollIntoView({ block: 'center' })")
        place = self.browser.execute_script("""
            const svg = document.querySelector('#geoplot svg'), box = svg.getBoundingClientRect();
            const scale = box.width / svg.viewBox.baseVal.width;
            const path = [...svg.querySelectorAll('g path')].filter(p => p.getAttribute('stroke-linecap') === 'round')[0];
            const [x, y] = path.getAttribute('d').slice(1).split('h')[0].split(' ').map(Number);
            return [x * scale - box.width / 2, y * scale - box.height / 2];""")
        ActionChains(self.browser).move_to_element_with_offset(
            self.browser.find_element(By.CSS_SELECTOR, "#geoplot svg"),
            int(round(place[0])), int(round(place[1]))).click().perform()
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#geo-samples tbody tr"))
        self.assertRegex(self.text("#geo-bintitle"), r"(?i)^\d+ values? around ")
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#geo-samples tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        for compound, calculation, atoms, value in rows:
            self.assertTrue(compound)
            self.assertRegex(atoms, r"^[A-Z][a-z]?\d+-[A-Z][a-z]?\d+$")
            self.assertTrue(value.endswith("pm"))
        self.shot("29c-geometry-histogram")
        # A click on a value shows its structure, with the atoms of the bond marked
        self.assertFalse(self.browser.find_element(By.ID, "geo-mol").is_displayed())
        self.click("#geo-samples tbody tr td")
        self.wait(lambda b: b.find_element(By.ID, "geo-molnote").text.startswith("Bond "))
        compound, calculation, atoms, value = rows[0]
        note = self.text("#geo-molnote")
        self.assertIn("between %s: %s." % (atoms.replace("-", ", "), value.replace(" pm", " pm")), note)
        self.assertNotIn("do not match", note)
        self.assertEqual(compound, self.text("#geo-molname"))
        self.assertIn(calculation, self.text("#geo-molwhat"))
        self.assertIn("sel", self.browser.find_element(By.CSS_SELECTOR, "#geo-samples tbody tr").get_attribute("class"))
        self.assertTrue(self.browser.find_elements(By.CSS_SELECTOR, "#gl4 canvas"))
        self.assertEqual("", self.errors())
        self.browser.execute_script("document.getElementById('geo-mol').scrollIntoView({ block: 'center' })")
        time.sleep(0.5)
        self.shot("29d-geometry-structure")
        self.click("#geo-molreset")
        self.click("#geo-molclose")
        self.assertFalse(self.browser.find_element(By.ID, "geo-mol").is_displayed())
        self.assertEqual([], self.browser.find_elements(By.CSS_SELECTOR, "#geo-samples tbody tr.sel"))
        # Zoomed and moved out of sight, and back with Reset zoom
        self.zoomed_out_of_sight("geoplot", lambda: self.browser.execute_script(
            "return [...document.querySelectorAll('#geoplot svg > text')].map(t => t.textContent).join(' ')"))
        # Another kind of geometry
        kinds.select_by_value("ANGLES")
        self.wait(lambda b: "values in bins of 0.5 degrees" in b.find_element(By.ID, "geo-histnote").text)
        self.assertEqual("", self.errors())
        # Nothing ticked: nothing to take geometries from
        self.browser.execute_script(
            "document.querySelector('#mpw-table input[data-all]').click();"
            "if (document.querySelector('#mpw-table input[data-all]').checked)"
            " document.querySelector('#mpw-table input[data-all]').click()")
        run.click()
        self.wait(lambda b: "No compound is ticked" in b.find_element(By.ID, "toast").text)
        # A file of its own takes the place of the shared one
        self.browser.find_element(By.ID, "mp-file").send_keys(str(data / "molprop" / "molprop.xml"))
        self.wait(lambda b: b.find_element(By.ID, "mp-name").text == "molprop.xml")
        self.assertTrue(shared.is_displayed())

    # --- the cluster for long jobs ---

    def test_9f_screen_modes(self):
        """!
        @brief The button in the top bar goes from light to dark to hippy
        and back, the tab Settings offers the three; the choice is in the
        file with the settings and the page starts in it the next time.
        """
        import json  # pylint: disable=import-outside-toplevel
        # The tests of the cluster start without a file with settings
        self.addCleanup(lambda: self.config.unlink(missing_ok=True))
        self.open_page()
        root = lambda:self.browser.find_element(By.TAG_NAME, "html").get_attribute("data-theme")
        background = lambda: self.browser.execute_script(
            "return getComputedStyle(document.body).backgroundColor")
        self.assertEqual("light", root())
        self.assertEqual("Light", self.text("#theme"))
        light = background()
        self.click("#theme")
        self.assertEqual("dark", root())
        self.assertEqual("Dark", self.text("#theme"))
        self.assertEqual("rgb(0, 0, 0)", background())
        self.wait(lambda b: self.config.is_file()
                  and json.loads(self.config.read_text()).get("appearance") == {"theme": "dark"})
        self.click("#theme")
        self.assertEqual("hippy", root())
        self.assertNotIn(background(), (light, "rgb(0, 0, 0)"))
        frame = self.browser.execute_script(
            "return getComputedStyle(document.querySelector('.card')).borderTopWidth")
        self.assertEqual("4px", frame)
        self.shot("40-hippy")
        self.click("#theme")
        self.assertEqual("light", root())
        self.assertEqual(light, background())
        # The tab Settings, and the page that is opened again
        self.click('#nav button[data-view="settings"]')
        self.assertTrue(self.browser.find_element(By.ID, "view-settings").is_displayed())
        self.click('#set-theme button[data-v="dark"]')
        self.assertEqual("dark", root())
        self.assertEqual("Dark", self.text("#theme"))
        self.wait(lambda b: json.loads(self.config.read_text()).get("appearance") == {"theme": "dark"})
        self.open_page()
        self.assertEqual("dark", root())
        self.click('#nav button[data-view="settings"]')
        self.assertEqual("true", self.browser.find_element(
            By.CSS_SELECTOR, '#set-theme button[data-v="dark"]').get_attribute("aria-pressed"))
        self.click('#set-theme button[data-v="light"]')
        self.wait(lambda b: json.loads(self.config.read_text()).get("appearance") == {"theme": "light"})
        self.assertEqual("", self.errors())

    def test_a_cluster_settings(self):
        """!
        @brief The user gives the server, the user name and the working
        directory; they are kept in a file and are there when the page is
        opened again, and the login is tested.
        """
        import json  # pylint: disable=import-outside-toplevel
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.assertTrue(self.browser.find_element(By.ID, "view-cluster").is_displayed())
        # As soon as the page has the settings
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").text)
        self.assertIn("tab Settings", self.text("#cl-chips"))
        # The settings are in the tab Settings, to which the tab Cluster leads
        self.click("#cl-tosettings")
        self.assertTrue(self.browser.find_element(By.ID, "view-settings").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("true", self.browser.find_element(
            By.CSS_SELECTOR, '#nav button[data-view="settings"]').get_attribute("aria-selected"))
        self.assertTrue(self.browser.find_element(By.ID, "set-cluster").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "cl-check").is_enabled())
        self.assertFalse(self.browser.find_element(By.ID, "cl-forget").is_displayed())
        self.assertIn(str(self.config), self.text("#cl-file"))

        def fill(server, user, workdir):
            for field, value in (("cl-server", server), ("cl-user", user), ("cl-workdir", workdir)):
                box = self.browser.find_element(By.ID, field)
                box.clear()
                box.send_keys(value)
        def value(field):
            return self.browser.find_element(By.ID, field).get_attribute("value")
        # What is proposed: the module ACT and the partitions of csb
        self.assertEqual(("module", "ACT", "CLUSTER,CLUSTER-AMD", "GPU,CLUSTER-AMD", "gpu:1", "",
                          "srun", "alexandria", "120"),
                         tuple(value(f) for f in ("cl-load", "cl-loadname", "cl-partition",
                                                  "cl-gpupartition", "cl-gres", "cl-account",
                                                  "cl-launcher", "cl-program", "cl-poll")))
        self.assertEqual("Name of the module", self.text("#cl-loadlabel"))
        # Settings that cannot be are refused and not kept
        fill("-oProxyCommand=evil", "spoel", "act")
        self.click("#cl-save")
        self.wait(lambda b: "name of a server" in self.errors())
        self.assertFalse(self.config.exists())
        fill("good", "spoel", "act/jobs/")
        # ACT from a file that the shell reads, and other partitions
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("source")
        self.assertEqual("The file, with its path", self.text("#cl-loadlabel"))
        for field, text in (("cl-loadname", "/opt/act/bin/ACTRC"), ("cl-partition", "cpu,cpu-long")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(text)
        self.click("#cl-save")
        self.wait(lambda b: "spoel@good" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.assertEqual("", self.errors())
        self.assertIn("cpu,cpu-long", self.browser.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        kept = {"server": "good", "user": "spoel", "workdir": "act/jobs",
                "load": "source", "load_name": "/opt/act/bin/ACTRC", "partition": "cpu,cpu-long",
                "gpu_partition": "GPU,CLUSTER-AMD", "gpu_gres": "gpu:1", "account": "",
                "launcher": "srun", "program": "alexandria", "poll_seconds": 120}
        # Named after its server, the default as the first cluster
        self.assertEqual({"clusters": {"default": "good", "list": [dict({"name": "good"}, **kept)]},
                          "cluster": kept}, json.loads(self.config.read_text()))
        self.assertEqual("good", self.browser.find_element(By.ID, "cl-name").get_attribute("value"))
        self.assertTrue(self.browser.find_element(By.ID, "cl-default").is_selected())
        self.assertEqual("act/jobs", value("cl-workdir"))
        # Nothing to load: the field for it goes away
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
        self.assertFalse(self.browser.find_element(By.ID, "cl-loadfield").is_displayed())
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("source")
        self.click("#cl-save")
        self.wait(lambda b: b.find_element(By.ID, "cl-check").is_enabled())
        # The login
        self.click("#cl-check")
        self.wait(lambda b: b.find_element(By.ID, "cl-checkpill").text == "Ready")
        self.assertIn("The login works", self.text("#cl-result"))
        self.assertIn("slurm 23.02.7", self.text("#cl-result"))
        self.assertEqual(1, len(self.cluster.calls()))
        self.shot("30-cluster")
        # A change has to be saved before it is tested
        self.browser.find_element(By.ID, "cl-workdir").send_keys("/nothere")
        self.assertFalse(self.browser.find_element(By.ID, "cl-check").is_enabled())
        self.click("#cl-save")
        self.wait(lambda b: b.find_element(By.ID, "cl-check").is_enabled())
        self.click("#cl-check")
        self.wait(lambda b: b.find_element(By.ID, "cl-checkpill").text == "Not ready")
        self.assertIn("is not there", self.text("#cl-result"))

        # A second cluster, under a name of its own
        (self.cluster.dir / "home" / "act" / "other").mkdir(exist_ok=True)
        which = Select(self.browser.find_element(By.ID, "cl-which"))
        self.assertEqual(["good (default)", "New cluster…"], [o.text for o in which.options])
        which.select_by_value("@new")
        self.assertEqual("", self.browser.find_element(By.ID, "cl-server").get_attribute("value"))
        self.assertEqual("CLUSTER,CLUSTER-AMD", self.browser.find_element(By.ID, "cl-partition").get_attribute("value"))
        self.assertFalse(self.browser.find_element(By.ID, "cl-default").is_selected())
        self.assertFalse(self.browser.find_element(By.ID, "cl-check").is_enabled())
        self.assertFalse(self.browser.find_element(By.ID, "cl-forget").is_displayed())
        for field, text in (("cl-name", "other"), ("cl-server", "good"), ("cl-user", "spoel"),
                            ("cl-workdir", "act/other")):
            self.browser.find_element(By.ID, field).send_keys(text)
        self.click("#cl-save")
        self.wait(lambda b: "other" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.assertEqual("", self.errors())
        self.assertEqual(["good (default)", "other", "New cluster…"], [o.text for o in which.options])
        self.assertEqual("other", which.first_selected_option.get_attribute("value"))
        written = json.loads(self.config.read_text())
        self.assertEqual(["good", "other"], [c["name"] for c in written["clusters"]["list"]])
        self.assertEqual("good", written["clusters"]["default"])
        # Its login is tested, not that of the other one
        self.click("#cl-check")
        self.wait(lambda b: b.find_element(By.ID, "cl-checkpill").text == "Ready")
        self.assertIn("act/other", self.text("#cl-result"))
        # A name that is taken is refused
        which.select_by_value("@new")
        for field, text in (("cl-name", "good"), ("cl-server", "good"), ("cl-user", "spoel"),
                            ("cl-workdir", "act/jobs")):
            self.browser.find_element(By.ID, field).send_keys(text)
        self.click("#cl-save")
        self.wait(lambda b: "There is a cluster good already" in self.errors())
        # The other one becomes the default
        which.select_by_value("other")
        self.assertEqual("act/other", self.browser.find_element(By.ID, "cl-workdir").get_attribute("value"))
        self.click("#cl-default")
        self.click("#cl-save")
        self.wait(lambda b: json.loads(self.config.read_text())["clusters"]["default"] == "other")
        self.assertEqual(["good", "other (default)", "New cluster…"], [o.text for o in which.options])
        self.assertTrue(self.browser.find_element(By.ID, "cl-default").get_attribute("disabled"))
        self.click('#nav button[data-view="cluster"]')
        chips = self.text("#cl-chips")
        self.assertIn("other (default) · jobs go to spoel@good in act/other", chips)
        self.assertIn("good · jobs go to spoel@good in act/jobs/nothere", chips)
        self.shot("30b-two-clusters")
        # Forgotten, the first one is the default again
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")
        self.wait(lambda b: [o.text for o in which.options] == ["good (default)", "New cluster…"])
        self.assertEqual("good", json.loads(self.config.read_text())["clusters"]["default"])
        # The page is opened again: the settings are those of the file
        self.open_page()
        self.click('#nav button[data-view="settings"]')
        self.wait(lambda b: b.find_element(By.ID, "cl-server").get_attribute("value") == "good")
        self.assertEqual("act/jobs/nothere", self.browser.find_element(
            By.ID, "cl-workdir").get_attribute("value"))
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.assertEqual({}, json.loads(self.config.read_text()))
        self.assertEqual("", self.browser.find_element(By.ID, "cl-server").get_attribute("value"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_f_job_on_another_cluster(self):
        """!
        @brief With two clusters a job can go to either: the list of the
        job offers them, the default first, and the job is shown with the
        cluster it goes to. With one cluster there is no list.
        """
        data = Path(TESTDATA)
        (self.cluster.dir / "home" / "act" / "other").mkdir(exist_ok=True)
        self.open_page()
        self.click('#nav button[data-view="settings"]')

        def add(name, workdir):
            Select(self.browser.find_element(By.ID, "cl-which")).select_by_value("@new")
            for field, text in (("cl-name", name), ("cl-server", "good"), ("cl-user", "spoel"),
                                ("cl-workdir", workdir)):
                self.browser.find_element(By.ID, field).send_keys(text)
            Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
            self.click("#cl-save")
            self.wait(lambda b: name in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, "#cl-which option"))
        add("csb", "act/jobs")
        self.click('#nav button[data-view="molecule"]')
        self.browser.find_element(By.ID, "fffile").send_keys(str(data / "forcefields" / "SPCE.xml"))
        self.browser.find_element(By.ID, "molfile").send_keys(str(data / "molecules" / "water_dimer.pdb"))
        self.wait(lambda b: b.find_element(By.ID, "run-b2").is_enabled())
        self.click('#tasks button[data-tab="b2"]')
        self.click('#b2-place button[data-v="cluster"]')
        # One cluster: nothing to choose
        self.assertFalse(self.browser.find_element(By.ID, "b2-on").is_displayed())
        self.click('#nav button[data-view="settings"]')
        add("dardel", "act/other")
        self.assertEqual("", self.errors())
        self.click('#nav button[data-view="molecule"]')
        on = Select(self.browser.find_element(By.ID, "b2-on"))
        self.assertTrue(self.browser.find_element(By.ID, "b2-on").is_displayed())
        self.assertEqual(["csb (default)", "dardel"], [o.text for o in on.options])
        self.assertEqual("csb", on.first_selected_option.get_attribute("value"))
        box = self.browser.find_element(By.ID, "b2-maxdimer")
        box.clear()
        box.send_keys("16")
        name = self.browser.find_element(By.ID, "b2-jobname")
        name.send_keys("virial-9")
        self.click("#run-b2")
        self.wait(lambda b: b.find_element(By.ID, "b2-job").is_displayed())
        self.assertEqual("virial-9 · csb · spoel@good:act/jobs/virial-9", self.browser.find_element(By.ID, "b2-jobwhere").get_attribute("textContent"))
        # Another cluster: the job that was shown is no more
        on.select_by_value("dardel")
        self.assertFalse(self.browser.find_element(By.ID, "b2-job").is_displayed())
        self.click("#run-b2")
        self.wait(lambda b: b.find_element(By.ID, "b2-job").is_displayed())
        self.assertEqual("virial-9 · dardel · spoel@good:act/other/virial-9", self.browser.find_element(By.ID, "b2-jobwhere").get_attribute("textContent"))
        self.shot("36b-job-on-another-cluster")
        self.click("#b2-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("", self.errors())
        self.assertTrue((self.cluster.dir / "home" / "act" / "other" / "virial-9" / "job.sh").is_file())
        row = self.browser.execute_script(
            "const r = document.querySelector('#cj-table tbody tr[data-job=\"virial-9\"]');"
            "return r ? [...r.cells].map(c => c.textContent) : null")
        self.assertEqual("dardel · spoel@good:act/other/virial-9", row[6])
        # Done, it comes by itself: the page goes to its tab
        def finished(_browser):
            if row_of("virial-9")[2] == "Finished":
                return True
            if self.browser.find_element(By.ID, "cj-ask").is_enabled():
                self.click("#cj-ask")
            time.sleep(1)
            return False

        def row_of(job):
            return self.browser.execute_script(
                "const r = document.querySelector('#cj-table tbody tr[data-job=\"' + arguments[0] + '\"]');"
                "return r ? [...r.cells].map(c => c.textContent) : null", job)
        self.wait(finished, 120)
        self.wait(lambda b: b.find_element(By.ID, "tab-b2").is_displayed())
        self.assertIn("job virial-9 on the cluster", self.text("#b2-plotnote"))
        # Take the job and the clusters away again
        self.click('#nav button[data-view="cluster"]')
        while self.browser.find_elements(By.CSS_SELECTOR, '#cj-table tr[data-job="virial-9"] button[data-act="forget"]'):
            self.click('#cj-table tr[data-job="virial-9"] button[data-act="forget"]')
            self.click('#cj-table tr[data-job="virial-9"] button[data-act="forget"]')
            time.sleep(0.3)
        self.click('#nav button[data-view="settings"]')
        for _ in range(2):
            self.click("#cl-forget")
            time.sleep(0.3)
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_d_molecule_jobs_on_the_cluster(self):
        """!
        @brief The second virial coefficient and a simulation with OpenMM of
        a molecule go to the cluster; their results are shown in the
        molecule workspace. A directory stands in for the cluster.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.click('#nav button[data-view="settings"]')
        for field, value in (("cl-server", "good"), ("cl-user", "spoel"),
                             ("cl-workdir", "act/jobs")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
        self.click("#cl-save")
        self.wait(lambda b: "spoel@good" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.click('#nav button[data-view="molecule"]')
        self.browser.find_element(By.ID, "fffile").send_keys(str(data / "forcefields" / "SPCE.xml"))
        self.browser.find_element(By.ID, "molfile").send_keys(str(data / "molecules" / "water_dimer.pdb"))
        self.wait(lambda b: b.find_element(By.ID, "run-b2").is_enabled())

        # The second virial coefficient on four processes of the cluster
        self.click('#tasks button[data-tab="b2"]')
        self.assertTrue(self.browser.find_element(By.ID, "b2-where").is_displayed())
        self.click('#b2-place button[data-v="cluster"]')
        self.assertEqual("Show the job…", self.text("#run-b2"))
        self.assertFalse(self.browser.find_element(By.ID, "b2-procfield").is_displayed())
        self.assertIn("its files are put in %s," % self.settings.work_dir, self.text("#b2-comes"))
        for field, value in (("b2-jobname", "virial-1"), ("b2-tasks", "4"), ("b2-maxdimer", "16")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.click("#run-b2")
        self.wait(lambda b: b.find_element(By.ID, "b2-job").is_displayed())
        # The script has long lines: its box scrolls, the page does not
        sizes = self.fits_the_window("b2-jobscript")
        self.assertGreater(sizes[2], sizes[3])
        script = self.text("#b2-jobscript")
        self.assertIn("#SBATCH -n 4", script)
        self.assertIn("srun alexandria b2 ", script)
        self.assertIn(" -maxdimer 16", script)
        self.click("#b2-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("", self.errors())

        # A simulation with OpenMM on a GPU of the cluster
        self.click('#nav button[data-view="molecule"]')
        self.click('#tasks button[data-tab="openmm"]')
        self.click('#omm-place button[data-v="cluster"]')
        self.assertEqual("Show the job…", self.text("#run-omm"))
        name = self.browser.find_element(By.ID, "omm-jobname")
        name.send_keys("md-1")
        self.click("#omm-gpu")
        self.click("#run-omm")
        self.wait(lambda b: b.find_element(By.ID, "omm-job").is_displayed())
        self.fits_the_window("omm-jobscript")
        script = self.text("#omm-jobscript")
        self.assertIn("python3 run.py", script)
        self.assertIn("#SBATCH --gres=", script)
        files = self.browser.execute_script(
            "return [...document.querySelectorAll('#omm-jobfiles tbody tr')].map(r => r.cells[0].textContent)")
        self.assertEqual(["conf.pdb", "openmm.xml", "run.py", "simulation.dat"], files)
        self.shot("36-openmm-job-shown")
        self.click("#omm-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("", self.errors())

        # Both are done when the cluster is asked; their results are shown
        def row(job):
            return self.browser.execute_script(
                "const r = document.querySelector('#cj-table tbody tr[data-job=\"' + arguments[0] + '\"]');"
                "return r ? [...r.cells].map(c => c.textContent) : null", job)
        self.wait(lambda b: row("virial-1") is not None and row("md-1") is not None)

        def asked_until_done(_browser):
            # The cluster is not asked again within a short time, as after another test
            if row("virial-1")[2] == "Finished" and row("md-1")[2] == "Finished":
                return True
            if self.browser.find_element(By.ID, "cj-ask").is_enabled():
                self.click("#cj-ask")
            time.sleep(1)
            return False
        self.wait(asked_until_done, 180)
        # The second virial coefficient comes by itself: its plots are shown,
        # and its files are in the working directory
        self.wait(lambda b: b.find_element(By.ID, "b2-plotnote").get_attribute("textContent") != "")
        if not self.browser.find_element(By.ID, "tab-b2").is_displayed():
            # It was done before the other job was sent: then the page stays where the user is
            self.click('#nav button[data-view="molecule"]')
            self.click('#tasks button[data-tab="b2"]')
        self.wait(lambda b: b.find_element(By.ID, "tab-b2").is_displayed())
        self.wait(lambda b: b.find_element(By.ID, "b2-mayer").is_displayed())
        self.assertIn("job virial-1 on the cluster", self.text("#b2-plotnote"))
        self.assertEqual(["Total", "Classical"], [g.text for g in self.browser.find_elements(
            By.CSS_SELECTOR, "#b2plot g.legend")])
        self.assertEqual(["300 K", "400 K"], [g.text for g in self.browser.find_elements(
            By.CSS_SELECTOR, "#b2mayerplot g.legend")])
        delivered = self.settings.work_dir / "virial-1"
        self.assertEqual("The files of the job are in %s." % delivered, self.text("#b2-files"))
        self.assertLessEqual({"B2T.xvg", "mayer.xvg", "b2.json"},
                             {p.name for p in delivered.iterdir()})
        self.assertEqual("", self.errors())
        self.browser.execute_script("document.getElementById('b2plot').scrollIntoView()")
        self.shot("38-second-virial-from-the-cluster")
        self.click('#nav button[data-view="cluster"]')
        self.click('#cj-table tr[data-job="md-1"] button[data-act="open"]')
        self.wait(lambda b: b.find_element(By.ID, "omm-result").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "tab-openmm").is_displayed())
        self.assertIn("2 points", self.text("#omm-note"))
        self.assertIn("md-1", self.text("#omm-resulttitle").lower())
        self.shot("37-openmm-results")
        self.click('#nav button[data-view="cluster"]')
        self.click('#cj-table tr[data-job="virial-1"] button[data-act="open"]')
        self.wait(lambda b: b.find_element(By.ID, "tab-b2").is_displayed())
        self.wait(lambda b: b.find_element(By.ID, "b2-plotnote").text != "")
        self.assertEqual("", self.errors())

        # Take the jobs and the cluster away again
        self.click('#nav button[data-view="cluster"]')
        while self.browser.find_elements(By.CSS_SELECTOR, '#cj-table button[data-act="forget"]'):
            self.click('#cj-table button[data-act="forget"]')
            self.click('#cj-table button[data-act="forget"]')
            time.sleep(0.3)
        self.wait(lambda b: b.find_element(By.ID, "cj-empty").is_displayed())
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))

    def test_b_job_on_the_cluster(self):
        """!
        @brief The comparison of a force field with a molprop file goes to
        the cluster: the job is shown, sent, followed in the tab Cluster,
        and its results are shown as those of a comparison on this
        computer. A directory stands in for the cluster.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.assertTrue(self.browser.find_element(By.ID, "cj-empty").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "cj-ask").is_enabled())
        self.click('#nav button[data-view="settings"]')
        for field, value in (("cl-server", "good"), ("cl-user", "spoel"),
                             ("cl-workdir", "act/jobs")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
        self.click("#cl-save")
        self.wait(lambda b: "spoel@good" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        logins = len(self.cluster.calls())

        # The comparison, with the choice of where it runs
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "ev-where").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "ev-clusteropts").is_displayed())
        self.assertEqual("Compare", self.text("#run-ev"))
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        self.click('#ev-place button[data-v="cluster"]')
        self.assertTrue(self.browser.find_element(By.ID, "ev-clusteropts").is_displayed())
        self.assertEqual("Show the job…", self.text("#run-ev"))
        for field, value in (("ev-jobname", "dimers-1"), ("ev-tasks", "2"), ("ev-hours", "1.5")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.click("#ev-gpu")
        self.browser.execute_script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-job").is_displayed())
        self.assertEqual("", self.errors())
        self.assertEqual("dimers-1 · spoel@good:act/jobs/dimers-1", self.text("#ev-jobwhere"))
        self.fits_the_window("ev-jobscript")
        script = self.text("#ev-jobscript")
        for line in ("#SBATCH --job-name=dimers-1", "#SBATCH --partition=GPU,CLUSTER-AMD",
                     "#SBATCH --gres=gpu:1", "#SBATCH -n 2", "#SBATCH --time=0-01:30:00"):
            self.assertIn(line, script)
        self.assertIn("srun alexandria train_ff ", script)
        self.assertIn(" -ff ff.xml ", script)
        self.assertIn(" -mp mp.xml ", script)
        self.assertIn(" -sel selection.dat", script)
        # No name of a file of this computer
        self.assertNotIn(self._tmp.name, script)
        files = self.browser.execute_script(
            "return [...document.querySelectorAll('#ev-jobfiles tbody tr')]"
            ".map(r => r.cells[0].textContent)")
        self.assertEqual(["ff.xml", "mp.xml", "selection.dat"], files)
        # Showing the job logs in nowhere
        self.assertEqual(logins, len(self.cluster.calls()))
        self.browser.execute_script("document.getElementById('ev-job').scrollIntoView()")
        self.shot("31-cluster-job-shown")

        # Sent: the tab Cluster follows it
        self.click("#ev-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("", self.errors())
        self.assertEqual(logins + 1, len(self.cluster.calls()))

        def row():
            return self.browser.execute_script(
                "const r = document.querySelector('#cj-table tbody tr[data-job=\"dimers-1\"]');"
                "return r ? [...r.cells].map(c => c.textContent) : null")
        self.wait(lambda b: row() is not None)
        self.assertEqual(["dimers-1", "Compare a force field with the data of a molprop file",
                          "Waiting"], row()[:3])
        self.assertEqual("4242", row()[3])
        self.assertEqual("2 processes, 1 h 30 min, GPU", row()[5])
        self.assertEqual("spoel@good:act/jobs/dimers-1", row()[6])
        self.assertIn("Stop", row()[7])
        self.assertIn("1 not done", self.text("#cj-note"))
        remote = self.cluster.dir / "home" / "act" / "jobs" / "dimers-1"
        self.assertEqual(3, len((remote / "selection.dat").read_text().splitlines()))
        self.assertIn("alexandria_chemistry", (remote / "ff.xml").read_text()[:400])

        # The user asks: one login for the state and one for the results
        self.assertTrue(self.browser.find_element(By.ID, "cj-ask").is_enabled())
        self.click("#cj-ask")
        self.wait(lambda b: row()[2] == "Finished")
        self.assertEqual(logins + 3, len(self.cluster.calls()))
        self.assertIn("Show results", row()[7])
        self.assertIn("Forget", row()[7])
        self.assertEqual("", self.text("#cj-note"))
        self.assertFalse(self.browser.find_element(By.ID, "cj-ask").is_enabled())
        self.assertIn("cluster", self.text("#cj-kept"))
        self.shot("32-cluster-jobs")

        # The results, where those of a comparison on this computer are
        self.click('#cj-table button[data-act="open"]')
        self.wait(lambda b: b.find_element(By.ID, "ev-result").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "view-molprop").is_displayed())
        self.assertEqual("", self.errors())
        self.assertIn("job dimers-1 on the cluster", self.text("#ev-source"))
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#ev-stats tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual(["Interaction energy", "Train", "2", "1"], rows[0][:4])
        self.wait(lambda b: len(b.find_elements(By.CSS_SELECTOR, "#evplot svg path")) >= 2)
        self.assertIn("2 Train", self.text("#ev-plotnote"))
        saved = self.saved_file("#ev-data", "evaluate-INTERACTION.xvg", "@")
        self.assertIn("-20 -19", saved)
        self.shot("33-cluster-results")
        self.assertEqual(logins + 3, len(self.cluster.calls()))

        # The page is opened again: the job is still there, and is forgotten
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.wait(lambda b: row() is not None)
        self.assertEqual("Finished", row()[2])
        self.click('#cj-table button[data-act="forget"]')
        self.assertIn("with its results here?", row()[7])
        self.click('#cj-table button[data-act="forget"]')
        self.wait(lambda b: b.find_element(By.ID, "cj-empty").is_displayed())
        self.assertTrue((remote / "job.sh").is_file())
        self.assertEqual(logins + 3, len(self.cluster.calls()))
        # Without a cluster the comparison runs on this computer only
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.click('#nav button[data-view="molprop"]')
        self.assertFalse(self.browser.find_element(By.ID, "ev-where").is_displayed())

    def test_e_failed_job_on_the_cluster(self):
        """!
        @brief A job that fails tells why in the tab Cluster, with the lines
        of its output that tell it; the output is shown at such a line, and
        the job is sent again with other processes, its files copied on the
        cluster. A directory stands in for the cluster.
        """
        data = Path(TESTDATA)
        fail = self.cluster.dir / "fail"
        self.addCleanup(lambda: fail.unlink(missing_ok=True))
        fail.write_text("Error: Cannot make topology for water\n"
                        + "Fatal: Training set is empty on one or more of the nodes\n" * 4)
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.click('#nav button[data-view="settings"]')
        for field, value in (("cl-server", "good"), ("cl-user", "spoel"),
                             ("cl-workdir", "act/jobs")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
        self.click("#cl-save")
        self.wait(lambda b: "spoel@good" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "mpdimer.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "ACS-pol.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        self.click('#ev-place button[data-v="cluster"]')
        for field, value in (("ev-jobname", "failing-1"), ("ev-tasks", "4")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.browser.execute_script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-job").is_displayed())
        self.click("#ev-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())

        def state(name):
            return self.browser.execute_script(
                "const r = document.querySelector('#cj-table tbody tr[data-job=\"%s\"]');"
                "return r ? r.cells[2].textContent : null" % name)
        self.wait(lambda b: state("failing-1") == "Waiting")
        # The user may ask once in half a minute: an earlier test may just have asked
        clicked = [0.0]

        def failed(browser):
            if state("failing-1") == "Failed":
                return True
            ask = browser.find_element(By.ID, "cj-ask")
            if ask.is_enabled() and time.time() - clicked[0] > 5:
                clicked[0] = time.time()
                ask.click()
            return False
        self.wait(failed)
        self.assertEqual("", self.errors())
        reason = self.text("#cj-table .diag-reason")
        self.assertEqual("alexandria stopped: Training set is empty on one or more of the nodes",
                         reason)
        self.assertIn("Each of the 4 processes", self.text("#cj-table .diag"))
        self.assertIn("1 compound got no topology with this force field: water.",
                      self.text("#cj-table .diag"))
        lines = self.browser.execute_script(
            "return [...document.querySelectorAll('#cj-table .diag-lines li')]"
            ".map(li => li.textContent)")
        self.assertEqual("slurm.out:2Fatal: Training set is empty on one or more of the nodes×4",
                         lines[0])
        self.shot("35-cluster-failed")

        # The output, at the line that tells
        self.click('#cj-table .diag-lines button[data-line="2"]')
        self.wait(lambda b: b.find_element(By.ID, "cj-viewer").is_displayed())
        self.assertEqual("failing-1 · slurm.out", self.text("#cj-paneltitle"))
        marked = self.browser.execute_script(
            "return [...document.querySelectorAll('#cj-view mark')].map(m => [m.dataset.line, "
            "m.className])")
        self.assertIn(["2", "here"], marked)
        self.assertIn(["1", ""], marked)
        self.shot("35b-cluster-output")
        files = self.browser.execute_script(
            "return [...document.querySelectorAll('#cj-viewfiles button')].map(b => b.textContent)")
        self.assertIn("job.sh", files)
        self.click('#cj-viewfiles button[data-v="job.sh"]')
        self.wait(lambda b: "#SBATCH -n 4" in b.find_element(By.ID, "cj-view").get_attribute("textContent"))
        self.assertEqual("failing-1 · job.sh", self.text("#cj-paneltitle"))

        # Sent again with one process: the files are copied on the cluster
        fail.unlink()
        logins = len(self.cluster.calls())
        self.click('#cj-table .diag button[data-act="again"]')
        self.wait(lambda b: b.find_element(By.ID, "cj-again").is_displayed())
        self.assertFalse(self.browser.find_element(By.ID, "cj-viewer").is_displayed())
        self.assertEqual("4", self.browser.find_element(By.ID, "cj-again-tasks").get_attribute("value"))
        self.assertIn("fewer processes", self.text("#cj-againnote"))
        box = self.browser.find_element(By.ID, "cj-again-tasks")
        box.clear()
        box.send_keys("1")
        self.click("#cj-again-show")
        self.wait(lambda b: b.find_element(By.ID, "cj-again-job").is_displayed())
        self.assertEqual("failing-1-r2", self.browser.find_element(
            By.ID, "cj-again-name").get_attribute("value"))
        self.assertIn("#SBATCH -n 1", self.text("#cj-again-script"))
        self.fits_the_window("cj-again-script")
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#cj-again-files tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual([["ff.xml", "copied from failing-1"], ["mp.xml", "copied from failing-1"],
                          ["selection.dat", "copied from failing-1"]], rows)
        self.assertEqual(logins, len(self.cluster.calls()))
        self.shot("36-cluster-again")
        self.click("#cj-again-send")
        self.wait(lambda b: state("failing-1-r2") == "Waiting")
        self.assertEqual("", self.errors())
        self.assertFalse(self.browser.find_element(By.ID, "cj-panel").is_displayed())
        self.assertEqual(logins + 1, len(self.cluster.calls()))
        remote = self.cluster.dir / "home" / "act" / "jobs" / "failing-1-r2"
        self.assertEqual("0\n", (remote / "act-exit-status").read_text())
        self.assertEqual((remote.parent / "failing-1" / "mp.xml").read_bytes(),
                         (remote / "mp.xml").read_bytes())
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_c_training_on_the_cluster(self):
        """!
        @brief A training goes to the cluster with an individual for each
        process of the job. The tab Cluster tells how far it is, and its
        results are the trained parameters, how the training went and the
        comparison of the trained force field. A directory stands in for
        the cluster, and a script for the program there.
        """
        data = Path(TESTDATA)
        self.open_page()
        self.click('#nav button[data-view="cluster"]')
        self.click('#nav button[data-view="settings"]')
        for field, value in (("cl-server", "good"), ("cl-user", "spoel"),
                             ("cl-workdir", "act/jobs")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        Select(self.browser.find_element(By.ID, "cl-load")).select_by_value("none")
        self.click("#cl-save")
        self.wait(lambda b: "spoel@good" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))
        logins = len(self.cluster.calls())

        self.click('#nav button[data-view="molprop"]')
        self.browser.find_element(By.ID, "mpw-file").send_keys(
            str(data / "molprop" / "booze-mono.xml"))
        self.wait(lambda b: b.find_element(By.ID, "ev-card").is_displayed())
        self.browser.find_element(By.ID, "ev-fffile").send_keys(
            str(data / "forcefields" / "halgren-PG.xml"))
        Select(self.browser.find_element(By.ID, "ev-ff")).select_by_value("upload")
        self.click('#ev-what button[data-v="train"]')
        self.assertTrue(self.browser.find_element(By.ID, "ev-where").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "tr-procfield").is_displayed())
        self.browser.execute_script("document.getElementById('ev-where').scrollIntoView()")
        self.click('#ev-place button[data-v="cluster"]')
        # The processes are those of the job, two at least for this optimizer
        self.assertFalse(self.browser.find_element(By.ID, "tr-procfield").is_displayed())
        self.assertEqual("1", self.browser.find_element(By.ID, "ev-tasks").get_attribute("value"))
        Select(self.browser.find_element(By.ID, "tr-optimizer")).select_by_value("HYBRID")
        self.assertEqual("4", self.browser.find_element(By.ID, "ev-tasks").get_attribute("value"))
        self.assertEqual("Show the job…", self.text("#run-ev"))
        for field, value in (("tr-fit", "De b"), ("tr-iter", "20"), ("tr-gen", "3"),
                             ("ev-jobname", "train-1")):
            box = self.browser.find_element(By.ID, field)
            box.clear()
            box.send_keys(value)
        self.browser.execute_script("document.getElementById('run-ev').scrollIntoView()")
        self.click("#run-ev")
        self.wait(lambda b: b.find_element(By.ID, "ev-job").is_displayed() or self.errors())
        self.assertEqual("", self.errors())
        self.fits_the_window("ev-jobscript")
        script = self.text("#ev-jobscript")
        for part in ("#SBATCH -n 4", "srun alexandria train_ff ", " -optimizer HYBRID ",
                     " -fit 'De b' ", " -max_generations 3 ", " -max_iter 20 ", " -pop_size 4 ",
                     " -o trained.xml", " -progress progress.jsonl"):
            self.assertIn(part, script)
        self.assertNotIn(self._tmp.name, script)
        self.assertEqual(logins, len(self.cluster.calls()))
        self.click("#ev-send")
        self.wait(lambda b: b.find_element(By.ID, "view-cluster").is_displayed())
        self.assertEqual("", self.errors())

        def row():
            return self.browser.execute_script(
                "const r = document.querySelector('#cj-table tbody tr[data-job=\"train-1\"]');"
                "return r ? [...r.cells].map(c => c.textContent) : null")
        self.wait(lambda b: row() is not None)
        self.assertEqual(["train-1", "Train a force field on the data of a molprop file",
                          "Waiting"], row()[:3])

        def asked(browser):
            """Ask until the cluster is asked: not within half a minute of the test before"""
            if row()[2].startswith("Finished"):
                return True
            button = browser.find_element(By.ID, "cj-ask")
            if button.is_enabled():
                button.click()
            return False
        self.wait(asked, 90)
        # How far it was when the cluster was asked
        self.assertEqual("generation 2 of 3 · χ² 46.5", self.text("#cj-table .jobprogress"))
        self.assertEqual(logins + 3, len(self.cluster.calls()))
        self.shot("34-cluster-training")

        self.click('#cj-table button[data-act="open"]')
        self.wait(lambda b: b.find_element(By.ID, "tr-result").is_displayed())
        self.assertTrue(self.browser.find_element(By.ID, "view-molprop").is_displayed())
        self.assertEqual("", self.errors())
        rows = self.browser.execute_script(
            "return [...document.querySelectorAll('#tr-params tbody tr')]"
            ".map(r => [...r.cells].map(c => c.textContent))")
        self.assertEqual([["sigma", "ow", "0.3"]], rows)
        self.assertTrue(self.browser.find_element(By.ID, "tr-run").is_displayed())
        self.wait(lambda b: "generation 2 of 3" in b.find_element(By.ID, "tr-status").text)
        self.assertIn("HYBRID", self.text("#tr-status"))
        self.assertIn("χ² 46.5", self.text("#tr-status"))
        self.assertFalse(self.browser.find_element(By.ID, "tr-stop").is_displayed())
        self.assertGreaterEqual(len(self.browser.find_elements(
            By.CSS_SELECTOR, "#trplot svg path, #trplot svg polyline")), 1)
        self.assertIn("job train-1 on the cluster, the trained force field", self.text("#ev-source"))
        # Named after the molprop file it was trained on
        saved = self.saved_file("#tr-save", "booze-mono-trained.xml", "<alexandria_chemistry")
        self.assertIn("alexandria_chemistry", saved)
        self.shot("35-cluster-training-results")
        self.assertEqual(logins + 3, len(self.cluster.calls()))

        # The output files of the training came back and can be saved, also
        # the log that train_ff writes without being asked
        self.click('#nav button[data-view="cluster"]')
        self.click('#cj-table button[data-act="files"]')
        self.wait(lambda b: b.find_elements(By.CSS_SELECTOR, '#cj-table button[data-save="train_ff.log"]'))
        listed = self.text("#cj-table")
        for name in ("trained.xml", "train_ff.json", "sensitivity.json", "slurm.out"):
            self.assertIn(name, listed)
        self.assertNotIn("selection.dat", listed)
        log = self.saved_file('#cj-table button[data-save="train_ff.log"]', "train_ff.log", "The log")
        self.assertIn("train_ff", log)
        self.assertEqual(logins + 3, len(self.cluster.calls()))

        # Take the job and the cluster away again
        self.click('#nav button[data-view="cluster"]')
        self.click('#cj-table button[data-act="forget"]')
        self.click('#cj-table button[data-act="forget"]')
        self.wait(lambda b: b.find_element(By.ID, "cj-empty").is_displayed())
        self.click('#nav button[data-view="settings"]')
        self.click("#cl-forget")
        self.wait(lambda b: "No cluster yet" in b.find_element(By.ID, "cl-chips").get_attribute("textContent"))


if __name__ == "__main__":
    unittest.main()
