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
@brief A small Alexandria database and the files of a website, for the
tests of act_gui.site.

The tables are those of AlexandriaDB.dat; the compounds and the values are
made up. No test reads the real database.
"""
import sqlite3
from pathlib import Path
from typing import Dict

## The tables of the Alexandria database
SCHEMA = """
create table classification ( classid integer primary key, class text, website boolean );
create table pointgroup ( pgid integer primary key, pointgroup text, rotsymm integer, pg_html text, pg_latex text );
create table proptypes ( propid integer primary key, prop text, longprop text, unit_text text, ndigits integer, tolerance float, reltol integer, printtol float, abbrv_html text, unit_html text, abbrv_latex text, unit_latex text, liquid integer, gas integer, solid integer, wikipedia text );
create table datasource ( srcid integer primary key, source text, reference text, theory boolean, website boolean );
create table molpropnotes ( mpnid integer primary key, molpropid integer, note text );
create table phasetype ( phaseid integer primary key, phase text );
create table molproperty ( molpropid integer primary key, molid integer, phaseid integer, temperature float, pressure float, propid integer, value float, error float, srcid integer, mpnid integer, preferred integer );
create table link_molprop_ref ( mprid integer primary key, molpropid integer, refid integer );
create table link_mol_class ( mcid integer primary key, molid integer, classid integer );
create table molecules ( molid integer primary key, parentid integer, iupac text, cas text, formula text, weight float, charge integer, multiplicity integer, csid text, pubchem text, stdinchi text, inchikey text, organic boolean, filename text, rotbonds integer, pgid integer, html text, latex text );
create table synonyms ( synid integer primary key, molid integer, name text );
create table reference ( refid integer primary key, ref text, author text, journal text, volume text, pages text, year text, title text, doi text );
create table molorder ( ordid integer primary key, molid integer );
"""

## The number of made-up alkanes, more than two pages of a list
ALKANES = 60
## A value that only a source that the website does not show has
HIDDEN_VALUE = 123456.789
## A value of the correlation between measured and computed enthalpies
SECRET_VALUE = -238.42

SDF = """ethanol
  test

  3  2  0  0  0  0  0  0  0  0999 V2000
    0.0000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    1.5000    0.0000    0.0000 C   0  0  0  0  0  0  0  0  0  0  0  0
    2.0000    1.3000    0.0000 O   0  0  0  0  0  0  0  0  0  0  0  0
  1  2  1  0
  2  3  1  0
M  END
$$$$
"""

## A PNG file of one white point
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c4944415408d763f8ffff3f0005fe02fea7359d510000000049454e44ae426082")


def build_database(path: Path) -> Path:
    """!
    @brief Write the small database.
    @param path The file to write.
    @return The file.
    """
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany("insert into phasetype values (?, ?)",
                     [(1, "gas"), (2, "liquid"), (3, "solid"), (4, "plasma")])
    conn.executemany("insert into pointgroup values (?, ?, ?, ?, ?)",
                     [(1, "Cs", 1, "C<sub>s</sub>", "C$_s$"), (2, "C2v", 2, "C<sub>2v</sub>", "")])
    conn.executemany(
        "insert into classification values (?, ?, ?)",
        [(1, "alcohol", 1), (2, "alkane", 1), (3, "secret_class", 0), (4, "aromatic", 1)])
    conn.executemany(
        "insert into proptypes (propid, prop, longprop, unit_text, ndigits, abbrv_html, unit_html, "
        "liquid, gas, solid, wikipedia) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(1, "density", "Liquid density", "g/l", 1, "&rho;", "g/l", 1, 0, 0,
          "https://en.wikipedia.org/wiki/Density"),
         (12, "DeltaHform", "Enthalpy of formation", "kJ/mol", 1, "&Delta;H<sub>form</sub>",
          "kJ/mol", 0, 1, 0, ""),
         (15, "S0", "Standard Entropy", "J/mol K", 1, "S<sup>0</sup>", "J/mol K", 1, 1, 0, "")])
    conn.executemany(
        "insert into datasource values (?, ?, ?, ?, ?)",
        [(1, "Experiment", "", 0, 1), (2, "G4", "Ghahremanpour2018a", 1, 1),
         (3, "CGenFF-FLEX", "Spoel2017a", 1, 1), (4, "CGenFF-HBONDS", "Spoel2017a", 1, 1),
         (5, "CGenFF-ALLBONDS", "Spoel2017a", 1, 1), (6, "GAFF-ALLBONDS", "Caleman2012a", 1, 1),
         (7, "Unpublished", "", 1, 0)])
    conn.executemany(
        "insert into reference values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(1, "Ghahremanpour2018a", "M. M. Ghahremanpour and others", "Sci. Data", "5", "180062",
          "2018", "The Alexandria Library", "10.1038/sdata.2018.62"),
         (2, "Spoel2017a", "D. van der Spoel and others", "J. Chem. Theory Comput.", "",
          "", "2017", "Liquids <b>bold</b>", ""),
         (3, "Lide2009a", "D. R. Lide", "CRC Handbook", "90", "1", "2009", "Handbook", ""),
         (4, "Caleman2012a", "C. Caleman and others", "J. Chem. Theory Comput.", "8", "61",
          "2012", "Force field benchmark", "10.1021/ct200731v")])
    molecules = [
        # molid, iupac, cas, formula, weight, charge, mult, csid, pubchem, inchi, key, organic,
        # filename, rotbonds, pgid, html
        (1, "ethanol", "64-17-5", "C2H6O", 46.07, 0, 1, "682", "702",
         "InChI=1S/C2H6O/c1-2-3/h3H,2H2,1H3", "LFQSCWFLJHTTHZ-UHFFFAOYSA-N", 1,
         "ethanol-trans.sdf", 1, 1, "ethanol"),
        (2, "methanol", "67-56-1", "CH4O", 32.04, 0, 1, "864", "887", "InChI=1S/CH4O/c1-2/h2H,1H3",
         "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, "methanol.sdf", 0, 1, "methanol"),
        (3, "oxidane", "7732-18-5", "H2O", 18.02, 0, 1, "937", "962", "InChI=1S/H2O/h1H2",
         "XLYOFNOQVPJJNP-UHFFFAOYSA-N", 0, "water.sdf", 0, 2, "oxidane"),
        (4, "acetate", "71-50-1", "C2H3O2", 59.04, -1, 1, "170", "175", "", "", 1,
         "acetate.sdf", 0, 1, "acetate"),
        (5, "benzene", "71-43-2", "C6H6", 78.11, 0, 1, "236", "241", "", "", 1,
         "benzene.sdf", 0, 1, "benzene"),
        (6, "<script>alert(1)</script>", "", "X", 1.0, 0, 1, "", "", "", "", 0,
         "strange.sdf", None, None, "1-<i>tert</i>-butyl <script>alert(1)</script>"),
    ]
    for number in range(ALKANES):
        molecules.append((100 + number, "alkane %02d" % number, "", "C%dH%d" % (number + 1, 2 * number + 4),
                          14.0 * (number + 1) + 2, 0, 1, "", "", "", "", 1,
                          "alkane-%02d.sdf" % number, number, 1, "alkane %02d" % number))
    conn.executemany(
        "insert into molecules (molid, iupac, cas, formula, weight, charge, multiplicity, csid, "
        "pubchem, stdinchi, inchikey, organic, filename, rotbonds, pgid, html) "
        "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", molecules)
    conn.executemany("insert into molorder (molid) values (?)", [(m[0],) for m in molecules])
    synonyms = [(m[0], m[1]) for m in molecules] + [
        (1, "ethyl alcohol"), (1, "64-17-5"), (1, "InChI=1S/C2H6O/c1-2-3/h3H,2H2,1H3"),
        (2, "methyl alcohol"), (2, "wood spirit"), (3, "water"), (3, "dihydrogen oxide"),
        (5, "benzol"), (5, "O'Hara's compound"), (5, "100%_pure")]
    conn.executemany("insert into synonyms (molid, name) values (?, ?)", synonyms)
    conn.executemany("insert into link_mol_class (molid, classid) values (?, ?)",
                     [(1, 1), (2, 1), (5, 4), (1, 3)] + [(100 + n, 2) for n in range(ALKANES)])
    values = [
        # molpropid, molid, phaseid, temperature, propid, value, error, srcid, mpnid, preferred
        (1, 1, 1, 298.15, 12, -234.8, 0.2, 1, 0, 1),
        (2, 1, 1, 298.15, 12, -226.9, 0.0, 1, 1, 0),          # noted, not preferred
        (3, 1, 1, 298.15, 12, SECRET_VALUE, 0.0, 2, 0, 0),    # G4
        (4, 1, 1, 298.15, 12, HIDDEN_VALUE, 0.0, 7, 0, 0),    # a source that is not shown
        (5, 1, 2, 298.15, 1, 785.1, 0.0, 1, 0, 1),
        (6, 1, 2, 298.15, 1, 805.5, 0.1, 3, 0, 0),
        (7, 1, 2, 298.15, 1, 804.4, 0.1, 4, 0, 0),
        (8, 1, 2, 298.15, 1, 805.6, 0.1, 5, 0, 0),
        (9, 1, 2, 298.15, 1, 797.0, 0.1, 6, 0, 0),
        (10, 1, 2, 323.15, 1, 763.0, 0.0, 1, 0, 1),
        (11, 1, 1, 298.15, 15, "nan", 0.0, 2, 0, 0),
        (12, 2, 1, 298.15, 12, -201.0, 0.3, 1, 0, 1),
        (13, 2, 1, 298.15, 12, -200.2, 0.0, 2, 0, 0),
        (14, 2, 2, 298.15, 1, 786.5, 0.0, 1, 0, 1),
        (15, 3, 1, 298.15, 12, -241.8, 0.0, 1, 0, 1),
        (16, 3, 1, 298.15, 12, -241.2, 0.0, 2, 0, 0),
        (17, 3, 2, 298.15, 1, 997.0, 0.0, 1, 0, 1),
        (18, 5, 1, 298.15, 12, 82.9, 0.9, 1, 0, 1),
        (19, 5, 1, 298.15, 12, 500.0, 0.0, 2, 2, 0),          # a computed value with a note
        (20, 5, 2, 298.15, 1, 873.8, 0.0, 1, 0, 1),
        (21, 3, 1, 500.0, 12, -243.8, 0.0, 1, 0, 1),          # another temperature, no partner
    ]
    conn.executemany(
        "insert into molproperty (molpropid, molid, phaseid, temperature, propid, value, error, "
        "srcid, mpnid, preferred) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
    conn.executemany("insert into molpropnotes values (?, ?, ?)",
                     [(0, 0, None), (1, 2, "Older value, superseded."),
                      (2, 19, "The calculation did not converge.")])
    conn.executemany("insert into link_molprop_ref (molpropid, refid) values (?, ?)",
                     [(1, 3), (3, 1), (6, 2), (7, 2), (8, 2), (9, 4), (5, 3), (13, 1)])
    conn.commit()
    conn.close()
    return path


def build_site(directory: Path) -> Dict[str, Path]:
    """!
    @brief Write the database and the files of a small website.
    @param directory An empty directory.
    @return The paths: database, compounds, content, files and spectra. The
    database is next to the directories of the files, as it was for the
    website in PHP: no address may give it.
    """
    files = directory / "www"
    (files / "ff").mkdir(parents=True)
    (files / "images").mkdir()
    (files / "ff" / "GAFF.zip").write_bytes(b"PK\x05\x06" + bytes(18))
    (files / "images" / "banner.png").write_bytes(PNG)
    database = build_database(files / "AlexandriaDB.dat")
    compounds = directory / "compounds"
    compounds.mkdir()
    for name in ("ethanol-trans", "methanol", "water"):
        (compounds / (name + ".sdf")).write_text(SDF)
    spectra = directory / "spectra"
    spectra.mkdir()
    (spectra / "ethanol-trans.png").write_bytes(PNG)
    content = directory / "content"
    (content / "pages").mkdir(parents=True)
    (content / "pages" / "forcefields.html").write_text(
        "<!-- title: Force field packages -->\n<p>Files for GROMACS{{ref:Caleman2012a}} and "
        'more{{ref:Spoel2017a}}, again{{ref:Caleman2012a}}.</p><p><a href="/ff/GAFF.zip">GAFF</a></p>\n')
    (content / "pages" / "people.html").write_text("<!-- title: People -->\n<p>Somebody.</p>\n")
    (content / "pages" / "faq.html").write_text("<p>No title here.</p>\n")
    (content / "pages" / "Not-A-Page.html").write_text("<p>Wrong name.</p>\n")
    (content / "news.html").write_text(
        "<!-- title: News -->\n" + "".join("<h3>News %d</h3><p>Text %d.</p>\n" % (n, n)
                                           for n in range(1, 6)))
    (content / "site.json").write_text('{"about": ["people", "faq", "missing"]}\n')
    return {"database": database, "compounds": compounds, "content": content, "files": files,
            "spectra": spectra}
