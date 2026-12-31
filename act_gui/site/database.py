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
@brief What the website reads from the Alexandria database, a few rows at
a time.

The database (AlexandriaDB.dat, an SQLite file) is not to be had in its
entirety. This module is the only code that opens it, and it gives:

- one page of names of compounds, for a list or a search;
- what is known about one compound;
- counts;
- the pairs of values of a correlation, which never leave the server: the
  module correlation draws them and gives a picture and the statistics.

Nothing here returns a whole table, and no function takes a number of rows
from the request: PAGE_SIZE is the most that a list gives.

The file is opened for reading only, for each request anew, and every
value from a request is passed to SQLite as a parameter, never as text of
the statement. Only what the database marks for the website is given: the
sources and the classes with website = 1.
"""
from __future__ import annotations

import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


## The number of compounds on a page of a list, which a request cannot change
PAGE_SIZE = 25
## The most names that the completion of the search box gives
SUGGESTIONS = 8
## The shortest text that is searched for
MIN_SEARCH_LENGTH = 2
## The longest text that is searched for
MAX_SEARCH_LENGTH = 100
## The phases that the website shows, in the order of the pages
PHASES = ("gas", "liquid", "solid")
## The source of measured values
EXPERIMENT = "Experiment"
## The columns by which a list of compounds can be ordered
ORDERS = {"": "ord.ordid", "name": "mol.iupac collate nocase", "weight": "mol.weight",
          "formula": "mol.formula", "cas": "mol.cas"}
## What the names of sources end with for simulations with constraints, with
## the word for it on the page
CONSTRAINTS = (("-FLEX", "flexible"), ("-HBONDS", "bonds to hydrogen constrained"),
               ("-ALLBONDS", "all bonds constrained"))
## The name of a compound in an address: the name of its file without .sdf
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,199}$")


class DatabaseError(Exception):
    """!
    @brief A request that the database cannot answer, with a message for the visitor.
    """


@dataclass
class Compound:
    """!
    @brief A compound in a list.
    """
    ## The name in an address, the name of the file without .sdf
    name: str
    ## The systematic name, with the HTML of the database
    html: str
    formula: str
    charge: int
    weight: Optional[float]
    cas: str


@dataclass
class Page:
    """!
    @brief One page of a list of compounds.
    """
    compounds: List[Compound]
    ## The number of the page, from zero
    number: int
    ## Whether there is a page after this one
    more: bool
    ## The number of compounds in the whole list
    total: int


@dataclass
class Value:
    """!
    @brief One value of a property of a compound.
    """
    value: float
    error: float
    ## The source as the database names it, CGenFF-HBONDS for instance
    source: str
    ## The word for the constraints of a simulation, empty if none
    constraint: str
    ## The note of a value that is known to be wrong, empty if none
    note: str
    ## The keys of the references of the value
    references: List[str]


@dataclass
class PropertyRow:
    """!
    @brief The values of one property at one temperature.
    """
    ## The short name with the HTML of the database, and the long name
    abbreviation: str
    name: str
    unit: str
    digits: int
    temperature: float
    ## The values by column: the source without what tells the constraints
    values: Dict[str, List[Value]]


@dataclass
class Reference:
    """!
    @brief A paper.
    """
    key: str
    author: str
    title: str
    journal: str
    volume: str
    pages: str
    year: str
    doi: str


@dataclass
class Details:
    """!
    @brief What is known about one compound.
    """
    name: str
    html: str
    iupac: str
    formula: str
    charge: int
    multiplicity: Optional[int]
    weight: Optional[float]
    cas: str
    chemspider: str
    pubchem: str
    inchi: str
    inchikey: str
    point_group: str
    symmetry_number: Optional[int]
    rotatable_bonds: Optional[int]
    synonyms: List[str]
    classes: List[str]
    ## The rows of the tables by phase, and their columns
    properties: Dict[str, List[PropertyRow]] = field(default_factory=dict)
    columns: Dict[str, List[str]] = field(default_factory=dict)
    ## The references of the values, in the order in which they are numbered
    references: List[Reference] = field(default_factory=list)


@dataclass
class PropertyType:
    """!
    @brief A property of which the database has values.
    """
    propid: int
    name: str
    abbreviation: str
    unit: str
    unit_text: str
    wikipedia: str
    ## The number of values by phase
    counts: Dict[str, int]
    ## The number of decimals with which a value is written
    digits: int = 2


@dataclass
class Source:
    """!
    @brief Where values of a property come from, for the correlation tool.
    """
    srcid: int
    label: str


@dataclass
class Pairs:
    """!
    @brief The values of two properties of the same compounds, by
    increasing value. For the module correlation only: these are many rows.
    Which compound a point is stays on the server, and so does the order
    of the database: the place of a point in these lists says nothing
    about its compound.
    """
    x: List[float]
    y: List[float]
    ## Whether the compound is of the class that was asked for
    chosen: List[bool]
    ## The compound of each point and the temperature of its two values (K)
    molid: List[int] = field(default_factory=list)
    temperature: List[float] = field(default_factory=list)


def compound_name(filename: Optional[str]) -> str:
    """!
    @brief The name of a compound in an address.
    @param filename The name of its file in the database.
    @return The name without .sdf, empty if there is none.
    """
    if not filename:
        return ""
    return filename[:-4] if filename.lower().endswith(".sdf") else filename


def family(source: str) -> Tuple[str, str]:
    """!
    @brief The column of a source in a table of properties.
    @param source The source as the database names it.
    @return The source without what tells the constraints, and the word for
    the constraints, empty if there are none.
    """
    for ending, word in CONSTRAINTS:
        if source.endswith(ending):
            return source[:-len(ending)], word
    return source, ""


def _like(text: str) -> str:
    """!
    @brief A pattern that finds a text anywhere, the text itself as it is.
    @param text What the visitor typed.
    @return The pattern for like with the escape character backslash.
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def _number(value: Any) -> Optional[float]:
    """!
    @brief A value of the database as a number.
    @param value What the database has: a number, or text such as nan.
    @return The number, None if it is none or not finite.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class Database:
    """!
    @brief The Alexandria database, for reading, a few rows at a time.
    """

    def __init__(self, path: Path) -> None:
        """!
        @brief Note the file and check that it is the database.
        @param path The SQLite file.
        @throws DatabaseError if it cannot be read or is another file.
        """
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise DatabaseError("The database %s does not exist" % self.path)
        try:
            with closing(self._connect()) as conn:
                tables = {row[0] for row in
                          conn.execute("select name from sqlite_master where type='table'")}
                self._phases = {row["phase"]: row["phaseid"]
                                for row in conn.execute("select phaseid, phase from phasetype")}
        except sqlite3.Error as exc:
            raise DatabaseError("The database %s cannot be read: %s" % (self.path, exc)) from exc
        needed = {"molecules", "molproperty", "proptypes", "datasource", "synonyms",
                  "reference", "classification", "pointgroup", "molorder"}
        if not needed <= tables:
            raise DatabaseError("%s is not an Alexandria database: it has no table %s"
                                % (self.path, ", ".join(sorted(needed - tables))))
        self._cache: Dict[str, Any] = {}

    def _connect(self) -> sqlite3.Connection:
        """!
        @brief Open the file for reading only.
        @return The connection, with rows that are read by name.
        """
        conn = sqlite3.connect("file:%s?mode=ro" % self.path.as_posix(), uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("pragma query_only = on")
        return conn

    def _rows(self, statement: str, parameters: Sequence[Any] = ()) -> List[sqlite3.Row]:
        """!
        @brief Run one statement.
        @param statement  The statement, with a question mark for each value.
        @param parameters The values.
        @return The rows.
        @throws DatabaseError if the database cannot be read.
        """
        try:
            with closing(self._connect()) as conn:
                return conn.execute(statement, tuple(parameters)).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("The database cannot be read") from exc

    def phase_id(self, phase: str) -> int:
        """!
        @brief The number of a phase in the database.
        @param phase gas, liquid or solid.
        @return The number.
        @throws DatabaseError for another phase.
        """
        if phase not in PHASES or phase not in self._phases:
            raise DatabaseError("There is no phase '%s'" % phase)
        return self._phases[phase]

    # ---- lists of compounds -------------------------------------------------

    @staticmethod
    def _compound(row: sqlite3.Row) -> Compound:
        """!
        @brief A row of the table of molecules as a compound of a list.
        @param row The row.
        @return The compound.
        """
        return Compound(name=compound_name(row["filename"]), html=row["html"] or row["iupac"] or "",
                        formula=row["formula"] or "", charge=row["charge"] or 0,
                        weight=_number(row["weight"]), cas=row["cas"] or "")

    def _page(self, where: str, parameters: Sequence[Any], page: int, order: str,
              best: str = "") -> Page:
        """!
        @brief One page of the compounds that meet a condition.
        @param where      The condition on the table mol, with question marks.
        @param parameters The values of the condition.
        @param page       The number of the page, from zero.
        @param order      A key of ORDERS.
        @param best       A name: with the order of the database, compounds
        with exactly this name come first, then those with a name that
        starts with it, shorter names first.
        @return The page.
        @throws DatabaseError for a page or an order that does not exist.
        """
        if order not in ORDERS:
            raise DatabaseError("The list cannot be ordered by '%s'" % order)
        ranking = ORDERS[order]
        ranked: List[Any] = []
        if best and not order:
            ranking = ("(case when exists (select 1 from synonyms as s where s.molid = mol.molid "
                       "and s.name = ? collate nocase) then 0 when exists (select 1 from "
                       "synonyms as s where s.molid = mol.molid and s.name like ? escape '\\') "
                       "then 1 else 2 end), length(mol.iupac), " + ranking)
            ranked = [best, _like(best)[1:]]
        if isinstance(page, bool) or not isinstance(page, int) or page < 0 or page > 100000:
            raise DatabaseError("There is no such page")
        tables = ("from molecules as mol join molorder as ord on ord.molid = mol.molid "
                  "where mol.filename is not null and mol.filename <> '' and (%s)" % where)
        total = self._rows("select count(*) " + tables, parameters)[0][0]
        # One row more than a page, to know whether there is a next page
        rows = self._rows("select mol.filename, mol.html, mol.iupac, mol.formula, mol.charge, "
                          "mol.weight, mol.cas " + tables +
                          " order by %s, mol.molid limit ? offset ?" % ranking,
                          list(parameters) + ranked + [PAGE_SIZE + 1, page * PAGE_SIZE])
        return Page(compounds=[self._compound(row) for row in rows[:PAGE_SIZE]],
                    number=page, more=len(rows) > PAGE_SIZE, total=total)

    def _class_ids(self, classes: Sequence[str]) -> List[int]:
        """!
        @brief The numbers of classes of compounds that the website shows.
        @param classes The names.
        @return The numbers, in the order of the names.
        @throws DatabaseError for a class that is not shown.
        """
        known = {row["class"]: row["classid"] for row in
                 self._rows("select classid, class from classification where website = 1")}
        found = []
        for name in classes:
            if name not in known:
                raise DatabaseError("There is no class '%s'" % name)
            found.append(known[name])
        return found

    def compounds(self, query: str = "", formula: str = "", organic: Optional[bool] = None,
                  phase: str = "", classes: Sequence[str] = (), page: int = 0,
                  order: str = "") -> Page:
        """!
        @brief One page of the list of compounds, or of a search in it.
        @param query   Part of a name, or a CAS or ChemSpider number; empty for all.
        @param formula Part of a formula; empty for all.
        @param organic True for organic compounds, False for inorganic, None for both.
        @param phase   Only compounds with values for this phase; empty for all.
        @param classes Only compounds of all of these classes.
        @param page    The number of the page, from zero.
        @param order   A key of ORDERS.
        @return The page.
        @throws DatabaseError for input that cannot be used.
        """
        where = ["1"]
        parameters: List[Any] = []
        query = query.strip()
        formula = formula.strip()
        for text in (query, formula):
            if len(text) > MAX_SEARCH_LENGTH:
                raise DatabaseError("The text to search for is too long")
        if query:
            if len(query) < MIN_SEARCH_LENGTH:
                raise DatabaseError("Give at least %d characters to search for"
                                    % MIN_SEARCH_LENGTH)
            where.append("(mol.cas = ? or mol.csid = ? or mol.molid in "
                         "(select molid from synonyms where name like ? escape '\\'))")
            parameters += [query, query, _like(query)]
        if formula:
            where.append("mol.formula like ? escape '\\'")
            parameters.append(_like(formula))
        if organic is not None:
            where.append("mol.organic = ?")
            parameters.append(1 if organic else 0)
        if phase:
            where.append("exists (select 1 from molproperty as mp join datasource as ds "
                         "on ds.srcid = mp.srcid where mp.molid = mol.molid and "
                         "mp.phaseid = ? and ds.website = 1)")
            parameters.append(self.phase_id(phase))
        for classid in self._class_ids(classes):
            where.append("mol.molid in (select molid from link_mol_class where classid = ?)")
            parameters.append(classid)
        return self._page(" and ".join(where), parameters, page, order, best=query)

    def suggest(self, text: str) -> List[Compound]:
        """!
        @brief A few compounds with a name that has a text in it, for the
        completion of the search box.
        @param text What the visitor typed so far.
        @return At most SUGGESTIONS compounds, names that start with the text
        first; none for a text that is too short or too long.
        """
        text = text.strip()
        if not MIN_SEARCH_LENGTH <= len(text) <= MAX_SEARCH_LENGTH:
            return []
        rows = self._rows(
            "select mol.filename, mol.html, mol.iupac, mol.formula, mol.charge, mol.weight, "
            "mol.cas, min(case when syn.name like ? escape '\\' then 0 else 1 end) as later, "
            "min(length(syn.name)) as size "
            "from synonyms as syn join molecules as mol on mol.molid = syn.molid "
            "where syn.name like ? escape '\\' and mol.filename is not null and mol.filename <> '' "
            "group by mol.molid order by later, size, mol.molid limit ?",
            [_like(text)[1:], _like(text), SUGGESTIONS])
        return [self._compound(row) for row in rows]

    def property_search(self, phase: str, ranges: Dict[int, Tuple[Optional[float], Optional[float]]],
                        classes: Sequence[str] = (), page: int = 0) -> Page:
        """!
        @brief One page of the compounds with measured values in given ranges.
        @param phase   The phase of the values.
        @param ranges  The lowest and the highest value by property, None
        for no bound; a compound must have a value in each range.
        @param classes Only compounds of all of these classes.
        @param page    The number of the page, from zero.
        @return The page: names, no values.
        @throws DatabaseError without a range, or for input that cannot be used.
        """
        phaseid = self.phase_id(phase)
        where = []
        parameters: List[Any] = []
        known = set(self.bounds(phase))
        for propid, (low, high) in sorted(ranges.items()):
            if low is None and high is None:
                continue
            if propid not in known:
                raise DatabaseError("There is no such property for the %s phase" % phase)
            condition = ("exists (select 1 from molproperty as mp join datasource as ds "
                         "on ds.srcid = mp.srcid where mp.molid = mol.molid and mp.phaseid = ? "
                         "and mp.propid = ? and ds.source = ? and ds.website = 1")
            parameters += [phaseid, propid, EXPERIMENT]
            for bound, sign in ((low, ">="), (high, "<=")):
                if bound is not None:
                    if not math.isfinite(bound):
                        raise DatabaseError("A bound must be a number")
                    condition += " and mp.value %s ?" % sign
                    parameters.append(bound)
            where.append(condition + ")")
        if not where:
            raise DatabaseError("Give the lowest or the highest value of at least one property")
        for classid in self._class_ids(classes):
            where.append("mol.molid in (select molid from link_mol_class where classid = ?)")
            parameters.append(classid)
        return self._page(" and ".join(where), parameters, page, "")

    # ---- one compound -------------------------------------------------------

    def compound(self, name: str) -> Optional[Details]:
        """!
        @brief What is known about one compound.
        @param name The name in the address.
        @return The compound with its values, None if there is none of that name.
        """
        if not NAME_PATTERN.match(name or ""):
            return None
        rows = self._rows(
            "select mol.*, pg.pg_html, pg.pointgroup, pg.rotsymm from molecules as mol "
            "left join pointgroup as pg on pg.pgid = mol.pgid where mol.filename = ? limit 1",
            [name + ".sdf"])
        if not rows:
            return None
        mol = rows[0]
        molid = mol["molid"]
        iupac = mol["iupac"] or ""
        synonyms = [row["name"] for row in self._rows(
            "select distinct name from synonyms where molid = ? order by name collate nocase "
            "limit 40", [molid])
            # Not the names and numbers that the page shows elsewhere
            if row["name"] not in (iupac, mol["html"], mol["cas"], name)
            and not row["name"].startswith("InChI=")]
        classes = [row["class"] for row in self._rows(
            "select c.class from classification as c join link_mol_class as l "
            "on l.classid = c.classid where l.molid = ? and c.website = 1 order by c.class",
            [molid])]
        rotbonds = mol["rotbonds"]
        details = Details(
            name=name, html=mol["html"] or iupac, iupac=iupac, formula=mol["formula"] or "",
            charge=mol["charge"] or 0, multiplicity=mol["multiplicity"],
            weight=_number(mol["weight"]), cas=mol["cas"] or "", chemspider=mol["csid"] or "",
            pubchem=mol["pubchem"] or "", inchi=mol["stdinchi"] or "",
            inchikey=mol["inchikey"] or "", point_group=mol["pg_html"] or mol["pointgroup"] or "",
            symmetry_number=mol["rotsymm"],
            rotatable_bonds=rotbonds if isinstance(rotbonds, int) and rotbonds >= 0 else None,
            synonyms=synonyms, classes=classes)
        keys: List[str] = []
        for phase in PHASES:
            if phase in self._phases:
                table, columns = self._property_rows(molid, phase, keys)
                if table:
                    details.properties[phase] = table
                    details.columns[phase] = columns
        details.references = self.references(keys)
        return details

    def _property_rows(self, molid: int, phase: str,
                       keys: List[str]) -> Tuple[List[PropertyRow], List[str]]:
        """!
        @brief The table of the properties of a compound in one phase.
        @param molid The compound.
        @param phase The phase.
        @param keys  The keys of the references so far; those of this table are added.
        @return The rows, by property and temperature, and the columns:
        measured values first, then the other sources by name.
        """
        rows = self._rows(
            "select mp.molpropid, mp.temperature, mp.value, mp.error, mp.mpnid, ds.source, "
            "pt.propid, pt.longprop, pt.abbrv_html, pt.unit_html, pt.ndigits, "
            "(select note from molpropnotes as n where n.mpnid = mp.mpnid and mp.mpnid <> 0) "
            "as note from molproperty as mp "
            "join datasource as ds on ds.srcid = mp.srcid "
            "join proptypes as pt on pt.propid = mp.propid "
            "where mp.molid = ? and mp.phaseid = ? and ds.website = 1 "
            "order by pt.propid, mp.temperature, ds.source, mp.molpropid",
            [molid, self.phase_id(phase)])
        if not rows:
            return [], []
        cited: Dict[int, List[str]] = {}
        for row in self._rows(
                "select distinct l.molpropid, r.ref from link_molprop_ref as l "
                "join reference as r on r.refid = l.refid "
                "join molproperty as mp on mp.molpropid = l.molpropid "
                "where mp.molid = ? and mp.phaseid = ? order by l.molpropid, r.ref",
                [molid, self.phase_id(phase)]):
            cited.setdefault(row["molpropid"], []).append(row["ref"])
        table: List[PropertyRow] = []
        seen = set()
        columns: List[str] = []
        current: Optional[PropertyRow] = None
        key: Optional[Tuple[int, float]] = None
        for row in rows:
            value = _number(row["value"])
            if value is None:
                continue
            here = (row["propid"], row["temperature"])
            if here != key or current is None:
                key = here
                current = PropertyRow(
                    abbreviation=row["abbrv_html"] or row["longprop"] or "",
                    name=row["longprop"] or "", unit=row["unit_html"] or "",
                    digits=row["ndigits"] if isinstance(row["ndigits"], int) else 2,
                    temperature=_number(row["temperature"]) or 0.0, values={})
                table.append(current)
            column, constraint = family(row["source"])
            if column not in seen:
                seen.add(column)
                columns.append(column)
            references = cited.get(row["molpropid"], [])
            for ref in references:
                if ref not in keys:
                    keys.append(ref)
            entry = Value(value=value, error=_number(row["error"]) or 0.0, source=row["source"],
                          constraint=constraint, note=row["note"] or "", references=references)
            # The same value twice in a column, from two rows of a source, is shown once
            same = [v for v in current.values.setdefault(column, [])
                    if v.source == entry.source and v.value == entry.value]
            if not same:
                current.values[column].append(entry)
        columns.sort(key=lambda name: (name != EXPERIMENT, name.lower()))
        return table, columns

    def references(self, keys: Sequence[str]) -> List[Reference]:
        """!
        @brief Papers by their keys.
        @param keys The keys.
        @return The papers that the database has, in the order of the keys.
        """
        found: List[Reference] = []
        for key in keys:
            rows = self._rows("select ref, author, title, journal, volume, pages, year, doi "
                              "from reference where ref = ? limit 1", [key])
            if rows:
                row = rows[0]
                found.append(Reference(
                    key=row["ref"], author=row["author"] or "", title=row["title"] or "",
                    journal=row["journal"] or "", volume=row["volume"] or "",
                    pages=row["pages"] or "", year=row["year"] or "", doi=row["doi"] or ""))
        return found

    # ---- counts and what there is -------------------------------------------

    def property_types(self) -> List[PropertyType]:
        """!
        @brief The properties of which the website has values, with the
        number of values by phase.
        @return The properties, by their number in the database. Counted
        once: the database changes with a new file only.
        """
        if "types" not in self._cache:
            counts: Dict[int, Dict[str, int]] = {}
            names = {number: phase for phase, number in self._phases.items()}
            for row in self._rows(
                    "select mp.propid, mp.phaseid, count(*) as n from molproperty as mp "
                    "join datasource as ds on ds.srcid = mp.srcid where ds.website = 1 "
                    "and typeof(mp.value) in ('real', 'integer') "
                    "group by mp.propid, mp.phaseid"):
                phase = names.get(row["phaseid"])
                if phase in PHASES:
                    counts.setdefault(row["propid"], {})[phase] = row["n"]
            self._cache["types"] = [
                PropertyType(propid=row["propid"], name=row["longprop"] or row["prop"] or "",
                             abbreviation=row["abbrv_html"] or "", unit=row["unit_html"] or "",
                             unit_text=row["unit_text"] or "", wikipedia=row["wikipedia"] or "",
                             counts=counts[row["propid"]],
                             digits=row["ndigits"] if isinstance(row["ndigits"], int) else 2)
                for row in self._rows("select * from proptypes order by propid")
                if row["propid"] in counts]
        return self._cache["types"]

    def statistics(self) -> Dict[str, int]:
        """!
        @brief The size of what the website shows.
        @return The number of compounds, of values and of references.
        """
        if "statistics" not in self._cache:
            self._cache["statistics"] = {
                "compounds": self._rows("select count(*) from molecules where filename is not "
                                        "null and filename <> ''")[0][0],
                "values": sum(sum(p.counts.values()) for p in self.property_types()),
                "references": self._rows("select count(*) from reference")[0][0],
            }
        return self._cache["statistics"]

    def bounds(self, phase: str) -> Dict[int, Tuple[float, float]]:
        """!
        @brief The lowest and the highest measured value of each property in a phase.
        @param phase The phase.
        @return The two values by property, for the properties that have
        measured values.
        """
        key = "bounds " + phase
        if key not in self._cache:
            self._cache[key] = {
                row["propid"]: (row["low"], row["high"]) for row in self._rows(
                    "select mp.propid, min(mp.value) as low, max(mp.value) as high "
                    "from molproperty as mp join datasource as ds on ds.srcid = mp.srcid "
                    "where mp.phaseid = ? and ds.source = ? and ds.website = 1 "
                    "and typeof(mp.value) in ('real', 'integer') group by mp.propid",
                    [self.phase_id(phase), EXPERIMENT])}
        return self._cache[key]

    def classes(self) -> List[str]:
        """!
        @brief The classes of compounds that the website shows.
        @return The names, in the order of the alphabet.
        """
        if "classes" not in self._cache:
            self._cache["classes"] = [row["class"] for row in self._rows(
                "select class from classification where website = 1 order by class")]
        return self._cache["classes"]

    def sources(self, phase: str, propid: int) -> List[Source]:
        """!
        @brief Where the values of a property in a phase come from.
        @param phase  The phase.
        @param propid The property.
        @return The sources that the website shows, measured values first.
        """
        key = "sources %s %d" % (phase, propid)
        if key not in self._cache:
            rows = self._rows(
                "select distinct ds.srcid, ds.source, ds.reference from datasource as ds "
                "join molproperty as mp on mp.srcid = ds.srcid "
                "where mp.phaseid = ? and mp.propid = ? and ds.website = 1",
                [self.phase_id(phase), propid])
            found = [Source(srcid=row["srcid"], label=row["source"] + (
                " (%s)" % row["reference"] if row["reference"] else "")) for row in rows]
            found.sort(key=lambda s: (not s.label.startswith(EXPERIMENT), s.label.lower()))
            self._cache[key] = found
        return self._cache[key]

    # ---- the correlation, for the server only -------------------------------

    def pairs(self, phase_x: str, prop_x: int, source_x: int, phase_y: str, prop_y: int,
              source_y: int, temperatures: Tuple[float, float] = (0.0, 1.0e6),
              hide_noted: bool = False, chosen_class: str = "") -> Pairs:
        """!
        @brief The values of two properties, or of one property from two
        sources, of the compounds that have both at the same temperature.

        For the plot and the statistics of the correlation tool. These are
        many rows of the database: the compounds they belong to must not be
        sent to a visitor, except that of one point at a time.
        @param phase_x      The phase of the values on the horizontal axis.
        @param prop_x       Their property.
        @param source_x     Their source.
        @param phase_y      The phase of the values on the vertical axis.
        @param prop_y       Their property.
        @param source_y     Their source.
        @param temperatures The lowest and the highest temperature.
        @param hide_noted   Whether to leave out values with a note that they are wrong.
        @param chosen_class A class of compounds to tell apart, empty for none.
        @return The pairs, ordered by their values and not by compound.
        @throws DatabaseError for a property or a source that the website does not show.
        """
        for phase, propid, srcid in ((phase_x, prop_x, source_x), (phase_y, prop_y, source_y)):
            if srcid not in {s.srcid for s in self.sources(phase, propid)}:
                raise DatabaseError("There are no such values for the %s phase" % phase)
        low, high = temperatures
        if not (math.isfinite(low) and math.isfinite(high)):
            raise DatabaseError("A temperature must be a number")
        statement = (
            "select distinct a.molid, a.temperature, a.value as x, b.value as y "
            "from molproperty as a join molproperty as b on b.molid = a.molid "
            "and abs(a.temperature - b.temperature) < 0.01 "
            "join datasource as da on da.srcid = a.srcid "
            "join datasource as db on db.srcid = b.srcid "
            "where a.phaseid = ? and a.propid = ? and a.srcid = ? "
            "and b.phaseid = ? and b.propid = ? and b.srcid = ? "
            "and a.temperature between ? and ? "
            # Of measured values the one that the database prefers
            "and (da.source <> ? or a.preferred = 1) and (db.source <> ? or b.preferred = 1)")
        parameters: List[Any] = [self.phase_id(phase_x), prop_x, source_x,
                                 self.phase_id(phase_y), prop_y, source_y, low, high,
                                 EXPERIMENT, EXPERIMENT]
        if hide_noted:
            statement += " and a.mpnid = 0 and b.mpnid = 0"
        members = set()
        if chosen_class:
            classid = self._class_ids([chosen_class])[0]
            members = {row["molid"] for row in self._rows(
                "select molid from link_mol_class where classid = ?", [classid])}
        found = []
        for row in self._rows(statement, parameters):
            x, y = _number(row["x"]), _number(row["y"])
            if x is not None and y is not None:
                found.append((x, y, row["molid"], _number(row["temperature"]) or 0.0))
        found.sort()
        return Pairs(x=[f[0] for f in found], y=[f[1] for f in found],
                     chosen=[f[2] in members for f in found],
                     molid=[f[2] for f in found], temperature=[f[3] for f in found])

    def compound_of(self, molid: int) -> Optional[Compound]:
        """!
        @brief The compound of one point of a correlation.
        @param molid The number of the compound in the database.
        @return The compound, None if it has no page.
        """
        rows = self._rows(
            "select filename, html, iupac, formula, charge, weight, cas from molecules "
            "where molid = ? and filename is not null and filename <> ''", [molid])
        return self._compound(rows[0]) if rows else None
