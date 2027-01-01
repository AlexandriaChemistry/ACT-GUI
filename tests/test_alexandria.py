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
@brief Tests of the web interface with the real alexandria program.

They run when the environment variable ACT_ALEXANDRIA points to the program,
and are skipped otherwise.
"""
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from act_gui import library
from act_gui.app import TOKEN_HEADER, create_app
from act_gui.settings import Settings, find_default_forcefield

## The program, if it is given
ALEXANDRIA = os.environ.get("ACT_ALEXANDRIA", "")
## The directory src/act/testdata of the source of ACT, if it is given
TESTDATA = os.environ.get("ACT_TESTDATA", "")


def real_forcefield():
    """!
    @brief The default force field for the tests with the real program.
    @return The one the interface uses, see find_default_forcefield, or
    else the same force field in the test data of ACT, None if neither is
    there.
    """
    found = find_default_forcefield(library.default_dirs())
    if found is None and TESTDATA:
        candidate = Path(TESTDATA) / "forcefields" / "ACS-pg1.xml"
        found = candidate if candidate.is_file() else None
    return found


def require_forcefield():
    """!
    @brief The default force field for the tests with the real program.
    @return The file.
    @throws unittest.SkipTest if there is none.
    """
    found = real_forcefield()
    if found is None:
        raise unittest.SkipTest("No default force field: install the force fields of ACT, "
                                "or set ACT_GUI_FORCEFIELD or ACT_TESTDATA")
    return found


@unittest.skipUnless(ALEXANDRIA, "ACT_ALEXANDRIA is not set")
class RealProgramTest(unittest.TestCase):
    """!
    @brief Calculations from a request to their results.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Make an application that runs the real program.
        """
        import act  # pylint: disable=import-outside-toplevel
        forcefield = require_forcefield()
        cls._executable = act.config.executable
        act.config.executable = ALEXANDRIA
        cls._tmp = tempfile.TemporaryDirectory()
        cls.settings = Settings(data_dir=Path(cls._tmp.name), token="t",
                                default_forcefield=forcefield)
        cls.app = create_app(cls.settings)
        cls.client = TestClient(cls.app)
        cls.headers = {TOKEN_HEADER: "t"}

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Stop the jobs and restore the settings.
        """
        import act  # pylint: disable=import-outside-toplevel
        cls.app.state.jobs.shutdown()
        act.config.executable = cls._executable
        cls._tmp.cleanup()

    def run_task(self, body, seconds=120):
        """!
        @brief Start a job and wait for it.
        @param body    The request.
        @param seconds The longest time to wait.
        @return The job when it is done.
        """
        answer = self.client.post("/api/jobs", headers=self.headers, json=body)
        self.assertEqual(200, answer.status_code, answer.text)
        job_id = answer.json()["id"]
        end = time.time() + seconds
        while time.time() < end:
            job = self.client.get("/api/jobs/" + job_id, headers=self.headers).json()
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(0.05)
        self.fail("The job did not finish")
        return None

    def test_tasks_have_the_options_of_the_program(self):
        """!
        @brief The forms are built from what the program says about itself.
        """
        tasks = self.client.get("/api/tasks", headers=self.headers).json()["tasks"]
        # An older program does not have the option for the entropy of the
        # other conformations, or the one for the search of the lowest
        # minimum among conformations: the page then does not offer it
        newer = ("sconf", "nconf")
        for task in tasks:
            for option in task["options"]:
                if option["name"] in newer and "type" not in option:
                    continue
                self.assertIn("type", option, "%s %s" % (task["name"], option["name"]))
                self.assertTrue(option["description"])

    def test_minimize_from_smiles_with_the_default_force_field(self):
        """!
        @brief Acetone from SMILES: charges, structures and the file.
        """
        job = self.run_task({"task": "minimize", "molecule": {"smiles": "CC(=O)C"}})
        self.assertEqual("finished", job["status"], job["error"])
        result = job["result"]
        self.assertTrue(result["converged"])
        self.assertEqual("C3H6O", result["molecule"]["formula"])
        # The default force field is polarizable: atoms and shells
        self.assertEqual(20, len(result["molecule"]["particles"]))
        self.assertEqual(20, len(result["coordinates"]["after"]))
        pdb = self.client.get("/api/jobs/%s/files/c" % job["id"], headers=self.headers)
        self.assertEqual(200, pdb.status_code)
        self.assertIn("ATOM", pdb.text)

    def test_minimize_with_constraints(self):
        """!
        @brief Constrained bonds have the reference lengths of the force
        field after the minimization, also when the angles are constrained,
        through the distances between their outer atoms. Without constraints
        the lengths are different, as are the angles with bonds only.
        """
        def lengths(constrain):
            options = {} if constrain is None else {"constrain": constrain}
            job = self.run_task({"task": "minimize", "molecule": {"smiles": "CC(=O)C"},
                                 "options": options})
            self.assertEqual("finished", job["status"], job["error"])
            result = job["result"]
            self.assertTrue(result["converged"])
            x = result["coordinates"]["after"]
            bonds = [b["atoms"] for b in result["molecule"]["bonds"]]
            # The outer atoms of the angles: the other atoms of two bonds
            # that share one atom
            outer = []
            for k, first in enumerate(bonds):
                for second in bonds[k + 1:]:
                    if len(set(first) & set(second)) == 1:
                        outer.append(sorted(set(first) ^ set(second)))
            # Acetone has nine bonds and fifteen angles
            self.assertEqual((9, 15), (len(bonds), len(outer)))
            return ([math.dist(x[i], x[j]) for i, j in bonds],
                    [math.dist(x[i], x[j]) for i, j in outer])

        def difference(first, second):
            return max(abs(a - b) for a, b in zip(first, second))

        free, bonds, angles = lengths(None), lengths("bonds"), lengths("angles")
        # The six bonds of carbon and hydrogen have the same reference length
        hydrogen = sorted(bonds[0])[:6]
        self.assertLess(hydrogen[-1] - hydrogen[0], 1e-5)
        self.assertLess(difference(bonds[0], angles[0]), 1e-5)
        self.assertGreater(difference(free[0], bonds[0]), 1e-3)
        self.assertGreater(difference(bonds[1], angles[1]), 1e-3)

    def test_charges(self):
        """!
        @brief The particles with their charges and positions.
        """
        job = self.run_task({"task": "charges", "molecule": {"smiles": "O"}})
        self.assertEqual("finished", job["status"], job["error"])
        compound = job["result"]["molecules"][0]
        self.assertEqual("H2O", compound["molecule"]["formula"])
        self.assertEqual(len(compound["molecule"]["particles"]),
                         len(compound["coordinates"]["positions"]))

    def test_normal_modes(self):
        """!
        @brief Frequencies, displacements and the spectrum file.
        """
        job = self.run_task({"task": "nma", "molecule": {"smiles": "O"}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual(3, len(job["result"]["modes"]))
        spectrum = self.client.get("/api/jobs/%s/files/ir" % job["id"], headers=self.headers)
        self.assertEqual(200, spectrum.status_code)

    def test_entropy_of_the_conformations(self):
        """!
        @brief The normal mode analysis counts the rotatable bonds and adds
        the gas constant for each to the standard entropy, unless it is
        asked not to.
        """
        import act  # pylint: disable=import-outside-toplevel
        if not act.program_info().find_command("nma").has_option("sconf"):
            self.skipTest("This alexandria program does not count rotatable bonds")
        gas_constant = 8.314462618
        entropy = {}
        # 1-Butanol has two rotatable bonds, acetone none
        for smiles, bonds in (("CCCCO", 2), ("CC(=O)C", 0)):
            for added in (True, False):
                job = self.run_task({"task": "nma", "molecule": {"smiles": smiles},
                                     "options": {} if added else {"sconf": False}})
                self.assertEqual("finished", job["status"], job["error"])
                thermo = job["result"]["Thermochemistry"]["Alexandria"]
                self.assertEqual(bonds, thermo["Rotatable bonds"], smiles)
                found = thermo["T=298.15"]["Standard entropy"]
                self.assertAlmostEqual(bonds * gas_constant if added else 0,
                                       found["Conformation"]["value"], places=3)
                self.assertEqual("J/mol K", found["Conformation"]["unit"])
                entropy[smiles, added] = found["Total"]["value"]
        self.assertAlmostEqual(2 * gas_constant, entropy["CCCCO", True] - entropy["CCCCO", False],
                               places=3)
        self.assertAlmostEqual(entropy["CC(=O)C", True], entropy["CC(=O)C", False], places=6)

    def test_lowest_minimum_among_conformations(self):
        """!
        @brief The minimization and the normal mode analysis look for the
        lowest minimum among conformations when asked to, and tell what
        they found.
        """
        import act  # pylint: disable=import-outside-toplevel
        if not act.program_info().find_command("minimize").has_option("nconf"):
            self.skipTest("This alexandria program does not search conformations")

        def check(search, molecule, natoms):
            """What the search tells, whatever it found"""
            self.assertEqual(search["lower"], search["Energy gain"]["value"] > 0)
            self.assertAlmostEqual(search["Energy first minimum"]["value"]
                                   - search["Energy lowest minimum"]["value"],
                                   search["Energy gain"]["value"], places=3)
            self.assertEqual("kJ/mol", search["Energy gain"]["unit"])
            particles = molecule["particles"]
            for hydrogens in ("", "without hydrogens "):
                for which in ("first", "lowest"):
                    contact = search["Shortest contact %s%s minimum" % (hydrogens, which)]
                    self.assertEqual("nm", contact["distance"]["unit"])
                    if natoms < 5:
                        continue
                    # Two atoms that are not bonded are further apart than a bond
                    self.assertGreater(contact["distance"]["value"], 0.12)
                    self.assertLess(contact["distance"]["value"], 1.0)
                    first, second = contact["particles"]
                    self.assertNotEqual(first, second)
                    for k in (first, second):
                        self.assertEqual("Atom", particles[k]["particletype"])
                        if hydrogens:
                            self.assertNotEqual("H", particles[k]["element"])

        # 1-Butanol has three bonds to turn, with the hydroxyl group
        energy = {}
        for task in ("minimize", "nma"):
            for number in (None, 0, -1, 12):
                job = self.run_task({"task": task, "molecule": {"smiles": "CCCCO"},
                                     "options": {} if number is None else {"nconf": number}})
                self.assertEqual("finished", job["status"], job["error"])
                result = job["result"]
                if number in (None, 0):
                    self.assertNotIn("conformations", result)
                    if task == "minimize":
                        energy[number] = result["Energies after"]["EPOT"]["value"]
                    continue
                search = result["conformations"]
                self.assertEqual(3, search["bonds"])
                self.assertEqual(0, search["nitrogens"])
                self.assertEqual(45 if number == -1 else 12, search["number"])
                self.assertGreaterEqual(search["minimized"], search["number"])
                self.assertGreaterEqual(search["starts"], 1)
                check(search, result["molecule"], 15)
                if task == "minimize":
                    self.assertAlmostEqual(search["Energy lowest minimum"]["value"],
                                           result["Energies after"]["EPOT"]["value"], places=2)
                    # Never above the minimum without a search
                    self.assertLessEqual(result["Energies after"]["EPOT"]["value"],
                                         energy[None] + 0.01)
                else:
                    self.assertEqual(39, len(result["modes"]))
        self.assertAlmostEqual(energy[None], energy[0], places=3)
        # Water has nothing to turn
        job = self.run_task({"task": "minimize", "molecule": {"smiles": "O"},
                             "options": {"nconf": -1}})
        self.assertEqual("finished", job["status"], job["error"])
        search = job["result"]["conformations"]
        self.assertEqual([0, 0, 0, 0], [search[key] for key in ("bonds", "nitrogens", "number",
                                                                "minimized")])
        self.assertFalse(search["lower"])
        check(search, job["result"]["molecule"], 3)

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_lower_minimum_of_a_structure(self):
        """!
        @brief A structure of 1-butanol of which the minimum is not the
        lowest one: the search finds a lower minimum, and the results are
        those of that minimum.
        """
        import act  # pylint: disable=import-outside-toplevel
        if not act.program_info().find_command("minimize").has_option("nconf"):
            self.skipTest("This alexandria program does not search conformations")

        def send(name, kind, content):
            """Upload a file"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=content, headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        data = Path(TESTDATA)
        body = {"molecule": {"file": send("1-butanol.pdb", "molecule",
                                          (data / "molecules" / "1-butanol.pdb").read_bytes())},
                "forcefield": {"file": send("ACS-pg1.xml", "forcefield",
                                            (data / "forcefields" / "ACS-pg1.xml").read_bytes())}}
        first = self.run_task({"task": "minimize", **body})
        self.assertEqual("finished", first["status"], first["error"])
        lowest = self.run_task({"task": "minimize", "options": {"nconf": -1}, **body})
        self.assertEqual("finished", lowest["status"], lowest["error"])
        search = lowest["result"]["conformations"]
        self.assertTrue(search["lower"])
        # The tests of alexandria have 3.595 kJ/mol for this structure and force field
        self.assertAlmostEqual(3.595, search["Energy gain"]["value"], delta=0.05)
        before = first["result"]["Energies after"]["EPOT"]["value"]
        after = lowest["result"]["Energies after"]["EPOT"]["value"]
        self.assertAlmostEqual(search["Energy first minimum"]["value"], before, delta=0.01)
        self.assertAlmostEqual(search["Energy lowest minimum"]["value"], after, delta=0.01)
        self.assertAlmostEqual(search["Energy gain"]["value"], before - after, delta=0.02)
        # The structure is that of the lowest minimum: further from the one that was given
        self.assertGreater(lowest["result"]["rmsd"]["value"], first["result"]["rmsd"]["value"])
        # The normal mode analysis is that of the same minimum
        modes = self.run_task({"task": "nma", "options": {"nconf": -1}, **body})
        self.assertEqual("finished", modes["status"], modes["error"])
        self.assertAlmostEqual(search["Energy gain"]["value"],
                               modes["result"]["conformations"]["Energy gain"]["value"],
                               delta=0.05)
        self.assertEqual(39, len(modes["result"]["modes"]))

    def test_simulation_with_progress(self):
        """!
        @brief A short simulation reports its progress and gives a trajectory.
        """
        job = self.run_task({"task": "simulate", "molecule": {"smiles": "CC(=O)C"},
                             "options": {"nsteps": 200, "nstener": 20, "nstxout": 50,
                                         "temp": 300, "seed": 7, "minimize": True}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual(list(range(0, 200, 20)), [p["step"] for p in job["progress"]])
        trajectory = self.client.get("/api/jobs/%s/files/o" % job["id"], headers=self.headers)
        self.assertEqual(200, trajectory.status_code)
        self.assertEqual(4, trajectory.text.count("ENDMDL"))
        # Each structure has all particles, the shells as well, in the order
        # of the molecule: the viewer of the page relies on that
        loaded = self.run_task({"task": "charges", "molecule": {"smiles": "CC(=O)C"}})
        particles = loaded["result"]["molecules"][0]["molecule"]["particles"]
        self.assertGreater(len(particles), 10)
        first = trajectory.text.split("ENDMDL")[0]
        atoms = [line for line in first.splitlines() if line.startswith(("ATOM", "HETATM"))]
        self.assertEqual(len(particles), len(atoms))
        for particle, line in zip(particles, atoms):
            self.assertTrue(line[12:16].strip().startswith(particle["name"][:4]),
                            (particle["name"], line))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_simulation_with_beads(self):
        """!
        @brief A simulation at constant temperature gives averages, the
        binding energy of a dimer with the distribution of the distance,
        and the thermochemistry of a compound.
        """
        import act  # pylint: disable=import-outside-toplevel
        if not act.program_info().find_command("simulate").has_option("thermo"):
            self.skipTest("This alexandria program has no simulations with beads")
        dimer = (Path(TESTDATA) / "molecules" / "water_dimer.pdb").read_bytes()
        upload = self.client.post("/api/uploads", headers=self.headers, content=dimer,
                                  params={"kind": "molecule", "name": "water_dimer.pdb"})
        self.assertEqual(200, upload.status_code, upload.text)
        job = self.run_task({"task": "simulate", "molecule": {"file": upload.json()["id"]},
                             "options": {"nsteps": 400, "nstener": 40, "nstxout": 100, "temp": 100,
                                         "deltat": 0.00025, "seed": 7, "minimize": True,
                                         "nbeads": 4, "rwall": 0.6, "monomers": True}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual(list(range(0, 400, 40)), [p["step"] for p in job["progress"]])
        self.assertEqual(4, job["progress"][0]["beads"])
        self.assertIn("distance", job["progress"][0])
        sim = job["result"]["Simulation with beads"]
        self.assertEqual(4, sim["all compounds"]["Beads"])
        for name in ("all compounds", "compound 1", "compound 2"):
            self.assertIn("Average", sim[name]["Total energy"])
            self.assertIn("Standard error", sim[name]["Total energy"])
        self.assertIn("Distance", sim["all compounds"])
        self.assertLess(sim["Binding"]["Energy"], 0)
        self.assertIn("Enthalpy", sim["Binding"])
        histogram = self.client.get("/api/jobs/%s/files/hist" % job["id"], headers=self.headers)
        self.assertEqual(200, histogram.status_code)
        self.assertIn("Potential of mean force", histogram.text)
        trajectory = self.client.get("/api/jobs/%s/files/o" % job["id"], headers=self.headers)
        self.assertEqual(4, trajectory.text.count("ENDMDL"))

        # One compound: the thermochemistry, with a line of progress for
        # each simulation of the entropy
        job = self.run_task({"task": "simulate", "molecule": {"smiles": "O"},
                             "options": {"nsteps": 2000, "nstener": 200, "nstxout": 500, "temp": 300,
                                         "deltat": 0.00025, "seed": 7, "nbeads": 8, "thermo": True,
                                         "nquad": 2}})
        self.assertEqual("finished", job["status"], job["error"])
        thermo = job["result"]["Simulation with beads"]["Thermochemistry"]
        self.assertEqual(8, thermo["Beads"])
        self.assertEqual(2, thermo["Symmetry number"])
        # A newer alexandria looks for the lowest minimum among conformations
        # first, unless it is told not to: water has none, and no lower minimum
        if act.program_info().find_command("simulate").has_option("nconf"):
            for number in (0, -1):
                other = self.run_task({"task": "simulate", "molecule": {"smiles": "O"},
                                       "options": {"nsteps": 400, "nstener": 200, "nstxout": 400,
                                                   "temp": 300, "deltat": 0.00025, "seed": 7,
                                                   "nbeads": 1, "thermo": True, "nquad": 0,
                                                   "nconf": number}})
                self.assertEqual("finished", other["status"], other["error"])
                found = other["result"]["Simulation with beads"]["Thermochemistry"]
                self.assertEqual(0, found["Lower minima"])
                self.assertIs(True, found["Lowest minimum"])
                self.assertNotIn("First minimum energy", found)
        # A newer alexandria counts the rotatable bonds: water has none
        if "Rotatable bonds" in thermo:
            self.assertEqual(0, thermo["Rotatable bonds"])
            self.assertEqual(0, thermo["Conformational entropy"]["value"])
            self.assertNotIn("Harmonic", thermo["Conformational entropy"])
        for name in ("Internal energy", "Enthalpy", "Heat capacity cV", "Heat capacity cP",
                     "Standard entropy", "Gibbs energy"):
            self.assertIn("Harmonic", thermo[name])
            self.assertIn("Average", thermo[name])
            self.assertIn("Unit", thermo[name])
        # A newer alexandria gives the zero point energy of the simulation
        # with beads and the enthalpy of formation, an older one neither
        if "Enthalpy of formation" in thermo:
            self.assertIn("Average", thermo["Zero point energy"])
            for name in ("Zero point energy", "Enthalpy of formation"):
                self.assertIn("Harmonic", thermo[name])
                self.assertIn("Standard error", thermo[name])
                self.assertEqual("kJ/mol", thermo[name]["Unit"])
            # Both differ from the harmonic ones as much as the internal energy
            extra = thermo["Internal energy"]["Average"] - thermo["Internal energy"]["Harmonic"]
            for name in ("Zero point energy", "Enthalpy of formation"):
                self.assertAlmostEqual(thermo[name]["Harmonic"] + extra, thermo[name]["Average"], places=3)
        else:
            self.assertNotIn("Average", thermo["Zero point energy"])
        self.assertIn("Bead correction", thermo)
        self.assertIn("Quantum effects", thermo["Free energy"])
        entropy = [p["entropy"] for p in job["progress"] if "entropy" in p]
        self.assertEqual([{"done": n, "total": 4} for n in range(1, 5)], entropy)
        self.assertEqual(10, len([p for p in job["progress"] if "step" in p]))
        # There is no distribution of a distance for one compound
        histogram = self.client.get("/api/jobs/%s/files/hist" % job["id"], headers=self.headers)
        self.assertEqual(404, histogram.status_code)

    def test_charge_distributions(self):
        """!
        @brief The kind of distribution and the widths of the particle types
        of a force field, with how far its shells can go, and not the rest
        of its description.
        """
        job = self.run_task({"task": "ff_charges", "forcefield": {"default": True}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual({"distribution", "types", "shell_max_distance"}, set(job["result"]))
        self.assertIn(job["result"]["distribution"], ("Gaussian", "Slater", "Point"))
        described = self.run_task({"task": "ff_describe", "forcefield": {"default": True}})
        types = described["result"]["forcefield"]["particletypes"]["types"]
        with_zeta = {t["identifier"]: [p["value"] for p in t["parameters"]
                                       if p["type"] == "zeta"][0]
                     for t in types if any(p["type"] == "zeta" for p in t["parameters"])}
        self.assertGreater(len(with_zeta), 10)
        self.assertEqual(with_zeta, {name: widths["zeta"]
                                     for name, widths in job["result"]["types"].items()
                                     if "zeta" in widths})
        # The force field is needed
        answer = self.client.post("/api/jobs", headers=self.headers,
                                  json={"task": "ff_charges"})
        self.assertEqual(400, answer.status_code)

    def test_wrong_smiles_fails_with_a_message(self):
        """!
        @brief The message of the program reaches the page.
        """
        job = self.run_task({"task": "minimize", "molecule": {"smiles": "C(C"}})
        self.assertEqual("failed", job["status"])
        self.assertIn("SMILES", job["error"])

    def test_wrong_value_fails_with_a_message(self):
        """!
        @brief A value of the wrong type is refused by the Python interface.
        """
        job = self.run_task({"task": "minimize", "molecule": {"smiles": "CCO"},
                             "options": {"minalg": "Fastest"}})
        self.assertEqual("failed", job["status"])
        self.assertIn("minalg", job["error"])

    # --- the force field workspace ---

    def default_types(self, **extra):
        """!
        @brief The atom types that the generator proposes.
        @param extra What to set for each of them, such as shell=True.
        @return The list for a request.
        """
        described = self.client.get("/api/generator", headers=self.headers).json()
        return [dict({"name": t["name"]}, **extra) for t in described["atomtypes"]
                if t["default"]]

    def parameter(self, job, interaction, identifier, name):
        """!
        @brief Look up a parameter in the description of a force field.
        @param job         A job with a description.
        @param interaction The type of the interaction.
        @param identifier  The identifier of the parameter list.
        @param name        The name of the parameter.
        @return The parameter, None if it is not there.
        """
        for inter in job["result"]["forcefield"]["interactions"]:
            if inter["type"] == interaction:
                for entry in inter["parameterlists"]:
                    if entry["identifier"] == identifier:
                        for param in entry["parameters"]:
                            if param["type"] == name:
                                return param
        return None

    def test_generate_force_fields(self):
        """!
        @brief gen_ff makes a valid force field of what the generator
        proposes, of a polarizable model and of one with virtual sites.
        """
        plain = self.run_task({"task": "gen_ff",
                               "generator": {"atomtypes": self.default_types()}})
        self.assertEqual("finished", plain["status"], plain["error"])
        described = plain["result"]["forcefield"]
        self.assertFalse(described["polarizable"])
        self.assertTrue(plain["result"]["validation"]["ok"])
        ntypes = len(described["particletypes"]["types"])
        self.assertGreater(ntypes, 40)
        kinds = {inter["type"]: inter["function"] for inter in described["interactions"]}
        self.assertEqual(("WANG_BUCKINGHAM", "HUA_BONDS"),
                         (kinds["VANDERWAALS"], kinds["BONDS"]))
        written = self.client.get("/api/jobs/%s/files/o" % plain["id"], headers=self.headers)
        self.assertEqual(200, written.status_code)
        self.assertIn("<alexandria", written.text[:300])
        table = self.client.get("/api/jobs/%s/files/f" % plain["id"], headers=self.headers)
        self.assertTrue(table.text.startswith("#atomtype|"))

        polarizable = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": self.default_types(shell=True),
            "vdw": {"potential": "LJ14_7"},
            "charge": {"model": "P+G"},
            "induction": {"potential": "MACDANIEL_SCHMIDT"},
            "vsites": {"files": ["vsite2_halogen_sigma_holes", "vsite3_water_lone_pairs"],
                       "exchange": True}}})
        self.assertEqual("finished", polarizable["status"], polarizable["error"])
        described = polarizable["result"]["forcefield"]
        self.assertTrue(described["polarizable"])
        self.assertTrue(polarizable["result"]["validation"]["ok"])
        # Each atom type has a shell, and the virtual sites have their types
        self.assertGreater(len(described["particletypes"]["types"]), 2 * ntypes)
        kinds = {inter["type"]: inter for inter in described["interactions"]}
        self.assertEqual("LJ14_7", kinds["VANDERWAALS"]["function"])
        self.assertEqual("Volumetric",
                         kinds["VANDERWAALS"]["combination_rules"]["sigma"]["rule"])
        self.assertIn("VSITE2", kinds)
        self.assertIn("INDUCTIONCORRECTION", kinds)
        # The charge of a virtual site can have either sign and starts at zero
        particles = {p["identifier"]: {q["type"]: q for q in p["parameters"]}
                     for p in described["particletypes"]["types"]}
        charge = particles["v2cl1"]["charge"]
        self.assertEqual((-4, 4, 0, "Bounded"), (charge["minimum"], charge["maximum"],
                                                  charge["value"], charge["mutability"]))
        # No virtual site has Van der Waals parameters that are trained
        for name in ("v2cl1", "v2f1", "v3ow"):
            self.assertEqual("Fixed", self.parameter(polarizable, "VANDERWAALS", name,
                                                     "epsilon")["mutability"], name)

        # Van der Waals parameters on some of the virtual sites, one of them
        # the second charge of an atom type, and other bounds of the charge
        some = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": [{"name": "hc"}, {"name": "c3"}, {"name": "f"},
                          {"name": "cl", "vsite": True}, {"name": "br", "vsite": True}],
            "vdw": {"sites": ["v2cl1", "v1cl"]},
            "vsites": {"files": ["vsite2_halogen_sigma_holes"],
                       "charge": {"min": -1.5, "max": 0.5}}}})
        self.assertEqual("finished", some["status"], some["error"])
        self.assertTrue(some["result"]["validation"]["ok"])
        for name, trained in (("v2cl1", "Bounded"), ("v1cl", "Bounded"), ("v2f1", "Fixed"),
                              ("v2br1", "Fixed"), ("cl", "Bounded")):
            self.assertEqual(trained, self.parameter(some, "VANDERWAALS", name,
                                                     "epsilon")["mutability"], name)
        particles = {p["identifier"]: {q["type"]: q for q in p["parameters"]}
                     for p in some["result"]["forcefield"]["particletypes"]["types"]}
        charge = particles["v2f1"]["charge"]
        self.assertEqual((-1.5, 0.5, -0.5), (charge["minimum"], charge["maximum"],
                                             charge["value"]))
        # The second charge of chlorine is a particle, that of bromine is not
        self.assertIn("v1cl", particles)
        self.assertNotIn("chargeVS", particles["cl"])
        self.assertNotIn("v1br", particles)
        self.assertIn("chargeVS", particles["br"])

    def test_describe_edit_and_use_a_force_field(self):
        """!
        @brief A force field is uploaded and described, a parameter is
        changed, and the new force field is used for a molecule.
        """
        data = self.settings.default_forcefield.read_bytes()
        uploaded = self.client.post("/api/uploads", params={"kind": "forcefield",
                                                            "name": "ff.xml"},
                                    content=data, headers=self.headers).json()["id"]
        described = self.run_task({"task": "ff_describe", "forcefield": {"file": uploaded}})
        self.assertEqual("finished", described["status"], described["error"])
        self.assertFalse(described["result"]["changed"])
        self.assertTrue(described["result"]["validation"]["ok"])
        self.assertNotIn("o", described["files"])
        # A parameter that training may change
        target = None
        for inter in described["result"]["forcefield"]["interactions"]:
            for entry in inter["parameterlists"]:
                for param in entry["parameters"]:
                    if (param["mutability"] == "Bounded"
                            and param["maximum"] - param["minimum"] > 1e-3 and target is None):
                        target = (inter["type"], entry["identifier"], param)
        self.assertIsNotNone(target)
        interaction, identifier, before = target
        new = 0.5 * (before["minimum"] + before["maximum"])
        if abs(new - before["value"]) < 1e-6:
            new = 0.75 * before["minimum"] + 0.25 * before["maximum"]
        edited = self.run_task({"task": "ff_edit", "forcefield": {"file": uploaded},
                                "options": {"p": before["type"], "a": identifier, "val": new}})
        self.assertEqual("finished", edited["status"], edited["error"])
        self.assertTrue(edited["result"]["changed"])
        self.assertTrue(edited["result"]["written"])
        after = self.parameter(edited, interaction, identifier, before["type"])
        self.assertAlmostEqual(new, after["value"], places=5)
        self.assertIn("o", edited["files"])
        # The new force field in turn: another change, and a calculation
        fixed = self.run_task({"task": "ff_edit", "forcefield": {"job": edited["id"]},
                               "options": {"p": before["type"], "a": identifier,
                                           "mut": "Fixed"}})
        self.assertEqual("finished", fixed["status"], fixed["error"])
        after = self.parameter(fixed, interaction, identifier, before["type"])
        self.assertEqual("Fixed", after["mutability"])
        self.assertAlmostEqual(new, after["value"], places=5)
        # And back: training may change a fixed parameter again, with the
        # value and the bounds it had
        freed = self.run_task({"task": "ff_edit", "forcefield": {"job": fixed["id"]},
                               "options": {"p": before["type"], "a": identifier,
                                           "mut": "Bounded"}})
        self.assertEqual("finished", freed["status"], freed["error"])
        self.assertTrue(freed["result"]["changed"])
        self.assertIn("o", freed["files"])
        after = self.parameter(freed, interaction, identifier, before["type"])
        self.assertEqual("Bounded", after["mutability"])
        self.assertAlmostEqual(new, after["value"], places=5)
        self.assertAlmostEqual(before["minimum"], after["minimum"], places=5)
        self.assertAlmostEqual(before["maximum"], after["maximum"], places=5)
        job = self.run_task({"task": "minimize", "molecule": {"smiles": "CC(=O)C"},
                             "forcefield": {"job": fixed["id"]}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual("C3H6O", job["result"]["molecule"]["formula"])

    def test_change_that_changes_nothing(self):
        """!
        @brief A change of a type that is not in the force field leaves no
        force field behind, and the result says that nothing changed.
        """
        made = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": [{"name": "hc"}, {"name": "c3"}]}})
        self.assertEqual("finished", made["status"], made["error"])
        same = self.run_task({"task": "ff_edit", "forcefield": {"job": made["id"]},
                              "options": {"p": "chi", "a": "nosuch_z", "val": 5}})
        self.assertEqual("finished", same["status"], same["error"])
        self.assertFalse(same["result"]["changed"])
        self.assertNotIn("o", same["files"])
        answer = self.client.post("/api/jobs", headers=self.headers, json={
            "task": "ff_describe", "forcefield": {"job": same["id"]}})
        self.assertEqual(400, answer.status_code)
        # A real change of the same force field
        real = self.run_task({"task": "ff_edit", "forcefield": {"job": made["id"]},
                              "options": {"p": "chi", "a": ["hc_z", "c3_z"], "val": 6.5}})
        self.assertEqual("finished", real["status"], real["error"])
        self.assertTrue(real["result"]["changed"])
        for identifier in ("hc_z", "c3_z"):
            chi = self.parameter(real, "ELECTRONEGATIVITYEQUALIZATION", identifier, "chi")
            self.assertAlmostEqual(6.5, chi["value"], places=5)

    def kshell(self, job, shell):
        """!
        @brief The force constant of a shell type and what follows from it.
        @param job   A job with a description of a force field.
        @param shell The shell type.
        @return The force constant, None if it is not fixed, and the
        mutabilities of alpha and of the charge of the shell.
        """
        k = self.parameter(job, "POLARIZATION", shell, "kshell")
        alpha = self.parameter(job, "POLARIZATION", shell, "alpha")
        charge = None
        for ptype in job["result"]["forcefield"]["particletypes"]["types"]:
            if ptype["identifier"] == shell:
                charge = [p for p in ptype["parameters"] if p["type"] == "charge"][0]
        fixed = k is not None and k["mutability"] != "Dependent"
        return (k["value"] if fixed else None, alpha["mutability"], charge["mutability"])

    def test_force_constants_of_the_shells(self):
        """!
        @brief A force field made with fixed force constants of the shells,
        which are then released and fixed again at another value.
        """
        made = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": [{"name": "c3", "shell": True}, {"name": "hc"}],
            "shells": {"follows": "charge", "kshell": 300000}}})
        self.assertEqual("finished", made["status"], made["error"])
        self.assertTrue(made["result"]["validation"]["ok"])
        k, alpha, charge = self.kshell(made, "c3_s")
        self.assertAlmostEqual(300000, k, places=3)
        self.assertEqual(("Bounded", "Dependent"), (alpha, charge))
        released = self.run_task({"task": "ff_shells", "forcefield": {"job": made["id"]},
                                  "options": {"fixkshell": "release"}})
        self.assertEqual("finished", released["status"], released["error"])
        self.assertTrue(released["result"]["changed"])
        self.assertEqual((None, "Bounded", "Fixed"), self.kshell(released, "c3_s"))
        fixed = self.run_task({"task": "ff_shells", "forcefield": {"job": released["id"]},
                               "options": {"fixkshell": "alpha", "a": ["c3_s"], "kshell": 500000}})
        self.assertEqual("finished", fixed["status"], fixed["error"])
        k, alpha, charge = self.kshell(fixed, "c3_s")
        self.assertAlmostEqual(500000, k, places=3)
        self.assertEqual(("Dependent", "Fixed"), (alpha, charge))
        # A type that is no shell is refused by edit_ff
        wrong = self.run_task({"task": "ff_shells", "forcefield": {"job": made["id"]},
                               "options": {"fixkshell": "alpha", "a": ["c3"]}})
        self.assertEqual("failed", wrong["status"])

    def test_generate_cross_term_angles(self):
        """!
        @brief A force field with the cross terms of the bonds and the angle
        as the function for angles, if the program has them.
        """
        described = self.client.get("/api/generator", headers=self.headers).json()
        self.assertEqual("HARMONIC_ANGLES", described["angles"][0])
        if "CROSS_BOND_ANGLES" not in described["angles"]:
            self.skipTest("This alexandria has no CROSS_BOND_ANGLES")
        made = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": self.default_types(), "angles": "CROSS_BOND_ANGLES"}})
        self.assertEqual("finished", made["status"], made["error"])
        self.assertTrue(made["result"]["validation"]["ok"])
        kinds = {inter["type"]: inter["function"]
                 for inter in made["result"]["forcefield"]["interactions"]}
        self.assertEqual("CROSS_BOND_ANGLES", kinds["ANGLES"])
        self.assertEqual("LINEAR_ANGLES", kinds["LINEAR_ANGLES"])

    def test_generate_gpu_potentials(self):
        """!
        @brief Force fields with the Van der Waals potentials that the GPU
        can train as well, and with quartic bonds and angles if the program
        has them.
        """
        for vdw in ("BUCKINGHAM", "TANG_TOENNIES", "LJ8_6", "LJ12_6_4"):
            made = self.run_task({"task": "gen_ff", "generator": {
                "atomtypes": self.default_types(), "vdw": {"potential": vdw}}})
            self.assertEqual("finished", made["status"], "%s: %s" % (vdw, made["error"]))
            self.assertTrue(made["result"]["validation"]["ok"], vdw)
            kinds = {inter["type"]: inter for inter in made["result"]["forcefield"]["interactions"]}
            self.assertEqual(vdw, kinds["VANDERWAALS"]["function"])
        described = self.client.get("/api/generator", headers=self.headers).json()
        quartic = {"bonds": "QUARTIC_BONDS", "angles": "QUARTIC_ANGLES"}
        if any(name not in described[kind] for kind, name in quartic.items()):
            self.skipTest("This alexandria has no quartic bonds or angles")
        made = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": self.default_types(), **quartic}})
        self.assertEqual("finished", made["status"], made["error"])
        self.assertTrue(made["result"]["validation"]["ok"])
        kinds = {inter["type"]: inter["function"]
                 for inter in made["result"]["forcefield"]["interactions"]}
        self.assertEqual(("QUARTIC_BONDS", "QUARTIC_ANGLES"), (kinds["BONDS"], kinds["ANGLES"]))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_geometry_from_a_molprop_file(self):
        """!
        @brief A force field gets its bonds from the compounds of a molprop
        file. With a force field that has other atom types than the file no
        compound can be used, which the result and the log tell.
        """
        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        molprop = {"file": send("molprop", "molprop.xml", "molprop")}
        forcefield = {"file": send("forcefields", "ACS-g1.xml", "forcefield")}
        job = self.run_task({"task": "geometry_ff", "forcefield": forcefield,
                             "molprop": molprop, "options": {"bfactor": 0.9}})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual(3, job["result"]["compounds"])
        self.assertGreater(job["result"]["extracted"]["BONDS"], 3)
        length = self.parameter(job, "BONDS", "c3_b~h_b", "bondlength")
        self.assertEqual(24, length["ntrain"])
        self.assertAlmostEqual(0.9 * length["value"], length["minimum"], places=3)
        # Only the compounds that the user chose
        read = self.run_task({"task": "mp_describe", "molprop": molprop})
        self.assertEqual("finished", read["status"], read["error"])
        names = [m["iupac"] or m["name"] for m in read["result"]["molecules"]]
        chosen = self.run_task({"task": "geometry_ff", "forcefield": forcefield, "molprop": dict(
            molprop, described=read["id"], sets={"test": [], "ignore": names[1:]})})
        self.assertEqual("finished", chosen["status"], chosen["error"])
        self.assertEqual(1, chosen["result"]["compounds"])
        self.assertLess(chosen["result"]["extracted"]["BONDS"], job["result"]["extracted"]["BONDS"])
        repaired = self.run_task({"task": "ff_repair", "forcefield": {"job": job["id"]}})
        self.assertEqual("finished", repaired["status"], repaired["error"])
        self.assertIn("validation", repaired["result"])
        # A new force field with the atom types of the generator, which
        # the compounds of this file do not have
        made = self.run_task({"task": "gen_ff", "generator": {
            "atomtypes": self.default_types(), "bonds": "MORSE_BONDS"}})
        self.assertEqual("finished", made["status"], made["error"])
        none = self.run_task({"task": "geometry_ff", "forcefield": {"job": made["id"]},
                              "molprop": molprop})
        self.assertEqual("finished", none["status"], none["error"])
        self.assertEqual(0, none["result"]["compounds"])
        log = self.client.get("/api/jobs/%s/files/g" % none["id"], headers=self.headers)
        self.assertEqual(200, log.status_code)
        self.assertIn("Cannot find atomtype", log.text)

    # --- the molprop workspace ---

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_relaxed_shells_and_the_wall(self):
        """!
        @brief The shells of a molecule are where a single point calculation
        puts them, a little away from their atoms, and not further than the
        largest distance of the force field, its wall.
        """
        def displacements(job):
            """The distance in nm of each shell from its atom, by the name of the shell"""
            compound = job["result"]["molecules"][0]
            particles, x = compound["molecule"]["particles"], compound["coordinates"]["positions"]
            self.assertEqual(len(particles), len(x))
            return [(p["name"], math.dist(x[k], x[p["parents"][0]]))
                    for k, p in enumerate(particles) if p["particletype"] == "Shell"]

        def send(name, kind, content):
            """Upload a file"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=content, headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        data = Path(TESTDATA)
        # Ethanol from a SMILES string: the structure that gentop made of it
        forcefield = {"file": send("ACS-pg1.xml", "forcefield",
                                   (data / "forcefields" / "ACS-pg1.xml").read_bytes())}
        job = self.run_task({"task": "charges", "molecule": {"smiles": "CCO"},
                             "forcefield": forcefield})
        self.assertEqual("finished", job["status"], job["error"])
        self.assertEqual({"present": True, "relaxed": True}, job["result"]["molecules"][0]["shells"])
        moved = displacements(job)
        self.assertEqual(9, len(moved))
        for name, distance in moved:
            self.assertGreater(distance, 5e-4, name)
            self.assertLess(distance, 0.02, name)
        told = self.run_task({"task": "ff_charges", "forcefield": forcefield})
        self.assertEqual(0.02, told["result"]["shell_max_distance"])
        # A sodium ion close to a water moves the shell of the oxygen by a
        # tenth of an Angstrom; a wall at half that distance holds it there
        text = (data / "forcefields" / "PG-pol-ions.xml").read_text(encoding="latin-1")
        start = text.index('<interaction type="POLARIZATION"')
        end = text.index(">", start) + 1
        near = text[:end] + '\n    <option key="shellmaxdistance" value="0.005"/>' + text[end:]
        molprop = send("ion-water.xml", "molprop", (data / "molprop" / "ion-water.xml").read_bytes())
        calculation = {"molprop": molprop, "compound": "water#sodium", "datafile": "0514"}
        found = {}
        for label, content in (("far", text), ("near", near)):
            mine = {"file": send(label + ".xml", "forcefield", content.encode("latin-1"))}
            job = self.run_task({"task": "mp_particles", "forcefield": mine,
                                 "calculation": calculation})
            self.assertEqual("finished", job["status"], (label, job["error"]))
            self.assertTrue(job["result"]["molecules"][0]["shells"]["relaxed"], label)
            found[label] = dict(displacements(job))["Os"]
            wall = self.run_task({"task": "ff_charges", "forcefield": mine})
            self.assertEqual(0.02 if label == "far" else 0.005,
                             wall["result"]["shell_max_distance"])
        self.assertGreater(found["far"], 0.008)
        self.assertLess(found["far"], 0.02)
        self.assertAlmostEqual(0.005, found["near"], delta=2e-4)

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_points_of_single_compounds(self):
        """!
        @brief After a comparison of the potential energy and the
        electrostatic potential of single compounds every point can be
        traced: a potential energy to its calculation with the structure,
        and a point of the electrostatic potential to its compound, of
        which gentop gives the same point with the same two potentials.
        """
        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        molprop = send("molprop", "testAlcohol.xml", "molprop")
        forcefield = {"file": send("forcefields", "ACS-g1.xml", "forcefield")}
        described = self.run_task({"task": "mp_describe", "molprop": {"file": molprop}})
        job = self.run_task({"task": "evaluate", "forcefield": forcefield,
                             "molprop": {"file": molprop, "described": described["id"]},
                             "observables": ["esp", "epot"]})
        self.assertEqual("finished", job["status"], job["error"])

        def get(path, **params):
            answer = self.client.get("/api/jobs/%s/%s" % (job["id"], path), params=params,
                                     headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer
        where = get("potentials").json()
        if not where["sets"]:
            self.skipTest("The program does not tell which compound a point is of")
        self.assertEqual(["Train"], list(where["sets"]))
        train = where["sets"]["Train"]
        names = [c["name"] for c in job["result"]["compounds"]]
        self.assertEqual(4, len(train["name"]))
        self.assertEqual(sorted(names), sorted(train["name"]))
        self.assertEqual([names[index] for index in train["compound"]], train["name"])
        # The compounds follow each other in the series of the file
        series = [[float(word) for word in line.split()] for line in get("files/espcorr").text.split("\n")
                  if line and line[0] not in "@#&"]
        self.assertEqual(0, train["first"][0])
        for k in range(1, 4):
            self.assertEqual(train["first"][k - 1] + train["points"][k - 1], train["first"][k])
        self.assertEqual(len(series), train["first"][3] + train["points"][3])
        # A point of the third compound: gentop finds the same one
        which, place = 2, 100
        reference, compared = series[train["first"][which] + place]
        shown = self.run_task({"task": "mp_esp", "forcefield": forcefield,
                               "potential": {"molprop": molprop, "compound": train["name"][which],
                                             "datafile": train["datafile"][which], "point": place}})
        self.assertEqual("finished", shown["status"], shown["error"])
        self.assertEqual(train["name"][which], shown["result"]["name"])
        found = shown["result"]["calculations"][0]
        self.assertEqual(train["points"][which], found["points"])
        self.assertEqual(train["datafile"][which], found["datafile"])
        marked = found["marked"]
        self.assertEqual(place, marked["index"])
        self.assertNotAlmostEqual(reference, series[train["first"][which] + place + 1][0], places=3)
        self.assertAlmostEqual(reference, marked["qm"], delta=1e-4 * abs(reference) + 1e-4)
        self.assertAlmostEqual(compared, marked["act"], delta=1e-3 * abs(compared) + 1e-3)
        # The point is around the compound, not in it
        distance = min(sum((marked[axis] - atom[axis]) ** 2 for axis in "xyz") ** 0.5
                       for atom in found["atoms"])
        self.assertTrue(1.0 < distance < 5.0, distance)

        # The potential energy, which this file has for one compound
        points = get("points/epotcorr").json()
        self.assertEqual(1, len(points["reference"]))
        energies = [[float(word) for word in line.split()] for line in get("files/epotcorr").text.split("\n")
                    if line and line[0] not in "@#&"]
        self.assertAlmostEqual(energies[0][0], points["reference"][0], delta=1e-4 * abs(energies[0][0]))
        self.assertAlmostEqual(energies[0][1], points["forcefield"][0], delta=1e-4 * abs(energies[0][1]))
        self.assertEqual("1-butanol", names[points["compound"][0]])
        told = get("compounds/%d/calculations/%s" % (points["compound"][0], points["calculation"][0]),
                   molprop=molprop).json()
        self.assertEqual("1-butanol", told["name"])
        self.assertEqual([{"term": "EPOT", "reference": points["reference"][0],
                           "forcefield": points["forcefield"][0],
                           "difference": points["forcefield"][0] - points["reference"][0]}],
                         told["energies"])
        self.assertEqual("", told["structure_error"])
        self.assertEqual(15, len(told["atoms"]))
        self.assertEqual(4, [atom["element"] for atom in told["atoms"]].count("C"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_potential_of_a_compound(self):
        """!
        @brief The electrostatic potential of a compound of a molprop file
        on a surface around it: that of the quantum chemistry and that of a
        force field, with and without shells. A compound without potential
        in the file, and a program without the option, are told.
        """
        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        molprop = send("molprop", "testAlcohol.xml", "molprop")
        body = {"task": "mp_esp", "forcefield": {"file": send("forcefields", "ACS-g1.xml", "forcefield")},
                "potential": {"molprop": molprop, "compound": "ethanol"}}
        answer = self.client.post("/api/jobs", headers=self.headers, json=body)
        if answer.status_code == 409:
            # A program from before gentop -esp
            self.assertIn("-esp", answer.json()["detail"])
            self.skipTest("The program has no gentop -esp")
        for forcefield, particles in (("ACS-g1.xml", 9), ("ACS-pg1.xml", 18)):
            job = self.run_task(dict(body, forcefield={"file": send("forcefields", forcefield,
                                                                    "forcefield")}))
            self.assertEqual("finished", job["status"], (forcefield, job["error"]))
            told = job["result"]
            self.assertEqual("ethanol", told["name"])
            self.assertEqual(1, len(told["calculations"]), forcefield)
            found = told["calculations"][0]
            self.assertEqual(("B3LYP", "aug-cc-pVTZ", "kJ/mol e"),
                             (found["method"], found["basisset"], found["unit"]))
            # The atoms only, not the shells
            self.assertEqual(["C", "H", "H", "H", "C", "H", "H", "O", "H"],
                             [atom["element"] for atom in found["atoms"]], particles)
            self.assertGreater(found["points"], 500)
            self.assertTrue(1.2 < found["level"] < 2.0, found["level"])
            surface = found["surface"]
            corners = len(surface["vertices"]) // 3
            self.assertGreater(corners, 1000)
            self.assertEqual((3 * corners, corners, corners),
                             (len(surface["normals"]), len(surface["qm"]), len(surface["act"])))
            self.assertLess(max(surface["faces"]), corners)
            # The potential of the quantum chemistry is negative at the
            # oxygen and positive at the hydrogen of the hydroxyl group
            oxygen, hydrogen = found["atoms"][7], found["atoms"][8]

            def near(atom, values):
                """The potential at the corner of the surface closest to an atom"""
                best = min(range(corners), key=lambda n: sum(
                    (surface["vertices"][3 * n + m] - atom[axis]) ** 2
                    for m, axis in enumerate("xyz")))
                return values[best]
            self.assertLess(near(oxygen, surface["qm"]), -20, forcefield)
            self.assertGreater(near(hydrogen, surface["qm"]), 20, forcefield)
            # The numbers of the comparison at the points
            self.assertGreater(found["rmsd"], 0)
            self.assertLess(found["rmsd"], 60)
        # A compound that is not in the file
        job = self.run_task(dict(body, potential={"molprop": molprop, "compound": "no-such-thing"}))
        self.assertEqual("failed", job["status"])
        self.assertTrue(job["error"])

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_particles_of_calculations(self):
        """!
        @brief The particles of a polarizable force field for structures of
        a molprop file: an ion with water, with shells and virtual sites,
        and a charged compound with water. Each compound keeps its charge
        and the atoms keep their order.
        """
        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        for molprop, forcefield, compound, datafile, charge, sites in (
                ("ion-water.xml", "PG-pol-ions.xml", "water#sodium", "0719", 1, True),
                ("ion-water.xml", "PG-pol-ions.xml", "water#chloride", None, -1, True),
                ("mpdimer.xml", "ACS-pol.xml", "guanidinium#water", None, 1, False)):
            mine = send("molprop", molprop, "molprop")
            if datafile is None:
                text = (Path(TESTDATA) / "molprop" / molprop).read_text(encoding="latin-1")
                start = text.index('molname="%s"' % compound)
                datafile = text[text.index('datafile="', start) + 10:].split('"')[0]
            job = self.run_task({"task": "mp_particles",
                                 "forcefield": {"file": send("forcefields", forcefield, "forcefield")},
                                 "calculation": {"molprop": mine, "compound": compound,
                                                 "datafile": datafile}})
            self.assertEqual("finished", job["status"], (compound, job["error"]))
            made = job["result"]["molecules"]
            self.assertEqual(1, len(made), compound)
            particles = made[0]["molecule"]["particles"]
            self.assertAlmostEqual(charge, sum(p["charge"] + p.get("charge_vs", 0)
                                               for p in particles), places=3)
            kinds = {p["particletype"] for p in particles}
            self.assertIn("Shell", kinds, compound)
            self.assertEqual(sites, "VSite" in kinds, compound)
            self.assertEqual(len(particles), len(made[0]["coordinates"]["positions"]))
            # The shells are relaxed, and the second charge of an ion is on its atom
            self.assertEqual({"present": True, "relaxed": True}, made[0]["shells"], compound)
            self.assertEqual(molprop == "ion-water.xml",
                             any("charge_vs" in p for p in particles), compound)
            atoms = self.client.get("/api/molprops/%s/structure" % mine, headers=self.headers,
                                    params={"molecule": compound, "calculation": datafile}).json()
            self.assertEqual([a["element"] for a in atoms["atoms"]],
                             [p["element"] for p in particles if p["particletype"] == "Atom"])

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_describe_molprop_files(self):
        """!
        @brief The content of a file with monomers and of one with dimers,
        and the result of the validation.
        """
        expected = {"molprop.xml": (3, 3, 0, "1-butanol", "DeltaHform"),
                    "mpdimer.xml": (3, 0, 3, "1-propanol#ethane", "InteractionEnergy")}
        for name, (total, monomers, dimers, first, observable) in expected.items():
            uploaded = self.client.post(
                "/api/uploads", params={"kind": "molprop", "name": name},
                content=(Path(TESTDATA) / "molprop" / name).read_bytes(), headers=self.headers)
            self.assertEqual(200, uploaded.status_code, uploaded.text)
            job = self.run_task({"task": "mp_describe",
                                 "molprop": {"file": uploaded.json()["id"]}})
            self.assertEqual("finished", job["status"], job["error"])
            summary = job["result"]["summary"]
            self.assertEqual((total, monomers, dimers),
                             (summary["molecules"], summary["monomers"], summary["dimers"]))
            self.assertGreater(summary["properties"][observable], 0)
            molecules = job["result"]["molecules"]
            self.assertEqual(total, len(molecules))
            self.assertEqual(first, molecules[0]["name"])
            self.assertEqual(2 if dimers else 1, len(molecules[0]["fragments"]))
            # The names are those of the file, which train_ff and geometry_ff
            # look compounds up by, not those of the table of compounds of ACT
            self.assertEqual([first] * 2, [molecules[0]["name"], molecules[0]["iupac"]])
            # The monomers of each compound, for choosing compounds by them
            self.assertEqual(first.split("#"), molecules[0]["monomers"])
            validation = job["result"]["validation"]
            self.assertTrue(validation["checked"])
            self.assertTrue(validation["ok"])
            # A selection file of the compounds that have the first monomer
            chosen = self.client.post("/api/selection", headers=self.headers, json={
                "described": job["id"], "monomers": {"names": first.split("#")[:1]}})
            self.assertEqual(200, chosen.status_code, chosen.text)
            self.assertEqual((molecules[0]["iupac"] or first) + "|Train\n", chosen.text)

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_evaluate_a_force_field(self):
        """!
        @brief A force field is compared with the interaction energies of
        dimers, and another with the energies and forces of compounds: the
        statistics, the files with the comparison and a plot of them.
        """
        from act_gui import plots  # pylint: disable=import-outside-toplevel

        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        cases = (("mpdimer.xml", "ACS-pol.xml", ["inter", "elec"], "INTERACTION", 243,
                  ("INTERACTION", "COULOMB")),
                 ("booze-mono.xml", "halgren-PG.xml", ["epot", "force", "mu"],
                  "Potential energy", 16, ("epotcorr", "forcecorr")))
        for molprop, forcefield, observables, statistic, npoint, files in cases:
            mp_id = send("molprop", molprop, "molprop")
            described = self.run_task({"task": "mp_describe", "molprop": {"file": mp_id}})
            self.assertEqual("finished", described["status"], described["error"])
            job = self.run_task({"task": "evaluate",
                                 "forcefield": {"file": send("forcefields", forcefield,
                                                             "forcefield")},
                                 "molprop": {"file": mp_id, "described": described["id"]},
                                 "observables": observables})
            self.assertEqual("finished", job["status"], job["error"])
            result = job["result"]
            # All compounds were used, for training
            self.assertEqual(len(described["result"]["molecules"]), len(result["compounds"]))
            self.assertEqual({"Train"}, {c["dataset"] for c in result["compounds"]})
            self.assertEqual(["Train"], list(result["statistics"]))
            numbers = result["statistics"]["Train"][statistic]
            self.assertEqual(npoint, numbers["N"])
            self.assertGreater(numbers["RMSD"], 0)
            self.assertEqual("kJ/mol", numbers["unit"])
            for option in files:
                self.assertIn(option, job["files"])
                data = self.client.get("/api/jobs/%s/files/%s" % (job["id"], option),
                                       headers=self.headers)
                self.assertEqual(200, data.status_code, option)
                self.assertIn('legend "Train"', data.text)
            # The dipoles are not in this file, so there is nothing to plot for them
            self.assertNotIn("dipolecorr", job["files"])
            # The energies of the first compound: of dimers for each
            # structure, of single compounds there are none
            one = self.client.get("/api/jobs/%s/compounds/0" % job["id"], headers=self.headers)
            self.assertEqual(200, one.status_code, one.text)
            self.assertEqual(result["compounds"][0]["name"], one.json()["name"])
            if statistic == "INTERACTION":
                energies = one.json()["energies"]["INTERACTION"]
                self.assertEqual(result["compounds"][0]["points"], len(energies["reference"]))
                self.assertEqual(len(energies["reference"]), len(energies["forcefield"]))
                self.assertGreater(len(energies["reference"]), 10)
            else:
                self.assertEqual({}, one.json()["energies"])
            if plots.available():
                pdf = self.client.get("/api/jobs/%s/plots/%s" % (job["id"], files[0]),
                                      headers=self.headers)
                self.assertEqual(200, pdf.status_code, pdf.text[:200])
                self.assertTrue(pdf.content.startswith(b"%PDF"))

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_train_a_force_field(self):
        """!
        @brief A force field is trained on the energies of compounds with a
        few Monte Carlo steps: the page can follow it, gets the parameters
        and the comparison of the trained force field, and the force field
        can be compared again as any other.
        """
        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        mp_id = send("molprop", "booze-mono.xml", "molprop")
        described = self.run_task({"task": "mp_describe", "molprop": {"file": mp_id}})
        self.assertEqual("finished", described["status"], described["error"])
        molprop = {"file": mp_id, "described": described["id"]}
        fit = ["De", "b", "c", "bondlength", "angle", "kt"]
        job = self.run_task({"task": "train",
                             "forcefield": {"file": send("forcefields", "halgren-PG.xml",
                                                         "forcefield")},
                             "molprop": molprop, "observables": ["epot"],
                             "training": {"fit": fit, "test": 0.25},
                             "options": {"max_iter": 5, "seed": 1993}})
        self.assertEqual("finished", job["status"], job["error"])
        # How far it was: the start, steps of the chain and the end
        progress = self.client.get("/api/jobs/" + job["id"], headers=self.headers).json()["progress"]
        self.assertGreaterEqual(len(progress), 3)
        self.assertEqual("start", progress[0]["event"])
        self.assertEqual(("MCMC", 5, 1), (progress[0]["optimizer"], progress[0]["niterations"],
                                         progress[0]["population"]))
        self.assertEqual("generation", progress[-1]["event"])
        self.assertLessEqual(progress[-1]["best"]["train"], progress[0]["chi2"]["train"])
        result = job["result"]
        # The parameters that were trained are of the kinds that were asked for
        self.assertGreater(len(result["parameters"]), 0)
        self.assertLessEqual({p["class"] for p in result["parameters"]}, set(fit))
        self.assertTrue(all(isinstance(p["best"], (int, float)) for p in result["parameters"]))
        # Of the two compounds one was kept for testing: there is always
        # one for testing when a part is asked for
        datasets = [c["dataset"] for c in result["compounds"]]
        self.assertEqual(len(described["result"]["molecules"]), len(datasets))
        self.assertEqual(["Test", "Train"], sorted(datasets))
        self.assertEqual({"Train", "Test"}, set(result["statistics"]))
        self.assertGreater(result["statistics"]["Train"]["Potential energy"]["N"], 0)
        self.assertIn("epotcorr", job["files"])
        self.assertIn("o", job["files"])
        trained = self.client.get("/api/jobs/%s/files/o" % job["id"], headers=self.headers)
        self.assertEqual(200, trained.status_code)
        self.assertIn("</alexandria_chemistry>", trained.text)
        # The trained force field in a comparison
        again = self.run_task({"task": "evaluate", "forcefield": {"job": job["id"]},
                               "molprop": molprop, "observables": ["epot"]})
        self.assertEqual("finished", again["status"], again["error"])
        self.assertGreater(again["result"]["statistics"]["Train"]["Potential energy"]["N"], 0)

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_continue_a_training(self):
        """!
        @brief A training with the genetic algorithm ends with a
        population, and the next training starts from its individuals.
        """
        import act  # pylint: disable=import-outside-toplevel
        try:
            act.config.launcher_words(2)
        except act.ActError:
            self.skipTest("No launcher for several processes")

        def send(directory, name, kind):
            """Upload a file of the test data of ACT"""
            answer = self.client.post("/api/uploads", params={"kind": kind, "name": name},
                                      content=(Path(TESTDATA) / directory / name).read_bytes(),
                                      headers=self.headers)
            self.assertEqual(200, answer.status_code, answer.text)
            return answer.json()["id"]
        mp_id = send("molprop", "booze-mono.xml", "molprop")
        described = self.run_task({"task": "mp_describe", "molprop": {"file": mp_id}})
        self.assertEqual("finished", described["status"], described["error"])
        body = {"task": "train", "processes": 2,
                "forcefield": {"file": send("forcefields", "halgren-PG.xml", "forcefield")},
                "molprop": {"file": mp_id, "described": described["id"]},
                "observables": ["epot"], "training": {"fit": ["sigma", "epsilon"]},
                "options": {"optimizer": "HYBRID", "max_generations": 2, "max_iter": 3,
                            "seed": 7}}
        first = self.run_task(body)
        self.assertEqual("finished", first["status"], first["error"])
        self.assertIn("gpout", first["files"])
        told = self.client.get("/api/jobs/%s/population" % first["id"], headers=self.headers)
        self.assertEqual({"individuals": 2}, told.json())
        further = dict(body, forcefield={"job": first["id"]},
                       training={"fit": ["sigma", "epsilon"], "continue": first["id"]},
                       options=dict(body["options"], random_init=False))
        second = self.run_task(further)
        self.assertEqual("finished", second["status"], second["error"])
        log = self.client.get("/api/jobs/%s/files/g" % second["id"], headers=self.headers)
        self.assertIn("Read gene pool with 2 individuals", log.text)
        self.assertGreater(len(second["result"]["parameters"]), 0)
        # An odd number of individuals is refused here, not by an assertion of the program
        odd = self.client.post("/api/jobs", headers=self.headers, json=dict(body, processes=3))
        self.assertEqual(400, odd.status_code)
        self.assertIn("even number", odd.json()["detail"])

    @unittest.skipUnless(os.path.isdir(TESTDATA), "ACT_TESTDATA is not set")
    def test_training_that_runs_out_of_time(self):
        """!
        @brief A training with more iterations than there is time for stops
        in time by itself, with its results, and the next one continues
        from its force field.
        """
        import act  # pylint: disable=import-outside-toplevel
        if not act.program_info().find_command("train_ff").has_option("maxh"):
            self.skipTest("This alexandria has no train_ff -maxh")
        # Calculations of eight seconds at most, of which a training gets half
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Settings(data_dir=Path(tmp), token="t", job_timeout=8.0,
                                      default_forcefield=self.settings.default_forcefield))
            client = TestClient(app)
            try:
                def send(directory, name, kind):
                    """Upload a file of the test data of ACT"""
                    answer = client.post("/api/uploads", params={"kind": kind, "name": name},
                                         content=(Path(TESTDATA) / directory / name).read_bytes(),
                                         headers=self.headers)
                    self.assertEqual(200, answer.status_code, answer.text)
                    return answer.json()["id"]

                def run(body):
                    """Start a job and wait for it"""
                    answer = client.post("/api/jobs", headers=self.headers, json=body)
                    self.assertEqual(200, answer.status_code, answer.text)
                    end = time.time() + 60
                    while time.time() < end:
                        job = client.get("/api/jobs/" + answer.json()["id"],
                                         headers=self.headers).json()
                        if job["status"] in ("finished", "failed", "cancelled"):
                            return job
                        time.sleep(0.05)
                    self.fail("The job did not finish")
                    return None
                mp_id = send("molprop", "booze-mono.xml", "molprop")
                described = run({"task": "mp_describe", "molprop": {"file": mp_id}})
                self.assertEqual("finished", described["status"], described["error"])
                body = {"task": "train",
                        "forcefield": {"file": send("forcefields", "halgren-PG.xml",
                                                    "forcefield")},
                        "molprop": {"file": mp_id, "described": described["id"]},
                        "observables": ["epot"], "training": {"fit": ["sigma", "epsilon"]},
                        "options": {"max_iter": 100000, "seed": 7}}
                first = run(body)
                # Not stopped by the server: it ended by itself, with what it found
                self.assertEqual("finished", first["status"], first["error"])
                self.assertTrue(first["result"]["time_limit"]["reached"])
                self.assertAlmostEqual(4.0 / 3600, first["result"]["time_limit"]["hours"],
                                       places=5)
                self.assertEqual({}, first["result"]["sensitivity"])
                self.assertGreater(len(first["result"]["parameters"]), 0)
                self.assertIn("o", first["files"])
                # The next one goes on from there, and has time for its few iterations
                second = run(dict(body, forcefield={"job": first["id"]},
                                  options={"max_iter": 2, "seed": 7, "random_init": False}))
                self.assertEqual("finished", second["status"], second["error"])
                self.assertFalse(second["result"]["time_limit"]["reached"])
                self.assertIn("mode", second["result"]["sensitivity"])
            finally:
                app.state.jobs.shutdown()


if __name__ == "__main__":
    unittest.main()
