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
@brief Tests of what the website reads from the database.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from act_gui.site import database as db_module
from act_gui.site.database import (PAGE_SIZE, SUGGESTIONS, Database, DatabaseError, compound_name,
                                   family)
from tests.site_fixture import ALKANES, HIDDEN_VALUE, SECRET_VALUE, build_database


class DatabaseTest(unittest.TestCase):
    """!
    @brief The database is read a few rows at a time, and only what is
    marked for the website.
    """

    @classmethod
    def setUpClass(cls):
        """!
        @brief Write the small database once.
        """
        cls._tmp = tempfile.TemporaryDirectory()
        cls.path = build_database(Path(cls._tmp.name) / "test.dat")
        cls.db = Database(cls.path)

    @classmethod
    def tearDownClass(cls):
        """!
        @brief Remove the database.
        """
        cls._tmp.cleanup()

    def test_only_a_database_is_opened(self):
        """!
        @brief A file that is missing or is something else is refused.
        """
        with self.assertRaises(DatabaseError):
            Database(Path(self._tmp.name) / "missing.dat")
        other = Path(self._tmp.name) / "other.dat"
        other.write_text("This is not a database")
        with self.assertRaises(DatabaseError):
            Database(other)
        empty = Path(self._tmp.name) / "empty.dat"
        conn = sqlite3.connect(empty)
        conn.execute("create table phasetype (phaseid integer, phase text)")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(DatabaseError, "not an Alexandria database"):
            Database(empty)

    def test_the_file_is_opened_for_reading_only(self):
        """!
        @brief Nothing that goes through the module can change the database.
        """
        conn = self.db._connect()  # pylint: disable=protected-access
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("delete from molecules")
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("create table x (y integer)")
        finally:
            conn.close()

    def test_a_list_comes_one_page_at_a_time(self):
        """!
        @brief A page has at most PAGE_SIZE compounds and tells whether there are more.
        """
        total = ALKANES + 6
        first = self.db.compounds()
        self.assertEqual(PAGE_SIZE, len(first.compounds))
        self.assertEqual(total, first.total)
        self.assertTrue(first.more)
        # In the order of the database
        self.assertEqual("ethanol-trans", first.compounds[0].name)
        last = self.db.compounds(page=(total - 1) // PAGE_SIZE)
        self.assertEqual(total - PAGE_SIZE * ((total - 1) // PAGE_SIZE), len(last.compounds))
        self.assertFalse(last.more)
        beyond = self.db.compounds(page=50)
        self.assertEqual([], beyond.compounds)
        # All pages together are the list, without repeats
        names = []
        for number in range(10):
            page = self.db.compounds(page=number, order="name")
            names += [c.name for c in page.compounds]
            if not page.more:
                break
        self.assertEqual(total, len(names))
        self.assertEqual(total, len(set(names)))
        for wrong in (-1, True, 1.5, "2", 10 ** 9):
            with self.assertRaises(DatabaseError):
                self.db.compounds(page=wrong)
        with self.assertRaises(DatabaseError):
            self.db.compounds(order="molid; drop table molecules")

    def test_no_function_gives_more_than_a_page(self):
        """!
        @brief Whatever is asked, a list is a page: the functions take no
        number of rows.
        """
        import inspect  # pylint: disable=import-outside-toplevel
        for name in ("compounds", "property_search", "suggest"):
            parameters = inspect.signature(getattr(Database, name)).parameters
            for word in ("limit", "size", "count", "rows", "number"):
                self.assertNotIn(word, parameters, name)
        self.assertLessEqual(PAGE_SIZE, 25)
        self.assertLessEqual(len(self.db.compounds(query="alkane").compounds), PAGE_SIZE)
        self.assertLessEqual(len(self.db.compounds(classes=["alkane"]).compounds), PAGE_SIZE)
        self.assertLessEqual(len(self.db.suggest("alkane")), SUGGESTIONS)
        self.assertEqual(SUGGESTIONS, len(self.db.suggest("alkane")))

    def test_search(self):
        """!
        @brief By name or synonym, CAS number, formula, kind, phase and class.
        """
        names = lambda page: [c.name for c in page.compounds]  # noqa: E731
        # The exact name first, then names that start with the text, then the others
        self.assertEqual(["ethanol-trans", "methanol"], names(self.db.compounds(query="ethanol")))
        self.assertEqual(["methanol"], names(self.db.compounds(query="wood")))
        self.assertEqual(["water"], names(self.db.compounds(query="7732-18-5")))
        self.assertEqual(["water"], names(self.db.compounds(query="937")))
        self.assertEqual(["benzene"], names(self.db.compounds(formula="C6H6")))
        self.assertEqual(["water", "strange"], names(self.db.compounds(organic=False)))
        self.assertEqual(["ethanol-trans", "methanol", "water", "benzene"],
                         names(self.db.compounds(phase="liquid")))
        self.assertEqual(["ethanol-trans", "methanol"], names(self.db.compounds(classes=["alcohol"])))
        self.assertEqual([], names(self.db.compounds(classes=["alcohol", "aromatic"])))
        self.assertEqual(["methanol", "ethanol-trans"],
                         names(self.db.compounds(classes=["alcohol"], order="weight")))
        for wrong in ({"query": "e"}, {"query": "x" * 101}, {"phase": "plasma"},
                      {"phase": "liquid' or '1'='1"}, {"classes": ["secret_class"]},
                      {"classes": ["nothing"]}):
            with self.assertRaises(DatabaseError):
                self.db.compounds(**wrong)

    def test_text_of_a_visitor_is_never_part_of_a_statement(self):
        """!
        @brief Quotes, wildcards and SQL in what is searched for are text.
        """
        names = lambda page: [c.name for c in page.compounds]  # noqa: E731
        self.assertEqual(["benzene"], names(self.db.compounds(query="O'Hara")))
        self.assertEqual(["benzene"], names(self.db.compounds(query="100%_pure")))
        # A percent sign and an underscore stand for themselves
        self.assertEqual(["benzene"], names(self.db.compounds(query="0%")))
        self.assertEqual([], names(self.db.compounds(query="%%")))
        self.assertEqual([], names(self.db.compounds(query="e_h")))
        for attack in ("x' or '1'='1", '" or 1=1 --', "'; drop table molecules; --",
                       "ethanol' union select * from molproperty --"):
            self.assertEqual([], names(self.db.compounds(query=attack)), attack)
            self.assertEqual([], names(self.db.compounds(formula=attack)), attack)
            self.assertEqual([], self.db.suggest(attack), attack)
            self.assertIsNone(self.db.compound(attack))
        self.assertEqual(ALKANES + 6, self.db.compounds().total)

    def test_suggestions(self):
        """!
        @brief A few names for the search box, those that start with the text first.
        """
        self.assertEqual(["ethanol-trans", "methanol"], [c.name for c in self.db.suggest("ethan")])
        self.assertEqual(["methanol"], [c.name for c in self.db.suggest("meth")])
        self.assertEqual(["water"], [c.name for c in self.db.suggest("dihydrogen")])
        self.assertEqual([], self.db.suggest("e"))
        self.assertEqual([], self.db.suggest("x" * 200))

    def test_a_compound(self):
        """!
        @brief What is known about a compound, with its values by phase,
        only from the sources that the website shows.
        """
        ethanol = self.db.compound("ethanol-trans")
        self.assertEqual("ethanol", ethanol.html)
        self.assertEqual("C2H6O", ethanol.formula)
        self.assertEqual("C<sub>s</sub>", ethanol.point_group)
        self.assertEqual(1, ethanol.symmetry_number)
        self.assertEqual(1, ethanol.rotatable_bonds)
        # Not the name, the CAS number and the InChI once more, and no class that is hidden
        self.assertEqual(["ethyl alcohol"], ethanol.synonyms)
        self.assertEqual(["alcohol"], ethanol.classes)
        self.assertEqual(["gas", "liquid"], list(ethanol.properties))
        self.assertEqual(["Experiment", "G4"], ethanol.columns["gas"])
        self.assertEqual(["Experiment", "CGenFF", "GAFF"], ethanol.columns["liquid"])
        gas = ethanol.properties["gas"]
        # The value that is not a number is left out, and so is its property
        self.assertEqual(["Enthalpy of formation"], [row.name for row in gas])
        measured = gas[0].values["Experiment"]
        self.assertEqual([-234.8, -226.9], [v.value for v in measured])
        self.assertEqual(["", "Older value, superseded."], [v.note for v in measured])
        self.assertEqual(["Lide2009a"], measured[0].references)
        everything = [v.value for row in gas for values in row.values.values() for v in values]
        self.assertNotIn(HIDDEN_VALUE, everything)
        liquid = ethanol.properties["liquid"]
        self.assertEqual([298.15, 323.15], [row.temperature for row in liquid])
        cgenff = liquid[0].values["CGenFF"]
        self.assertEqual(["all bonds constrained", "flexible", "bonds to hydrogen constrained"],
                         [v.constraint for v in cgenff])
        self.assertEqual(["CGenFF-ALLBONDS", "CGenFF-FLEX", "CGenFF-HBONDS"],
                         [v.source for v in cgenff])
        # The references in the order in which the values use them
        self.assertEqual(["Lide2009a", "Ghahremanpour2018a", "Spoel2017a", "Caleman2012a"],
                         [r.key for r in ethanol.references])
        self.assertEqual("10.1038/sdata.2018.62", ethanol.references[1].doi)

        acetate = self.db.compound("acetate")
        self.assertEqual(-1, acetate.charge)
        self.assertEqual({}, acetate.properties)
        strange = self.db.compound("strange")
        self.assertIsNone(strange.rotatable_bonds)
        self.assertEqual("", strange.point_group)
        for name in ("nothing", "", "ethanol-trans.sdf/..", "../x", "a b", "x" * 300, None):
            self.assertIsNone(self.db.compound(name), name)

    def test_search_by_measured_values(self):
        """!
        @brief Compounds with measured values in ranges: names, no values.
        """
        names = lambda page: [c.name for c in page.compounds]  # noqa: E731
        self.assertEqual(["ethanol-trans", "methanol"],
                         names(self.db.property_search("liquid", {1: (700.0, 800.0)})))
        self.assertEqual(["water", "benzene"],
                         names(self.db.property_search("liquid", {1: (800.0, None)})))
        self.assertEqual(["methanol"],
                         names(self.db.property_search("liquid", {1: (786.0, 790.0)},
                                                       classes=["alcohol"])))
        # Computed values do not count: ethanol has 805.5 from a simulation
        self.assertEqual(["water", "benzene"],
                         names(self.db.property_search("liquid", {1: (800.0, 1000.0)})))
        self.assertEqual(["ethanol-trans", "water"],
                         names(self.db.property_search("gas", {12: (None, -230.0)})))
        self.assertFalse(hasattr(self.db.property_search("liquid", {1: (0.0, None)}).compounds[0],
                                 "value"))
        for phase, ranges in (("liquid", {}), ("liquid", {1: (None, None)}),
                              ("liquid", {99: (1.0, 2.0)}), ("liquid", {12: (1.0, 2.0)}),
                              ("plasma", {1: (1.0, 2.0)}), ("liquid", {1: (float("nan"), None)})):
            with self.assertRaises(DatabaseError):
                self.db.property_search(phase, ranges)
        self.assertEqual({1: (763.0, 997.0)}, self.db.bounds("liquid"))

    def test_what_there_is(self):
        """!
        @brief The properties with their counts, the classes, the sources
        and the size of the database, without what is hidden.
        """
        types = {p.propid: p for p in self.db.property_types()}
        # The value of the source that is not shown is not counted
        self.assertEqual({"gas": 10}, types[12].counts)
        self.assertEqual({"liquid": 9}, types[1].counts)
        # A value that is not a number is not counted, and it is the only entropy
        self.assertNotIn(15, types)
        self.assertEqual("Liquid density", types[1].name)
        self.assertEqual(["alcohol", "alkane", "aromatic"], self.db.classes())
        self.assertEqual(["Experiment", "G4 (Ghahremanpour2018a)"],
                         [s.label for s in self.db.sources("gas", 12)])
        self.assertEqual([], self.db.sources("liquid", 12))
        self.assertEqual({"compounds": ALKANES + 6, "values": 19, "references": 4},
                         self.db.statistics())

    def test_pairs_for_the_correlation(self):
        """!
        @brief Two values of the same compound at the same temperature,
        of measured values the preferred one.
        """
        pairs = self.db.pairs("gas", 12, 1, "gas", 12, 2)
        # By value, not in the order of the database
        self.assertEqual([-241.8, -234.8, -201.0, 82.9], pairs.x)
        self.assertEqual([-241.2, SECRET_VALUE, -200.2, 500.0], pairs.y)
        self.assertEqual([False] * 4, pairs.chosen)
        self.assertEqual([298.15] * 4, pairs.temperature)
        # The compound of each point, for the server
        self.assertEqual(["water", "ethanol-trans", "methanol", "benzene"],
                         [self.db.compound_of(molid).name for molid in pairs.molid])
        self.assertIsNone(self.db.compound_of(99999))
        hidden = self.db.pairs("gas", 12, 1, "gas", 12, 2, hide_noted=True)
        self.assertEqual([-241.8, -234.8, -201.0], sorted(hidden.x))
        alcohols = self.db.pairs("gas", 12, 1, "gas", 12, 2, chosen_class="alcohol")
        self.assertEqual([False, True, True, False], alcohols.chosen)
        cold = self.db.pairs("gas", 12, 1, "gas", 12, 2, temperatures=(0.0, 100.0))
        self.assertEqual([], cold.x)
        across = self.db.pairs("liquid", 1, 1, "gas", 12, 1)
        self.assertEqual(4, len(across.x))
        for wrong in (("gas", 12, 7, "gas", 12, 2), ("gas", 12, 1, "liquid", 12, 2),
                      ("gas", 99, 1, "gas", 12, 2), ("plasma", 12, 1, "gas", 12, 2)):
            with self.assertRaises(DatabaseError):
                self.db.pairs(*wrong)
        with self.assertRaises(DatabaseError):
            self.db.pairs("gas", 12, 1, "gas", 12, 2, chosen_class="secret_class")

    def test_names(self):
        """!
        @brief The name of a compound in an address and the column of a source.
        """
        self.assertEqual("ethanol-trans", compound_name("ethanol-trans.sdf"))
        self.assertEqual("x", compound_name("x.SDF"))
        self.assertEqual("", compound_name(None))
        self.assertEqual(("CGenFF", "flexible"), family("CGenFF-FLEX"))
        self.assertEqual(("G4", ""), family("G4"))
        self.assertEqual(3, len(db_module.PHASES))


if __name__ == "__main__":
    unittest.main()
