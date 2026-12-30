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
@brief Tests of what is made for, and kept of, the evaluation of a force
field with alexandria train_ff.
"""
import tempfile
import unittest
from pathlib import Path

from act_gui import evaluation

## A molprop file with a dimer of which two calculations have atoms
MOLPROP = """<?xml version="1.0" encoding="ISO-8859-1"?>
<!DOCTYPE molprops.dtd PUBLIC "molprops.dtd" "molprops.dtd">
<molecules>
  <molecule molname="water">
    <experiment datafile="0001"><atom name="O" obtype="ow" coord_unit="Angstrom">
      <x>0</x><y>0</y><z>0</z></atom></experiment>
  </molecule>
  <molecule molname="w2">
    <fragments>
      <fragment identifier="InChI=1S/H2O/h1H2" formula="H2O"> 1 2 3</fragment>
      <fragment identifier="InChI=1S/H2O/h1H2" formula="H2O"> 4 5 6</fragment>
    </fragments>
    <molinfo iupac="water#water" cas="" cid="" inchi=""/>
    <experiment datafile="0007" method="sapt2+">
      <atom name="O" obtype="ow" coord_unit="Angstrom"><x>0.0</x><y>0.0</y><z>0.0</z></atom>
      <atom name="H" obtype="hw" coord_unit="Angstrom"><x>0.96</x><y>0.0</y><z>0.0</z></atom>
      <atom name="H" obtype="hw" coord_unit="Angstrom"><x>-0.24</x><y>0.93</y><z>0.0</z></atom>
      <atom name="O" obtype="ow" coord_unit="nm"><x>0.3</x><y>0.0</y><z>0.0</z></atom>
      <atom name="H" obtype="hw" coord_unit="pm"><x>396</x><y>0</y><z>0</z></atom>
      <atom name="Cl" obtype="cl" coord_unit="Angstrom"><x>3.0</x><y>1.0</y><z>0</z></atom>
    </experiment>
    <experiment datafile="0008"><atom name="O" obtype="ow" coord_unit="Angstrom">
      <x>1</x><y>2</y><z>3</z></atom></experiment>
  </molecule>
</molecules>
"""

## A molprop file with an ion and a water, with the bonds and the charges of the compounds
ION_WATER = """<?xml version="1.0" encoding="ISO-8859-1"?>
<molecules>
  <molecule molname="water#sodium">
    <fragments>
      <fragment identifier="InChI=1S/H2O/h1H2" charge="0" formula="H2O"> 1 2 3</fragment>
      <fragment identifier="InChI=1S/Na/q+1" charge="1" formula="Na"> 4</fragment>
    </fragments>
    <molinfo iupac="water#sodium" cas="" cid="" inchi=""/>
    <bond ai="3" aj="1" bondorder="1"/>
    <bond ai="2" aj="1" bondorder="1"/>
    <experiment datafile="0719">
      <atom name="O" obtype="ow" coord_unit="Angstrom"><x>0.237</x><y>0.010</y><z>-3.084</z></atom>
      <atom name="H" obtype="hw" coord_unit="Angstrom"><x>-0.344</x><y>0.740</y><z>-3.351</z></atom>
      <atom name="H" obtype="hw" coord_unit="Angstrom"><x>-0.304</x><y>-0.767</y><z>-2.870</z></atom>
      <atom name="Na" obtype="Na+" coord_unit="Angstrom"><x>-0.137</x><y>-0.006</y><z>2.418</z></atom>
    </experiment>
  </molecule>
</molecules>
"""

## The result of train_ff for a comparison of dimers and a compound
RESULT = {"molecules": {
    "0": {"name": "w2", "dataset": "Train", "atoms": {"0": {"fx": 1.0}},
          "interaction_energies": {
              "calculation-0007": {"INTERACTION": {"QM": -20, "ACT": -19.5},
                                   "COULOMB": {"QM": -30, "ACT": -28}},
              "calculation-0008": {"INTERACTION": {"QM": -5, "ACT": -6},
                                   "COULOMB": {"QM": 1, "ACT": "x"}}}},
    "1": {"name": "methanol", "dataset": "Test", "interaction_energies": None},
    "2": {"name": "methanol#water", "dataset": "Test",
          "interaction_energies": {"calculation-0100": {"INTERACTION": {"QM": -9, "ACT": -8}}}}}}


## A result of train_ff for single compounds, as a version does that tells
## the calculation of each potential energy and where the points of the
## electrostatic potential of each compound are in the file of -espcorr
SINGLE = {"molecules": {
    "0": {"name": "ethanol", "dataset": "Train", "interaction_energies": None,
          "potential_energies": {
              "calculation-ethanol-1.log": {"EPOT": {"QM": -100, "ACT": -98.5},
                                            "program": "Gaussian", "method": "B3LYP",
                                            "basisset": "aug-cc-pVTZ"},
              "calculation-ethanol-2.log": {"EPOT": {"QM": -90, "ACT": "x"}},
              "calculation-ethanol-3.log": {"EPOT": {"QM": -80, "ACT": -81}}},
          "esp": [{"datafile": "ethanol-1.log", "method": "B3LYP", "basisset": "aug-cc-pVTZ",
                   "qtype": "ACM", "points": 831, "first": 663,
                   "rmsd": {"value": 21.6, "unit": "kJ/mol e"}}]},
    "1": {"name": "water", "dataset": "Test",
          "esp": [{"datafile": "water.log", "qtype": "ACM", "points": 500, "first": 0}]},
    "2": {"name": "methanol", "dataset": "Train",
          "potential_energies": {"calculation-methanol.log": {"EPOT": {"QM": -50, "ACT": -52}}},
          "esp": [{"datafile": "methanol.log", "qtype": "ACM", "points": 663, "first": 0},
                  # Another series of the file, which the page does not show
                  {"datafile": "methanol.log", "qtype": "ESP", "points": 663, "first": 0}]},
    "3": {"name": "argon", "dataset": "Train"},
    # A dimer with both energies for a calculation
    "4": {"name": "water#water", "dataset": "Test",
          "interaction_energies": {"calculation-ww.log": {"INTERACTION": {"QM": -20, "ACT": -19}}},
          "potential_energies": {"calculation-ww.log": {"EPOT": {"QM": -7, "ACT": -9}}}}}}


class EvaluationTest(unittest.TestCase):
    """!
    @brief The options, the selection and the digest of the result.
    """

    def test_options(self):
        """!
        @brief Each property gives its weight and the files with the
        comparison; properties of dimers need no option for their files.
        """
        self.assertEqual({"fc_epot": 1, "epotcorr": True, "fc_polar": 1, "alphacorr": True,
                          "isopol": True, "anisopol": True},
                         evaluation.options(["epot", "polar"]))
        self.assertEqual({"fc_inter": 1, "fc_elec": 1}, evaluation.options(["inter", "elec"]))
        for wrong in ([], None, "epot", ["epot", "epot"], ["fc_epot"], ["-o"], [3],
                      ["epot", "optimize"]):
            with self.assertRaises(evaluation.EvaluationError, msg=wrong):
                evaluation.options(wrong)

    def test_every_observable_is_described(self):
        """!
        @brief The list for the browser has all properties, and the files
        that can be plotted are those of the properties and of the dimers.
        """
        described = evaluation.describe()
        self.assertEqual(list(evaluation.OBSERVABLES), [o["name"] for o in described])
        self.assertTrue(all(o["label"] for o in described))
        self.assertIn("epotcorr", evaluation.PLOTS)
        self.assertIn("INTERACTION", evaluation.PLOTS)
        self.assertEqual(len(evaluation.PLOTS), len(set(evaluation.PLOTS)))
        self.assertTrue(any(o["dimer"] for o in described))
        self.assertFalse(all(o["dimer"] for o in described))

    def test_what_each_observable_is_compared_on(self):
        """!
        @brief Each property names the statistics and the plots of train_ff
        that are about it, such that the page shows only those of the
        properties that were chosen.
        """
        described = {o["name"]: o for o in evaluation.describe()}
        self.assertEqual(["DISPERSION"], described["disp"]["statistics"])
        self.assertEqual(["DISPERSION"], described["disp"]["plots"])
        self.assertEqual(["INTERACTION"], described["inter"]["plots"])
        self.assertEqual(["COULOMB"], described["elec"]["statistics"])
        self.assertEqual(["EXCHDISP"], described["vdw"]["plots"])
        self.assertEqual(["Potential energy"], described["epot"]["statistics"])
        self.assertEqual(["epotcorr"], described["epot"]["plots"])
        self.assertEqual(["Polariz. components", "Isotropic Polariz.", "Anisotropic Polariz."],
                         described["polar"]["statistics"])
        for observable in described.values():
            self.assertTrue(observable["statistics"], observable["name"])
            self.assertTrue(all(plotted in evaluation.PLOTS for plotted in observable["plots"]))
        # Every file that can be plotted belongs to a property
        self.assertEqual(set(evaluation.PLOTS),
                         {p for o in described.values() for p in o["plots"]})

    def test_points_of_an_energy_term(self):
        """!
        @brief The points of a term of the interaction energy, each with
        its compound, calculation and data set, such that a click on a
        point can show the structure.
        """
        points = evaluation.points(RESULT, "INTERACTION")
        self.assertEqual({"term": "INTERACTION", "truncated": False,
                          "reference": [-20, -5, -9], "forcefield": [-19.5, -6, -8],
                          "dataset": ["Train", "Train", "Test"], "compound": [0, 0, 2],
                          "calculation": ["calculation-0007", "calculation-0008",
                                          "calculation-0100"]}, points)
        # What is no number is left out
        self.assertEqual([-30], evaluation.points(RESULT, "COULOMB")["reference"])
        self.assertEqual([], evaluation.points(RESULT, "DISPERSION")["reference"])
        for wrong in ("espcorr", "EPOT", "", None, "INTERACTION.xvg", 3):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.points(RESULT, wrong)

    def test_points_of_the_potential_energy(self):
        """!
        @brief The points of the potential energy of single compounds, each
        with its compound, calculation and data set; none for a result
        that does not tell the calculations.
        """
        points = evaluation.points(SINGLE, "epotcorr")
        self.assertEqual({"term": "epotcorr", "truncated": False,
                          "reference": [-100, -80, -50, -7], "forcefield": [-98.5, -81, -52, -9],
                          "dataset": ["Train", "Train", "Train", "Test"], "compound": [0, 0, 2, 4],
                          "calculation": ["calculation-ethanol-1.log", "calculation-ethanol-3.log",
                                          "calculation-methanol.log", "calculation-ww.log"]},
                         points)
        # The interaction energies stay what they were
        self.assertEqual([-20], evaluation.points(SINGLE, "INTERACTION")["reference"])
        # A result of a program that does not tell them
        self.assertEqual([], evaluation.points(RESULT, "epotcorr")["reference"])
        self.assertEqual([], evaluation.points({}, "epotcorr")["compound"])
        most = evaluation.MAX_PLOT_POINTS
        evaluation.MAX_PLOT_POINTS = 2
        try:
            cut = evaluation.points(SINGLE, "epotcorr")
        finally:
            evaluation.MAX_PLOT_POINTS = most
        self.assertEqual((True, [-100, -80]), (cut["truncated"], cut["reference"]))

    def test_one_calculation_with_its_potential_energy(self):
        """!
        @brief The potential energy of a calculation of a single compound,
        and of a dimer after the terms of its interaction energy.
        """
        told = evaluation.calculation(SINGLE, 0, "calculation-ethanol-1.log")
        self.assertEqual({"name": "ethanol", "dataset": "Train",
                          "calculation": "calculation-ethanol-1.log", "datafile": "ethanol-1.log",
                          "energies": [{"term": "EPOT", "reference": -100, "forcefield": -98.5,
                                        "difference": 1.5}]}, told)
        partial = evaluation.calculation(SINGLE, 0, "calculation-ethanol-2.log")["energies"]
        self.assertEqual([{"term": "EPOT", "reference": -90, "forcefield": None,
                           "difference": None}], partial)
        both = evaluation.calculation(SINGLE, 4, "calculation-ww.log")["energies"]
        self.assertEqual([("INTERACTION", 1), ("EPOT", -2)],
                         [(e["term"], e["difference"]) for e in both])
        for index, key in ((0, "calculation-methanol.log"), (1, "calculation-water.log"),
                           (3, "calculation-argon.log"), (0, "ethanol-1.log")):
            with self.assertRaises(evaluation.EvaluationError, msg=repr((index, key))):
                evaluation.calculation(SINGLE, index, key)

    def test_where_the_points_of_the_potential_are(self):
        """!
        @brief For each data set the calculations with an electrostatic
        potential in the order of their points in the file with the
        comparison, such that the compound of a point can be found.
        """
        told = evaluation.potentials(SINGLE)
        self.assertFalse(told["truncated"])
        self.assertEqual(["Test", "Train"], sorted(told["sets"]))
        # In the order of the points, which is not that of the compounds here
        self.assertEqual({"compound": [2, 0], "name": ["methanol", "ethanol"],
                          "datafile": ["methanol.log", "ethanol-1.log"],
                          "first": [0, 663], "points": [663, 831]}, told["sets"]["Train"])
        self.assertEqual({"compound": [1], "name": ["water"], "datafile": ["water.log"],
                          "first": [0], "points": [500]}, told["sets"]["Test"])
        # A result that does not tell, or not well
        for data in (RESULT, {}, None, "text", {"molecules": {"0": {"name": "x", "dataset": "Train",
                                                                 "esp": "many"}}}):
            self.assertEqual({"sets": {}, "truncated": False}, evaluation.potentials(data))

        def one(**change):
            entry = dict({"datafile": "a.log", "qtype": "ACM", "points": 10, "first": 0}, **change)
            return {"molecules": {"0": {"name": "a", "dataset": "Train", "esp": [entry, 7]}}}
        self.assertEqual([10], evaluation.potentials(one())["sets"]["Train"]["points"])
        for change in ({"points": 0}, {"points": -3}, {"points": 2.5}, {"points": True},
                       {"first": -1}, {"first": "0"}, {"first": None}, {"datafile": 7},
                       {"qtype": "ESP"}):
            self.assertEqual({}, evaluation.potentials(one(**change))["sets"], change)
        # Without the name of the charges they are those of the force field
        entry = {"datafile": "a.log", "points": 10, "first": 0}
        older = {"molecules": {"0": {"name": "a", "dataset": "Train", "esp": [entry]}}}
        self.assertEqual([0], evaluation.potentials(older)["sets"]["Train"]["first"])
        # Points that two compounds claim cannot be told apart: nothing is told
        twice = {"molecules": {
            "0": {"name": "a", "dataset": "Train",
                  "esp": [{"datafile": "a.log", "points": 10, "first": 0}]},
            "1": {"name": "b", "dataset": "Train",
                  "esp": [{"datafile": "b.log", "points": 10, "first": 9}]}}}
        self.assertEqual({}, evaluation.potentials(twice)["sets"])
        twice["molecules"]["1"]["esp"][0]["first"] = 10
        self.assertEqual([0, 10], evaluation.potentials(twice)["sets"]["Train"]["first"])
        most = evaluation.MAX_POTENTIALS
        evaluation.MAX_POTENTIALS = 1
        try:
            cut = evaluation.potentials(twice)
        finally:
            evaluation.MAX_POTENTIALS = most
        self.assertEqual((True, ["a"]), (cut["truncated"], cut["sets"]["Train"]["name"]))

    def test_one_calculation(self):
        """!
        @brief The energies of one calculation of a compound, with the
        difference of the force field and the reference for each term.
        """
        told = evaluation.calculation(RESULT, 0, "calculation-0007")
        self.assertEqual({"name": "w2", "dataset": "Train", "calculation": "calculation-0007",
                          "datafile": "0007",
                          "energies": [{"term": "INTERACTION", "reference": -20, "forcefield": -19.5,
                                        "difference": 0.5},
                                       {"term": "COULOMB", "reference": -30, "forcefield": -28,
                                        "difference": 2}]}, told)
        partial = evaluation.calculation(RESULT, 0, "calculation-0008")["energies"]
        self.assertEqual([{"term": "INTERACTION", "reference": -5, "forcefield": -6,
                           "difference": -1},
                          {"term": "COULOMB", "reference": 1, "forcefield": None,
                           "difference": None}], partial)
        for index, key in ((0, "calculation-9999"), (1, "calculation-0007"), (5, "calculation-0007"),
                           (0, "../x"), (0, 7), ("0", "calculation-0007")):
            with self.assertRaises(evaluation.EvaluationError, msg=repr((index, key))):
                evaluation.calculation(RESULT, index, key)

    def test_structure_of_a_calculation(self):
        """!
        @brief The atoms of a calculation in a molprop file, found by the
        name or IUPAC name of the compound and the data file of the
        calculation, in Angstrom, with the compound of the dimer that each
        atom belongs to.
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mp.xml"
            path.write_text(MOLPROP)
            atoms = evaluation.structure([path], "w2", "0007")
            self.assertEqual(["O", "H", "H", "O", "H", "Cl"], [a["element"] for a in atoms])
            self.assertEqual([0, 0, 0, 1, 1, 1], [a["fragment"] for a in atoms])
            self.assertEqual(["ow", "hw", "hw", "ow", "hw", "cl"], [a["type"] for a in atoms])
            self.assertAlmostEqual(3.0, atoms[3]["x"])
            self.assertAlmostEqual(3.96, atoms[4]["x"])
            self.assertAlmostEqual(0.93, atoms[2]["y"])
            # By the IUPAC name as well
            self.assertEqual(atoms, evaluation.structure([path], "water#water", "0007"))
            self.assertEqual([2.0], [a["y"] for a in evaluation.structure([path], "w2", "0008")])
            for name, datafile in (("w2", "0001"), ("nothing", "0007"), ("water", "0007")):
                with self.assertRaises(evaluation.EvaluationError, msg=(name, datafile)):
                    evaluation.structure([path], name, datafile)
            broken = Path(tmp) / "broken.xml"
            broken.write_text("<molecules><molecule molname=")
            with self.assertRaises(evaluation.EvaluationError):
                evaluation.structure([broken], "w2", "0007")

    def test_structure_file_of_a_calculation(self):
        """!
        @brief A calculation as an SDF file for gentop: its atoms, the bonds
        of the compound and the charge of each of its compounds.
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mp.xml"
            path.write_text(ION_WATER)
            text = evaluation.structure_file([path], "water#sodium", "0719")
            lines = text.splitlines()
            self.assertEqual("water#sodium", lines[0])
            self.assertTrue(lines[3].startswith("  4  2"))
            self.assertEqual(["O", "H", "H", "Na"], [line.split()[3] for line in lines[4:8]])
            self.assertEqual("    2.4180", lines[7][20:30])
            self.assertEqual(["  3  1  1  0", "  2  1  1  0"], lines[8:10])
            self.assertIn("M  CHG  1   4   1", lines)
            for name, datafile in (("water#sodium", "0001"), ("nothing", "0719")):
                with self.assertRaises(evaluation.EvaluationError, msg=(name, datafile)):
                    evaluation.structure_file([path], name, datafile)
            # A bond that an SDF file cannot have
            path.write_text(ION_WATER.replace('bondorder="1"/>\n    <experiment',
                                              'bondorder="1.25"/>\n    <experiment'))
            with self.assertRaises(evaluation.EvaluationError):
                evaluation.structure_file([path], "water#sodium", "0719")
            # Without bonds and compounds: one compound without charge
            path.write_text(MOLPROP)
            lines = evaluation.structure_file([path], "w2", "0007").splitlines()
            self.assertTrue(lines[3].startswith("  6  0"))
            self.assertNotIn("M  CHG", "\n".join(lines))

    def test_selection_of_the_user(self):
        """!
        @brief A selection file of the user goes to train_ff as it is, after
        a check: every line a name and Train, Test or Ignore, and one
        compound of the molprop file for training at least.
        """
        molecules = [{"name": "w2", "iupac": "water#water"}, {"name": "methanol#water", "iupac": ""}]
        text = "water#water|Train\n\nmethanol#water|Test\nethanol|Train\n"
        self.assertEqual("water#water|Train\nmethanol#water|Test\nethanol|Train\n",
                         evaluation.user_selection(molecules, text))
        self.assertEqual("water#water|Train\n",
                         evaluation.user_selection(molecules, "  water#water | Train  \r\n"))
        for wrong, said in (("water#water|train\n", "Line 1"),
                            ("water#water|Train\nmethanol#water\n", "Line 2"),
                            ("water#water|Test\nmethanol#water|Ignore\n", "training"),
                            ("ethanol|Train\n", "training"),
                            ("", "training"), (None, "text"),
                            ("x|Train\n" * 3 + "a" * evaluation.MAX_SELECTION_SIZE, "larger")):
            with self.subTest(said=said):
                with self.assertRaises(evaluation.EvaluationError) as caught:
                    evaluation.user_selection(molecules, wrong)
                self.assertIn(said, str(caught.exception))

    def test_selection(self):
        """!
        @brief All compounds are selected for training, by the name that
        train_ff looks them up with, each once.
        """
        molecules = [{"name": "water dimer", "iupac": "water#water"},
                     {"name": "methanol", "iupac": ""},
                     {"name": "x", "iupac": "water#water"},
                     {"iupac": "1-propanol#ethane"}]
        self.assertEqual("water#water|Train\nmethanol|Train\n1-propanol#ethane|Train\n",
                         evaluation.selection(molecules))

    def test_compounds_chosen_by_hand(self):
        """!
        @brief The user says which compounds are for testing and which are
        not used. Only names of the file are taken, and a compound is
        left to train on.
        """
        molecules = [{"name": "w2", "iupac": "water#water"}, {"name": "methanol"},
                     {"iupac": "ethanol"}, {"name": "propanol"}]
        self.assertEqual("water#water|Train\nmethanol|Test\npropanol|Train\n",
                         evaluation.selection(molecules, sets={"test": ["methanol"],
                                                               "ignore": ["ethanol"]}))
        self.assertEqual("water#water|Train\nmethanol|Train\nethanol|Train\npropanol|Train\n",
                         evaluation.selection(molecules, sets={}))
        self.assertEqual("methanol|Train\n", evaluation.selection(
            molecules, sets={"ignore": ["water#water", "ethanol", "propanol"], "test": []}))
        # A part for testing is drawn from the compounds that are used
        drawn = evaluation.selection(molecules, 0.5, sets={"ignore": ["ethanol", "propanol"]})
        self.assertEqual(["Test", "Train"], sorted(line.split("|")[1]
                                                   for line in drawn.splitlines()))
        self.assertEqual(["water#water", "methanol"],
                         [line.split("|")[0] for line in drawn.splitlines()])
        wrong = [
            {"test": ["acetone"]}, {"ignore": ["w2"]}, {"test": "methanol"},
            {"test": ["methanol"], "ignore": ["methanol"]}, {"test": ["methanol", "methanol"]},
            {"train": ["methanol"]}, {"test": [3]}, ["methanol"], "methanol",
            {"test": ["methanol|Train"]}, {"test": ["methanol\nwater|Test"]},
            # Nothing left to train on
            {"ignore": ["water#water", "methanol", "ethanol", "propanol"]},
            {"test": ["water#water", "methanol", "ethanol", "propanol"]},
            {"test": ["water#water", "methanol"], "ignore": ["ethanol", "propanol"]},
        ]
        for sets in wrong:
            with self.assertRaises(evaluation.EvaluationError, msg=repr(sets)):
                evaluation.selection(molecules, sets=sets)
        # By hand or as a part, not both
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.selection(molecules, 0.25, sets={"test": ["methanol"]})

    def test_monomers(self):
        """!
        @brief The monomers of a complex are the parts of its name, when
        there are as many as the compounds that the complex consists of.
        """
        two = [{"formula": "CH4O", "iupac": ""}, {"formula": "H2O", "iupac": "oxidane"}]
        self.assertEqual(["methanol", "water"], evaluation.monomers(
            {"name": "methanol#water", "iupac": "methanol#water", "fragments": two}))
        # Each monomer once
        self.assertEqual(["water"], evaluation.monomers({"name": "water#water",
                                                         "fragments": two}))
        self.assertEqual(["water"], evaluation.monomers({"name": "water",
                                                         "fragments": two[:1]}))
        self.assertEqual(["a", "b", "c"], evaluation.monomers({"iupac": "a # b#c"}))
        # A name that does not tell: what edit_mp says of the compounds
        self.assertEqual(["CH4O", "oxidane"], evaluation.monomers({"name": "dimer 12",
                                                                   "fragments": two}))
        self.assertEqual(["a#b"], evaluation.monomers({"name": "a#b", "fragments": two[:1]}))
        self.assertEqual(["?", "H2O"], evaluation.monomers(
            {"name": "x", "fragments": [{}, {"formula": "H2O"}]}))
        for wrong in (None, {}, {"name": ""}, {"name": 3}, "water"):
            self.assertEqual([], evaluation.monomers(wrong))
        # The description of a file gets them for the page
        data = {"summary": {"molecules": 1}, "molecules": [{"name": "methanol#water",
                                                            "fragments": two}]}
        described = evaluation.described(data)
        self.assertEqual(["methanol", "water"], described["molecules"][0]["monomers"])
        self.assertEqual({"molecules": 1}, described["summary"])
        self.assertNotIn("monomers", data["molecules"][0])
        self.assertEqual({"x": 1}, evaluation.described({"x": 1}))

    def test_compounds_chosen_by_monomer(self):
        """!
        @brief Choosing a monomer chooses the complexes it is in: with A#B,
        A#C and B#C, choosing A gives A#B and A#C but not B#C.
        """
        molecules = [{"name": "A#B"}, {"name": "A#C"}, {"name": "B#C"}, {"name": "A#A"},
                     {"name": "C"}]
        self.assertEqual(["B#C", "C"], evaluation.without_monomers(molecules, ["A"]))
        self.assertEqual(["A#A"], evaluation.without_monomers(molecules, ["B", "C"]))
        self.assertEqual([], evaluation.without_monomers(molecules, ["A", "C"]))
        self.assertEqual(["A#B", "A#C", "B#C", "A#A", "C"],
                         evaluation.without_monomers(molecules, []))
        # All monomers of a complex have to be chosen
        self.assertEqual(["A#C", "B#C", "C"],
                         evaluation.without_monomers(molecules, ["A", "B"], every=True))
        self.assertEqual(["A#B", "B#C"],
                         evaluation.without_monomers(molecules, ["A", "C"], every=True))
        for wrong in (["D"], "A", [3], None, {"A": True}):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.without_monomers(molecules, wrong)

    def test_selection_file(self):
        """!
        @brief A selection file from the choices of the user: by monomer, by
        hand, and with a part for testing that is drawn at random.
        """
        molecules = [{"name": "A#B"}, {"name": "A#C"}, {"name": "B#C"}, {"name": "A#D"},
                     {"name": "D#D"}]
        self.assertEqual("A#B|Train\nA#C|Train\nA#D|Train\n", evaluation.selection_file(
            molecules, {"monomers": {"names": ["A"]}}))
        self.assertEqual("A#B|Train\nA#C|Test\n", evaluation.selection_file(
            molecules, {"monomers": {"names": ["A"]},
                        "sets": {"test": ["A#C"], "ignore": ["A#D"]}}))
        self.assertEqual("A#D|Train\nD#D|Train\n", evaluation.selection_file(
            molecules, {"monomers": {"names": ["A", "D"], "every": True}}))
        everything = "A#B|Train\nA#C|Train\nB#C|Train\nA#D|Train\nD#D|Train\n"
        self.assertEqual(everything, evaluation.selection_file(molecules, {}))
        # A part for testing: the same seed gives the same compounds
        first = evaluation.selection_file(molecules, {"seed": 7}, 0.4)
        self.assertEqual(first, evaluation.selection_file(molecules, {"seed": 7}, 0.4))
        self.assertEqual(2, first.count("|Test"))
        self.assertEqual(3, first.count("|Train"))
        drawn = {evaluation.selection_file(molecules, {"seed": seed}, 0.4)
                 for seed in range(20)}
        self.assertGreater(len(drawn), 1)
        by_monomer = evaluation.selection_file(molecules, {"monomers": {"names": ["A"]}}, 0.34)
        self.assertEqual(["A#B", "A#C", "A#D"],
                         [line.split("|")[0] for line in by_monomer.splitlines()])
        self.assertEqual(1, by_monomer.count("|Test"))
        wrong = [
            None, [], {"monomers": ["A"]}, {"monomers": {"names": "A"}},
            {"monomers": {"names": ["A"], "every": "yes"}}, {"monomers": {"names": ["E"]}},
            # Nothing is left
            {"monomers": {"names": []}},
            # For testing, but not chosen
            {"monomers": {"names": ["A"]}, "sets": {"test": ["B#C"]}},
            {"monomers": {"names": ["A"]}, "sets": ["A#B"]},
            {"seed": -1}, {"seed": 1.5}, {"seed": True}, {"seed": 2 ** 31},
        ]
        for spec in wrong:
            with self.assertRaises(evaluation.EvaluationError, msg=repr(spec)):
                evaluation.selection_file(molecules, spec)

    def test_read_selection(self):
        """!
        @brief A selection file of the user says what each compound of the
        molprop file is used for, as alexandria reads it.
        """
        molecules = [{"name": "w2", "iupac": "water#water"}, {"name": "methanol#water"},
                     {"iupac": "ethanol"}, {"name": "propanol"}]
        read = evaluation.read_selection(
            molecules, "water#water|Train\nmethanol#water|Test\nethanol|Ignore\n")
        self.assertEqual({"test": ["methanol#water"], "ignore": ["ethanol", "propanol"]},
                         read["sets"])
        self.assertEqual((1, 1, 2), (read["train"], read["test"], read["ignore"]))
        self.assertEqual(([], 0, 0, ""), (read["unknown"], read["unknown_count"],
                                          read["invalid"], read["first_invalid"]))
        # What is read is what a selection for a job is made from
        self.assertEqual("water#water|Train\nmethanol#water|Test\n",
                         evaluation.selection(molecules, sets=read["sets"]))
        # The compounds of a dimer in the other order, spaces, empty lines
        # and line ends of another system; the first line of a compound counts
        read = evaluation.read_selection(
            molecules, "\r\n water#methanol | Test \r\n\r\nwater#methanol|Train\r\n"
            "propanol|Train\r\nwater#water|Train")
        self.assertEqual({"test": ["methanol#water"], "ignore": ["ethanol"]}, read["sets"])
        # What cannot be used is told
        read = evaluation.read_selection(
            molecules, "ethanol|Train\nacetone|Train\nacetone|Test\nbutanol|Test\n"
            "propanol|train\nno bar\na|b|c\n|Train\nw2|Train\n")
        self.assertEqual(["methanol#water", "propanol"], read["sets"]["ignore"])
        self.assertEqual((["acetone", "butanol"], 2), (read["unknown"],
                                                       read["unknown_count"]))
        self.assertEqual((4, "propanol|train"), (read["invalid"], read["first_invalid"]))
        # A compound is found by its name as well as by its IUPAC name
        named = [{"name": "1-butanol", "iupac": "butan-1-ol"}, {"name": "w2",
                                                                "iupac": "water#water"}]
        read = evaluation.read_selection(named, "1-butanol|Test\nw2|Train\n")
        self.assertEqual({"test": ["butan-1-ol"], "ignore": []}, read["sets"])
        self.assertEqual(0, read["unknown_count"])
        many = "".join("x%d|Train\n" % i for i in range(50)) + "ethanol|Test\n"
        read = evaluation.read_selection(molecules, many)
        self.assertEqual((evaluation.MAX_UNKNOWN, 50), (len(read["unknown"]),
                                                        read["unknown_count"]))
        # A file for other compounds, or no selection file at all
        for wrong in ("acetone|Train\n", "", "<molecules>\n</molecules>\n", None, 3,
                      b"ethanol|Train\n", "x" * (evaluation.MAX_SELECTION_SIZE + 1)):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)[:40]):
                evaluation.read_selection(molecules, wrong)
        with self.assertRaises(evaluation.EvaluationError) as caught:
            evaluation.read_selection(molecules, "ethanol,Train\n")
        self.assertIn("ethanol,Train", str(caught.exception))
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.read_selection([], "ethanol|Train\n")

    def test_weights_of_compounds(self):
        """!
        @brief A compound can count more or less than once in chi squared:
        its weight is the third field of its line in a selection file, as
        alexandria reads it. A weight of one is not written, and a compound
        with weight zero, or with a weight that is no number that is zero
        or larger, is not used, which is told.
        """
        molecules = [{"name": "w2", "iupac": "water#water"}, {"name": "methanol#water"},
                     {"iupac": "ethanol"}, {"name": "propanol"}]
        # Written for the compounds that are used
        self.assertEqual("water#water|Train|50\nmethanol#water|Test|0.25\npropanol|Train\n",
                         evaluation.selection(molecules, sets={"test": ["methanol#water"],
                                                               "ignore": ["ethanol"]},
                                              weights={"water#water": 50, "methanol#water": 0.25,
                                                       "ethanol": 3, "propanol": 1.0}))
        self.assertEqual(evaluation.selection(molecules),
                         evaluation.selection(molecules, weights={}))
        self.assertEqual("water#water|Train\nmethanol#water|Train\nethanol|Train|1e-05\n"
                         "propanol|Train|0.1\n",
                         evaluation.selection(molecules, weights={"ethanol": 1e-5,
                                                                  "propanol": 0.1}))
        self.assertEqual("water#water|Train|2.5\n", evaluation.selection_file(
            molecules, {"monomers": {"names": ["water"], "every": True},
                        "weights": {"water#water": 2.5, "ethanol": 4}}))
        # With a part for testing the weights stay with their compounds
        drawn = evaluation.selection(molecules, 0.5, weights={"water#water": 3}).splitlines()
        self.assertEqual(4, len(drawn))
        self.assertIn(drawn[0], ("water#water|Train|3", "water#water|Test|3"))
        self.assertTrue(all(line.count("|") == 1 for line in drawn[1:]))
        for wrong in ({"water#water": 0}, {"water#water": -1}, {"water#water": "2"},
                      {"water#water": True}, {"water#water": None},
                      {"water#water": float("nan")}, {"water#water": float("inf")},
                      {"acetone": 2}, {"w2": 2}, {3: 2}, ["water#water"], "water#water", 2):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.selection(molecules, weights=wrong)

        # Read: the example of the issue, exponents, spaces, a bar at the end
        read = evaluation.read_selection(
            molecules, "water#water|Train|50\nmethanol#water | Test | 2.5e-1 \r\n"
            "ethanol|Train|1.0\npropanol|Train|\n")
        self.assertEqual({"water#water": 50.0, "methanol#water": 0.25}, read["weights"])
        self.assertEqual({"test": ["methanol#water"], "ignore": []}, read["sets"])
        self.assertEqual((3, 1, 0, 0, [], 0, [], 0), tuple(read[key] for key in (
            "train", "test", "ignore", "invalid", "zero", "zero_count", "wrong",
            "wrong_count")))
        # What was read is what is written again
        self.assertEqual("water#water|Train|50\nmethanol#water|Test|0.25\nethanol|Train\n"
                         "propanol|Train\n",
                         evaluation.selection(molecules, sets=read["sets"],
                                              weights=read["weights"]))
        # Without weights there are none
        read = evaluation.read_selection(molecules, "water#water|Train\nethanol|Test\n")
        self.assertEqual(({}, [], 0), (read["weights"], read["zero"], read["zero_count"]))
        # Weight zero: not used, and told; the weight of a compound that is
        # not used anyway does not matter, and the first line counts
        read = evaluation.read_selection(
            molecules, "water#water|Train|0\nwater#methanol|Test|0.0\nethanol|Ignore|7\n"
            "propanol|Train|2\npropanol|Train|9\nacetone|Train|0\n")
        self.assertEqual({"test": [], "ignore": ["water#water", "methanol#water", "ethanol"]},
                         read["sets"])
        self.assertEqual((["water#water", "methanol#water"], 2),
                         (read["zero"], read["zero_count"]))
        self.assertEqual({"propanol": 2.0}, read["weights"])
        self.assertEqual("propanol|Train|2\n", evaluation.selection(
            molecules, sets=read["sets"], weights=read["weights"]))
        # Four fields are no line, as before
        read = evaluation.read_selection(molecules, "water#water|Train|2|3\nethanol|Train\n")
        self.assertEqual((1, "water#water|Train|2|3", {}),
                         (read["invalid"], read["first_invalid"], read["weights"]))
        for weight in ("-1", "-0.5", "many", "2x", "1,5", "nan", "inf", " ", "1 2", "0x10",
                       "1_0", "\u0661"):
            # As alexandria, which warns: the compound is not used
            with self.subTest(weight=weight):
                text = ("water#water|Train\nethanol|Train|%s\nwater#methanol|Test|%s\n"
                        "propanol|Ignore|%s\nacetone|Train|%s\n" % ((weight,) * 4))
                read = evaluation.read_selection(molecules, text)
                self.assertEqual({"test": [], "ignore": ["methanol#water", "ethanol",
                                                         "propanol"]}, read["sets"])
                self.assertEqual((["ethanol", "methanol#water"], 2, [], 0, {}, 0),
                                 tuple(read[key] for key in ("wrong", "wrong_count", "zero",
                                                             "zero_count", "weights",
                                                             "invalid")))
                self.assertEqual((1, 0, 3, ["acetone"]), tuple(read[key] for key in (
                    "train", "test", "ignore", "unknown")))
                # train_ff gets the compounds as not used
                self.assertEqual("water#water|Train\nethanol|Ignore\nwater#methanol|Ignore\n"
                                 "propanol|Ignore\nacetone|Ignore\n",
                                 evaluation.user_selection(molecules, text))
        # Nothing to train on when the weight of the only compound for
        # training cannot be read
        with self.assertRaises(evaluation.EvaluationError) as caught:
            evaluation.user_selection(molecules, "water#water|Train|many\nethanol|Test\n")
        self.assertIn("training", str(caught.exception))
        # Of many only the first are named
        read = evaluation.read_selection(
            [{"name": "m%d" % i} for i in range(31)],
            "".join("m%d|Train|x\n" % i for i in range(30)) + "m30|Train\n")
        self.assertEqual((evaluation.MAX_UNKNOWN, 30, 1),
                         (len(read["wrong"]), read["wrong_count"], read["train"]))

        # A selection file of the user goes to train_ff with its weights
        self.assertEqual("water#water|Train|50\nmethanol#water|Test\nethanol|Train|0\n"
                         "acetone|Train|0.5\n",
                         evaluation.user_selection(
                             molecules, "water#water | Train | 50\nmethanol#water|Test|1.0\n"
                             "ethanol|Train|0\nacetone|Train|5e-1\n"))
        # Nothing to train on when the only compound for training has weight zero
        with self.assertRaises(evaluation.EvaluationError) as caught:
            evaluation.user_selection(molecules, "water#water|Train|0\nethanol|Test\n")
        self.assertIn("training", str(caught.exception))
        with self.assertRaises(evaluation.EvaluationError) as caught:
            evaluation.user_selection(molecules, "water#water|Train|2|3\n")
        self.assertIn("Line 1", str(caught.exception))
        self.assertEqual(("50", "0.25", "1e-05", "3", "0.1"),
                         tuple(evaluation.weight_text(w) for w in (50.0, 0.25, 1e-5, 3, 0.1)))

    def test_digest_tells_the_weights(self):
        """!
        @brief The weight that train_ff used for a compound goes to the
        browser, if the program tells it.
        """
        data = {"molecules": {
            "1": {"name": "water#water", "dataset": "Train", "weight": 50},
            "2": {"name": "methanol#water", "dataset": "Test", "weight": 1},
            "3": {"name": "ethanol", "dataset": "Train"},
            "4": {"name": "propanol", "dataset": "Train", "weight": "many"}}}
        compounds = evaluation.digest(data)["compounds"]
        self.assertEqual([50, 1, None, None], [c.get("weight") for c in compounds])
        self.assertEqual(["water#water", "methanol#water", "ethanol", "propanol"],
                         [c["name"] for c in compounds])

    def test_weights(self):
        """!
        @brief A property can weigh more or less than the others in a
        training; a weight is a number above zero for a property that is
        chosen.
        """
        self.assertEqual({"fc_epot": 2.5, "epotcorr": True, "fc_force": 1, "forcecorr": True},
                         evaluation.options(["epot", "force"], {"epot": 2.5}))
        self.assertEqual({"fc_inter": 0.01, "fc_elec": 3},
                         evaluation.options(["inter", "elec"], {"inter": 0.01, "elec": 3}))
        self.assertEqual({"fc_inter": 1}, evaluation.options(["inter"], {}))
        self.assertEqual({"fc_inter": 1}, evaluation.options(["inter"], None))
        for wrong in ({"epot": 0}, {"epot": -1}, {"epot": "2"}, {"epot": True},
                      {"force": 2}, {"fc_epot": 2}, {"epot": 1e9}, {"epot": float("nan")},
                      [2], "2", {"epot": None}):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.options(["epot"], wrong)

    def test_energies_of_a_compound(self):
        """!
        @brief The energies of one compound, for each term the reference
        values and those of the force field, in the order of the
        calculations. What is no number is left out, and the atoms stay
        on the server.
        """
        result = {"molecules": {
            "0": {"name": "water#water", "dataset": "Train", "atoms": {"0": {"fx": 1.0}},
                  "interaction_energies": {
                      "c1": {"INTERACTION": {"QM": -20, "ACT": -19.5}, "COULOMB": {"QM": -5, "ACT": -6}},
                      "c2": {"INTERACTION": {"QM": -5, "ACT": -6}, "COULOMB": {"QM": 1, "ACT": "x"}},
                      "c3": "nothing", "c4": {"INTERACTION": {"QM": None, "ACT": 2}}}},
            "1": {"name": "methanol", "dataset": "Test", "interaction_energies": None,
                  "Energy terms": {"unit": "kJ/mol"}}}}
        self.assertEqual({"name": "water#water", "dataset": "Train", "truncated": False,
                          "energies": {"INTERACTION": {"reference": [-20, -5],
                                                       "forcefield": [-19.5, -6]},
                                       "COULOMB": {"reference": [-5], "forcefield": [-6]}}},
                         evaluation.compound(result, 0))
        self.assertEqual({"name": "methanol", "dataset": "Test", "truncated": False,
                          "energies": {}}, evaluation.compound(result, 1))
        # The same compounds in the same order as the digest has them
        self.assertEqual([c["name"] for c in evaluation.digest(result)["compounds"]],
                         [evaluation.compound(result, i)["name"] for i in range(2)])
        for wrong in (2, -1, "0", None, 0.0, True):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.compound(result, wrong)
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.compound("text", 0)
        # Of very many points the first ones are sent
        many = {"molecules": [{"name": "w", "interaction_energies": {
            "c%d" % i: {"INTERACTION": {"QM": i, "ACT": i}} for i in range(evaluation.MAX_POINTS + 5)}}]}
        sent = evaluation.compound(many, 0)
        self.assertTrue(sent["truncated"])
        self.assertEqual(evaluation.MAX_POINTS, len(sent["energies"]["INTERACTION"]["reference"]))

    def test_names_that_cannot_be_selected(self):
        """!
        @brief A name cannot add a line or a field to the selection, and a
        file without compounds cannot be evaluated.
        """
        for wrong in ([], None, "water", {"name": "water"},
                      [{"name": "a|Test"}], [{"name": "a\nb|Test"}], [{"name": "a\rb"}],
                      [{"iupac": "a\tb"}], [{"name": ""}], [{"name": "  "}], [{}], ["water"],
                      [{"name": 5}], [{"name": "a" * 301}], [{"name": "ok"}, {"name": "a\x00"}]):
            with self.assertRaises(evaluation.EvaluationError, msg=repr(wrong)):
                evaluation.selection(wrong)

    def test_digest(self):
        """!
        @brief The atoms and the data points stay on the server; the
        statistics, the compounds and a few outliers go to the browser.
        """
        result = {
            "molecules": {
                "0": {"name": "water#water", "dataset": "Train",
                      "atoms": {"0": {"fx": 1.0}},
                      "interaction_energies": {"c1": {"INTERACTION": {"QM": -20, "ACT": -19}},
                                               "c2": {"INTERACTION": {"QM": -5, "ACT": -6}}}},
                "1": {"name": "methanol", "dataset": "Test", "atoms": {},
                      "interaction_energies": None, "Energy terms": {"QM": 1}}},
            "statistics": {"Train": {"INTERACTION": {"N": 2, "RMSD": 1.0}}, "Test": {},
                           "Ignore": None},
            "outliers": {"INTERACTION": {str(i): {"molecule": "water#water", "QM": 1, "ACT": 2}
                                         for i in range(30)}},
            "Timings": {"Processes": "1 Master"},
        }
        kept = evaluation.digest(result)
        self.assertEqual([{"name": "water#water", "dataset": "Train", "points": 2},
                          {"name": "methanol", "dataset": "Test", "points": 0}],
                         kept["compounds"])
        self.assertEqual({"Train": {"INTERACTION": {"N": 2, "RMSD": 1.0}}}, kept["statistics"])
        self.assertEqual(20, len(kept["outliers"]["INTERACTION"]))
        self.assertEqual({"molecule": "water#water", "QM": 1, "ACT": 2, "calculation": "0"},
                         kept["outliers"]["INTERACTION"][0])
        self.assertNotIn("atoms", str(kept))
        self.assertNotIn("Timings", kept)
        # A result of another shape is passed on or gives empty lists
        self.assertIsNone(evaluation.digest(None))
        self.assertEqual({"compounds": [], "statistics": {}, "outliers": {}},
                         evaluation.digest({}))


if __name__ == "__main__":
    unittest.main()
