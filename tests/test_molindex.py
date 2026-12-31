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
@brief Tests of reading one compound of a molprop file without reading the
file up to it.
"""
import os
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest import mock

from act_gui import evaluation, molindex
from tests.test_evaluation import ION_WATER, MOLPROP

## A molprop file with two compounds of the same name, a compound without
## anything, names that need the encoding of the file and a name with the
## characters of a tag
NAMES = """<?xml version="1.0" encoding="ISO-8859-1"?>
<molecules>
  <molecule molname="twice"><experiment datafile="a"/></molecule>
  <molecule molname="nothing"/>
  <molecule molname='a>b "c"' other="1">
    <experiment datafile="b"/>
    <molinfo cas="" iupac="caf\u00e9 &amp; more"></molinfo>
  </molecule>
  <molecule molname="twice"><molinfo iupac="twice"/><experiment datafile="c"/></molecule>
</molecules>
"""


def datafiles(found):
    """!
    @brief The data files of the calculations of compounds.
    @param found The elements of the compounds.
    @return For each compound the data files of its calculations.
    """
    return [[experiment.get("datafile") for experiment in element.findall("experiment")]
            for element in found]


class MolindexTest(unittest.TestCase):
    """!
    @brief The compounds of a molprop file by their names.
    """

    def setUp(self):
        """!
        @brief A directory for the files, and nothing known of any file.
        """
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(molindex.forget)
        self.dir = Path(self._tmp.name)
        molindex.forget()

    def write(self, text, name="mp.xml", encoding="iso-8859-1"):
        """!
        @brief Write a molprop file.
        @param text     The content.
        @param name     The name of the file.
        @param encoding The encoding of the file.
        @return The file.
        """
        path = self.dir / name
        path.write_bytes(text.encode(encoding))
        return path

    def test_compounds_by_name(self):
        """!
        @brief A compound is found by its name and by its IUPAC name, with
        all that it holds, and a name that the file does not have gives
        nothing.
        """
        path = self.write(MOLPROP)
        self.assertEqual([["0001"]], datafiles(molindex.molecules(path, "water")))
        for name in ("w2", "water#water"):
            found = molindex.molecules(path, name)
            self.assertEqual([["0007", "0008"]], datafiles(found), name)
            self.assertEqual("w2", found[0].get("molname"))
            self.assertEqual(2, len(found[0].find("fragments").findall("fragment")))
        for name in ("nothing", "molecules", "", "wat"):
            self.assertEqual([], molindex.molecules(path, name), name)

    def test_names(self):
        """!
        @brief Compounds with the same name come in the order of the file,
        a name is read as XML in the encoding of the file, and a compound
        without anything is not found.
        """
        path = self.write(NAMES)
        self.assertEqual([["a"], ["c"]], datafiles(molindex.molecules(path, "twice")))
        self.assertEqual([["b"]], datafiles(molindex.molecules(path, 'a>b "c"')))
        self.assertEqual([["b"]], datafiles(molindex.molecules(path, "caf\u00e9 & more")))
        self.assertEqual([], molindex.molecules(path, "nothing"))
        # In UTF-8, with and without a declaration
        text = NAMES.replace("ISO-8859-1", "UTF-8")
        for content in (text, text.split("\n", 1)[1]):
            path = self.write(content, "utf8.xml", "utf-8")
            self.assertEqual([["b"]], datafiles(molindex.molecules(path, "caf\u00e9 & more")))

    def test_only_the_compound_is_read(self):
        """!
        @brief The file is searched once, and after that only the part with
        the compound is read.
        """
        path = self.write(MOLPROP)
        with mock.patch.object(molindex, "_search", wraps=molindex._search) as search:
            for _ in range(3):
                self.assertEqual([["0007", "0008"]], datafiles(molindex.molecules(path, "w2")))
            self.assertEqual(1, search.call_count)
            # A file that changed is searched again
            path.write_text(ION_WATER)
            self.assertEqual([], molindex.molecules(path, "w2"))
            self.assertEqual([["0719"]], datafiles(molindex.molecules(path, "water#sodium")))
            self.assertEqual(2, search.call_count)

    def test_files_that_are_kept(self):
        """!
        @brief The places of the compounds are kept for a few files, those
        that were used last.
        """
        paths = [self.write(MOLPROP, "mp%d.xml" % number)
                 for number in range(molindex.MAX_FILES + 1)]
        with mock.patch.object(molindex, "_search", wraps=molindex._search) as search:
            for path in paths:
                molindex.molecules(path, "w2")
            # The last ones are known, the first one is not any more
            molindex.molecules(paths[-1], "w2")
            molindex.molecules(paths[1], "w2")
            self.assertEqual(len(paths), search.call_count)
            molindex.molecules(paths[0], "w2")
            self.assertEqual(len(paths) + 1, search.call_count)

    def test_files_that_are_read_as_a_whole(self):
        """!
        @brief A file of which the tags cannot be found in its bytes is told
        to be one, and a calculation in it is found all the same.
        """
        comment = MOLPROP.replace("<molecules>", "<molecules><!-- <molecule molname=\"w2\"> -->")
        data = MOLPROP.replace('<molecule molname="water">',
                               '<molecule molname="water"><note><![CDATA[</molecule>]]></note>')
        space = MOLPROP.replace("<molecules>", '<molecules xmlns:a="urn:a">') \
            .replace('<experiment datafile="0008">', '<experiment datafile="0008" a:b="c">')
        inside = MOLPROP.replace('<experiment datafile="0001">',
                                 '<molecule molname="in"/><experiment datafile="0001">')
        cases = {"comment": comment, "data": data, "namespace": space, "inside": inside,
                 "encoding": MOLPROP.replace("ISO-8859-1", "EBCDIC-CP-US")}
        for name, text in cases.items():
            path = self.write(text, name + ".xml")
            self.assertIsNone(molindex.molecules(path, "w2"), name)
        path = self.write(MOLPROP.replace("ISO-8859-1", "UTF-16"), "wide.xml", "utf-16")
        self.assertIsNone(molindex.molecules(path, "w2"))
        for name in ("comment", "data", "namespace", "wide"):
            atoms = evaluation.structure([self.dir / (name + ".xml")], "w2", "0008")
            self.assertEqual([2.0], [atom["y"] for atom in atoms], name)
        for name, text in (("empty", ""), ("none", "<molecules/>"),
                           ("open", "<molecules><molecule molname="),
                           ("unclosed", '<molecules><molecule molname="w2">')):
            path = self.write(text, name + ".xml")
            self.assertIsNone(molindex.molecules(path, "w2"), name)
            with self.assertRaises(evaluation.EvaluationError, msg=name):
                evaluation.structure([path], "w2", "0008")

    def test_file_with_one_compound(self):
        """!
        @brief The compounds with a name as a molprop file of their own,
        for a program that would read the whole file: what the file has
        around its compounds and those compounds, as the bytes of the file.
        """
        path = self.write(MOLPROP)
        only = molindex.extract(path, "w2")
        self.assertTrue(only.startswith(MOLPROP.split("<molecule ")[0].encode()))
        self.assertTrue(only.endswith(b"</molecules>\n"))
        root = ElementTree.fromstring(only)
        self.assertEqual("molecules", root.tag)
        self.assertEqual([["0007", "0008"]], datafiles(root.findall("molecule")))
        self.assertEqual("w2", root.find("molecule").get("molname"))
        # The same compound, read from the file with it only
        other = self.dir / "only.xml"
        other.write_bytes(only)
        self.assertEqual(evaluation.structure([path], "w2", "0007"),
                         evaluation.structure([other], "water#water", "0007"))
        self.assertEqual([], molindex.molecules(other, "water"))
        # All compounds with the name, in the encoding of the file
        path = self.write(NAMES, "names.xml")
        only = molindex.extract(path, "twice")
        self.assertEqual([["a"], ["c"]], datafiles(ElementTree.fromstring(only).findall("molecule")))
        only = molindex.extract(path, "caf\u00e9 & more")
        self.assertIn("caf\u00e9 &amp; more".encode("iso-8859-1"), only)
        self.assertNotIn("caf\u00e9".encode("utf-8"), only)
        self.assertEqual(['a>b "c"'], [molecule.get("molname")
                                       for molecule in ElementTree.fromstring(only).findall("molecule")])
        # No such compound, and files that are not read in parts: the whole file is to be used
        for name in ("nothing", "tw", ""):
            self.assertIsNone(molindex.extract(path, name), name)
        comment = self.write(MOLPROP.replace("<molecules>", "<molecules><!-- none -->"), "comment.xml")
        self.assertIsNone(molindex.extract(comment, "w2"))
        with mock.patch.object(molindex, "_MAX_AROUND", 10):
            self.assertIsNone(molindex.extract(path, "twice"))
        with self.assertRaises(OSError):
            molindex.extract(self.dir / "none.xml", "w2")

    def test_file_that_cannot_be_read(self):
        """!
        @brief A file that is not there is an error of the file.
        """
        with self.assertRaises(OSError):
            molindex.molecules(self.dir / "none.xml", "w2")
        with self.assertRaises(evaluation.EvaluationError):
            evaluation.structure([self.dir / "none.xml"], "w2", "0008")

    def test_same_as_the_whole_file(self):
        """!
        @brief Reading the parts gives what reading the whole file gives,
        for every name of a file with many compounds.
        """
        many = ['<?xml version="1.0"?>', "<molecules>"]
        for number in range(200):
            many.append('<molecule molname="m%d"><molinfo iupac="name %d"/>' % (number, number % 150))
            many.extend('<experiment datafile="%d-%d"><atom name="O" obtype="o">'
                        "<x>%d</x><y>0</y><z>0</z></atom></experiment>" % (number, calc, number)
                        for calc in range(3))
            many.append("</molecule>")
        many.append("</molecules>")
        path = self.write("\n".join(many), "many.xml")
        for number in range(200):
            for name in ("m%d" % number, "name %d" % (number % 150)):
                whole = datafiles(evaluation._scan(path, name))
                self.assertEqual(whole, datafiles(molindex.molecules(path, name)), name)
                self.assertTrue(whole, name)
        # The second compound with a name is found by its calculation
        atoms = evaluation.structure([path], "name 20", "170-2")
        self.assertEqual([170.0], [atom["x"] for atom in atoms])
        self.assertGreater(os.path.getsize(path), 0)


if __name__ == "__main__":
    unittest.main()
