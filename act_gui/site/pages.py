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
@brief The pages of the website, written on the server.

Each page has an address of its own and is complete without JavaScript, so
that it can be linked to from a paper, read by a search engine and printed.
The script of the site adds the completion of the search box, the tabs of
a compound, the viewer of its structure, the plot of the correlation tool
that can be zoomed and clicked, and the screen mode.

The style sheet of ACT-GUI gives the look. The pages have no styles and no
scripts of their own in them: the content security policy forbids both.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote, urlencode

from .content import TextPage
from .correlation import Choice, Result, Summary
from .database import (CONSTRAINTS, PAGE_SIZE, PHASES, Details, Page, PropertyRow,
                       PropertyType, Reference, Source, Value)
from .markup import esc, formula, number, plain, safe_html

## The pages of the top bar: address and name
NAVIGATION = (("/compounds", "Compounds"), ("/search", "Property search"),
              ("/correlation", "Correlation"), ("/properties", "Properties"),
              ("/forcefields", "Force fields"), ("/about", "About"))
## The letter that marks a simulation with constraints in a table, by the word for it
_MARKS = {word: letter for (_, word), letter in zip(CONSTRAINTS, "fha")}
## The most properties in a chart of the home page
CHART_ROWS = 8


def shell(site: str, title: str, body: str, active: str = "", description: str = "",
          query: str = "") -> str:
    """!
    @brief A complete page.
    @param site        The name of the website.
    @param title       The title of the page, empty for the home page.
    @param body        What is in the page.
    @param active      The address of the page of the top bar that this page belongs to.
    @param description A sentence for search engines.
    @param query       What is in the search box.
    @return The HTML document.
    """
    links = "".join('<a href="%s"%s>%s</a>' % (
        address, ' aria-current="page"' if address == active else "", esc(name))
        for address, name in NAVIGATION)
    meta = '<meta name="description" content="%s">' % esc(description) if description else ""
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>%s</title>%s"
        '<link rel="icon" href="/static/favicon.ico">'
        '<link rel="stylesheet" href="/static/css/app.css">'
        '<link rel="stylesheet" href="/static/css/site.css">'
        '<script src="/static/js/site-theme.js"></script>'
        '<script type="module" src="/static/js/site.js"></script></head>'
        '<body><div class="wrap"><header class="top site-top">'
        '<a class="brand" href="/"><img class="mark" src="/static/img/act-logo.png" alt="">'
        "<b>%s</b></a>"
        '<nav class="site-nav" aria-label="Pages">%s</nav>'
        '<div class="site-tools"><form class="site-search" action="/compounds" method="get" role="search">'
        '<input type="text" name="q" id="quick" value="%s" placeholder="Name, CAS number" '
        'aria-label="Search for a compound" autocomplete="off" maxlength="100">'
        '<button class="btn small" type="submit">Search</button>'
        '<ul class="suggest" id="suggest" hidden></ul></form>'
        '<button class="btn small themebtn" id="theme" type="button" hidden>Dark</button></div>'
        '</header><main class="view">%s</main>'
        '<footer class="site-foot muted">%s · made with the '
        '<a href="https://github.com/AlexandriaChemistry/ACT">Alexandria Chemistry Toolkit</a>'
        "</footer></div></body></html>"
        % (esc(title + " · " + site if title else site), meta, esc(site), links, esc(query),
           body, esc(site)))


def card(head: str, body: str, classes: str = "") -> str:
    """!
    @brief A card with a heading.
    @param head    The heading as HTML, empty for none.
    @param body    What is in the card.
    @param classes More classes for the card.
    @return The HTML.
    """
    top = '<div class="head">%s</div>' % head if head else ""
    return '<section class="card %s">%s<div class="body">%s</div></section>' % (classes, top, body)


def weight(value: Optional[float]) -> str:
    """!
    @brief A molecular weight.
    @param value The weight in g/mol, None if it is not known.
    @return The text.
    """
    return number(value, 2) if value is not None else ""


def compound_rows(compounds: Sequence) -> str:
    """!
    @brief The rows of a table of compounds.
    @param compounds The compounds of a page.
    @return The rows as HTML.
    """
    return "".join(
        '<tr><td><a href="/compound/%s">%s</a></td><td>%s</td><td class="n">%s</td><td>%s</td></tr>'
        % (quote(c.name), safe_html(c.html), formula(c.formula, c.charge), weight(c.weight),
           esc(c.cas)) for c in compounds)


def paging(page: Page, address: str, parameters: Mapping[str, object]) -> str:
    """!
    @brief The links to the page before and after a page of a list.
    @param page       The page.
    @param address    The address of the list.
    @param parameters What was asked for, without the number of the page.
    @return The HTML.
    """
    def link(number_: int, text: str) -> str:
        chosen = {k: v for k, v in parameters.items() if v not in ("", None)}
        if number_:
            chosen["page"] = number_
        return '<a class="btn small" href="%s%s">%s</a>' % (
            address, esc("?" + urlencode(chosen, doseq=True)) if chosen else "", text)

    first = page.number * PAGE_SIZE + 1
    last = page.number * PAGE_SIZE + len(page.compounds)
    shown = "%d to %d of %d" % (first, last, page.total) if page.compounds else "None"
    return ('<div class="row paging"><span class="muted">%s</span><span class="spacer"></span>%s%s</div>'
            % (shown, link(page.number - 1, "Previous") if page.number > 0 else "",
               link(page.number + 1, "Next") if page.more else ""))


def compound_table(page: Page, address: str, parameters: Mapping[str, object],
                   empty: str = "No compounds were found.") -> str:
    """!
    @brief One page of a list of compounds, with the links to the others.
    @param page       The page.
    @param address    The address of the list.
    @param parameters What was asked for, without the number of the page.
    @param empty      What to say if there are none.
    @return The HTML.
    """
    if not page.compounds:
        return '<p class="muted">%s</p>' % esc(empty)
    return ('<div class="xscroll"><table class="data"><thead><tr><th>Name</th><th>Formula</th>'
            '<th class="n">Weight (g/mol)</th><th>CAS number</th></tr></thead><tbody>%s</tbody>'
            "</table></div>%s" % (compound_rows(page.compounds), paging(page, address, parameters)))


def options(choices: Iterable[Tuple[object, str]], chosen: object) -> str:
    """!
    @brief The choices of a selection.
    @param choices Value and text of each.
    @param chosen  The value that is chosen.
    @return The options as HTML.
    """
    return "".join('<option value="%s"%s>%s</option>' % (
        esc(value), " selected" if str(value) == str(chosen) else "", esc(text))
        for value, text in choices)


# ---- home -------------------------------------------------------------------

def bar_chart(types: Sequence[PropertyType], phase: str) -> str:
    """!
    @brief The number of values of the properties of a phase, as bars.
    @param types The properties.
    @param phase The phase.
    @return A card with a table: property, bar and number. The numbers are
    in the table, so the bars need no axis.
    """
    counted = sorted(((p.counts.get(phase, 0), p.name) for p in types if p.counts.get(phase)),
                     reverse=True)
    if not counted:
        return ""
    largest = counted[0][0]
    rows = "".join(
        '<tr><td>%s</td><td class="barcell"><svg viewBox="0 0 100 10" preserveAspectRatio="none" '
        'role="img" aria-hidden="true"><rect width="%.2f" height="10"><title>%s: %d values</title>'
        '</rect></svg></td><td class="n">%s</td></tr>'
        % (esc(name), 100.0 * count / largest, esc(name), count, "{:,}".format(count))
        for count, name in counted[:CHART_ROWS])
    more = len(counted) - CHART_ROWS
    note = ('<p class="muted fine"><a href="/properties">%d more %s</a></p>'
            % (more, "property" if more == 1 else "properties")) if more > 0 else ""
    total = sum(count for count, _ in counted)
    head = "<h2>%s</h2><span class=\"spacer\"></span><span class=\"muted\">%s values</span>" % (
        esc(phase.capitalize()), "{:,}".format(total))
    return card(head, '<table class="data bars"><tbody>%s</tbody></table>%s' % (rows, note))


def home(site: str, statistics: Mapping[str, int], types: Sequence[PropertyType],
         news: str, introduction: Optional[TextPage] = None) -> str:
    """!
    @brief The home page: the search box, the size of the database, what
    the website is and the news.
    @param site         The name of the website.
    @param statistics   The number of compounds, values and references.
    @param types        The properties with their counts.
    @param news         The latest news as HTML, empty for none.
    @param introduction The text page that says what the website is, None for none.
    @return The page.
    """
    hero = (
        '<section class="hero"><h1>%s</h1>'
        '<p class="muted">Measured and computed properties of molecules in the gas phase and '
        "the liquid, with the structures and the references.</p>"
        '<form class="hero-search" action="/compounds" method="get" role="search">'
        '<input type="text" name="q" placeholder="Name or CAS number of a compound" '
        'aria-label="Search for a compound" maxlength="100" autofocus>'
        '<button class="btn primary" type="submit">Search</button></form>'
        '<div class="chips"><span class="chip"><b>%s</b> compounds</span>'
        '<span class="chip"><b>%s</b> values</span><span class="chip"><b>%s</b> references</span>'
        "</div></section>"
        % (esc(site), "{:,}".format(statistics.get("compounds", 0)),
           "{:,}".format(statistics.get("values", 0)),
           "{:,}".format(statistics.get("references", 0))))
    charts = "".join(bar_chart(types, phase) for phase in PHASES)
    body = hero + '<div class="cols3">%s</div>' % charts
    if introduction is not None:
        body += card("<h2>%s</h2>" % esc(introduction.title),
                     '<div class="prose">%s</div>' % introduction.html)
    if news:
        body += card('<h2>News</h2><span class="spacer"></span><a href="/about/news">All news</a>',
                     '<div class="prose">%s</div>' % news)
    return shell(site, "", body, description="Measured and computed properties of molecules: "
                 "thermochemistry in the gas phase, properties of liquids, force field files.")


# ---- the list of compounds --------------------------------------------------

def compounds(site: str, page: Optional[Page], chosen: Mapping[str, str],
              classes: Sequence[str], error: str = "") -> str:
    """!
    @brief The list of compounds with its search.
    @param site    The name of the website.
    @param page    One page of the list, None if the search could not be done.
    @param chosen  What was asked for: q, formula, kind, phase, class, sort.
    @param classes The classes of compounds to choose from.
    @param error   Why the search could not be done.
    @return The page.
    """
    form = (
        '<form class="bar" action="/compounds" method="get">'
        '<div class="field grow"><label for="f-q">Name, CAS number or ChemSpider number</label>'
        '<input type="text" id="f-q" name="q" value="%s" maxlength="100"></div>'
        '<div class="field"><label for="f-formula">Formula</label>'
        '<input type="text" id="f-formula" name="formula" value="%s" maxlength="100" class="mono"></div>'
        '<div class="field"><label for="f-kind">Kind</label><select id="f-kind" name="kind">%s</select></div>'
        '<div class="field"><label for="f-phase">With values for</label>'
        '<select id="f-phase" name="phase">%s</select></div>'
        '<div class="field"><label for="f-class">Class</label><select id="f-class" name="class">%s</select></div>'
        '<div class="field"><label for="f-sort">Order</label><select id="f-sort" name="sort">%s</select></div>'
        '<button class="btn primary" type="submit">Search</button></form>'
        % (esc(chosen.get("q", "")), esc(chosen.get("formula", "")),
           options((("", "Organic and inorganic"), ("organic", "Organic"),
                    ("inorganic", "Inorganic")), chosen.get("kind", "")),
           options([("", "Any phase")] + [(p, "The %s phase" % p) for p in PHASES],
                   chosen.get("phase", "")),
           options([("", "Any class")] + [(c, c.replace("_", " ")) for c in classes],
                   chosen.get("class", "")),
           options((("", "As in the database"), ("name", "Name"), ("formula", "Formula"),
                    ("weight", "Weight"), ("cas", "CAS number")), chosen.get("sort", ""))))
    if error or page is None:
        result = '<p class="alert" role="alert">%s</p>' % esc(error or "The search could not be done.")
    else:
        result = compound_table(page, "/compounds", chosen)
    body = card("<h2>Compounds</h2>", form + '<div class="pad">%s</div>' % result, "flush")
    return shell(site, "Compounds", body, active="/compounds", query=chosen.get("q", ""),
                 description="The compounds of the database, by name, formula, class and phase.")


# ---- one compound -----------------------------------------------------------

def reference_list(references: Sequence[Reference]) -> str:
    """!
    @brief A numbered list of papers.
    @param references The papers.
    @return The list as HTML; the items can be linked to as ref-1, ref-2.
    """
    items = []
    for index, ref in enumerate(references, 1):
        text = "%s <i>%s</i>, %s" % (esc(ref.author), esc(ref.title), esc(ref.journal))
        if ref.volume:
            text += " <b>%s</b>, %s" % (esc(ref.volume), esc(ref.pages))
        text += " (%s)." % esc(ref.year)
        if ref.doi:
            text += ' <a href="https://doi.org/%s" rel="noopener">DOI</a>' % esc(quote(ref.doi, safe="/"))
        items.append('<li id="ref-%d">%s</li>' % (index, text))
    return '<ol class="refs">%s</ol>' % "".join(items) if items else ""


def _value(value: Value, digits: int, numbers: Mapping[str, int]) -> str:
    """!
    @brief One value in a table of properties.
    @param value   The value.
    @param digits  The number of decimals of its property.
    @param numbers The numbers of the references by key.
    @return The HTML: the value, its error, a mark for constraints and the references.
    """
    text = number(value.value, digits)
    if abs(value.error) >= 0.5 * 10 ** -digits:
        text += " ± " + number(abs(value.error), digits)
    if value.note:
        text = '<span class="noted" title="%s">%s</span>' % (esc(value.note), text)
    if value.constraint:
        text += '<span class="mark-c" title="%s: %s">%s</span>' % (
            esc(value.source), esc(value.constraint), _MARKS[value.constraint])
    cites = ",".join('<a href="#ref-%d">%d</a>' % (numbers[key], numbers[key])
                     for key in value.references if key in numbers)
    if cites:
        text += "<sup>%s</sup>" % cites
    return '<span class="val">%s</span>' % text


def property_table(rows: Sequence[PropertyRow], columns: Sequence[str],
                   numbers: Mapping[str, int]) -> str:
    """!
    @brief The table of the properties of a compound in one phase.
    @param rows    The rows, by property and temperature.
    @param columns The sources.
    @param numbers The numbers of the references by key.
    @return The HTML.
    """
    head = "".join('<th class="n">%s</th>' % esc(name) for name in columns)
    body = []
    marked = False
    previous = None
    for row in rows:
        cells = []
        for name in columns:
            values = row.values.get(name, [])
            marked = marked or any(v.constraint for v in values)
            cells.append('<td class="n">%s</td>' % "".join(_value(v, row.digits, numbers) for v in values))
        # The name of a property once, for all its temperatures
        first = row.name != previous
        previous = row.name
        body.append(
            '<tr%s><th scope="row" title="%s">%s</th><td>%s</td><td class="n">%s</td>%s</tr>'
            % (' class="first"' if first else "", esc(row.name),
               '%s <span class="muted">%s</span>' % (esc(row.name), safe_html(row.abbreviation))
               if first else "", safe_html(row.unit) if first else "",
               number(row.temperature, 2), "".join(cells)))
    legend = ""
    if marked:
        legend = '<p class="muted fine">Simulations: %s.</p>' % ", ".join(
            '<span class="mark-c">%s</span> %s' % (_MARKS[word], esc(word)) for _, word in CONSTRAINTS)
    return ('<div class="xscroll tall"><table class="data props"><thead><tr><th>Property</th>'
            '<th>Unit</th><th class="n">T (K)</th>%s</tr></thead><tbody>%s</tbody></table></div>%s'
            % (head, "".join(body), legend))


def compound(site: str, details: Details, structure: bool, spectrum: bool) -> str:
    """!
    @brief The page of a compound: what it is, its structure, its properties
    by phase and the references.
    @param site      The name of the website.
    @param details   The compound.
    @param structure Whether there is a file with its structure.
    @param spectrum  Whether there is a picture of its simulated spectrum.
    @return The page.
    """
    name = quote(details.name)
    facts: List[Tuple[str, str]] = [("Formula", formula(details.formula, details.charge))]
    if details.weight is not None:
        facts.append(("Molecular weight", weight(details.weight) + " g/mol"))
    if details.cas:
        facts.append(("CAS number", '<a href="https://commonchemistry.cas.org/detail?cas_rn=%s" '
                      'rel="noopener">%s</a>' % (esc(quote(details.cas)), esc(details.cas))))
    if details.pubchem:
        facts.append(("PubChem", '<a href="https://pubchem.ncbi.nlm.nih.gov/compound/%s" '
                      'rel="noopener">%s</a>' % (esc(quote(details.pubchem)), esc(details.pubchem))))
    if details.chemspider:
        facts.append(("ChemSpider", '<a href="https://www.chemspider.com/Chemical-Structure.%s.html" '
                      'rel="noopener">%s</a>' % (esc(quote(details.chemspider)), esc(details.chemspider))))
    if details.charge:
        facts.append(("Charge", number(details.charge, 0)))
    if details.multiplicity is not None:
        facts.append(("Multiplicity", esc(details.multiplicity)))
    if details.point_group:
        facts.append(("Point group", safe_html(details.point_group)))
    if details.symmetry_number is not None:
        facts.append(("Symmetry number", esc(details.symmetry_number)))
    if details.rotatable_bonds is not None:
        facts.append(("Rotatable bonds", esc(details.rotatable_bonds)))
    if details.inchi:
        facts.append(("InChI", '<span class="mono wrapany">%s</span>' % esc(details.inchi)))
    if details.inchikey:
        facts.append(("InChIKey", '<span class="mono">%s</span>' % esc(details.inchikey)))
    if details.synonyms:
        facts.append(("Synonyms", esc(", ".join(details.synonyms))))
    if details.classes:
        facts.append(("Classes", '<span class="chips">%s</span>' % "".join(
            '<a class="chip" href="/compounds?class=%s">%s</a>' % (
                esc(quote(c)), esc(c.replace("_", " "))) for c in details.classes)))
    listed = "".join("<dt>%s</dt><dd>%s</dd>" % (esc(k), v) for k, v in facts)
    viewer = ""
    if structure:
        viewer = (
            '<div class="structure"><div class="stage" id="viewer" data-structure="/compound/%s/structure">'
            '<div class="gl" id="gl"></div><div class="hint">Drag to rotate · scroll to zoom</div></div>'
            '<p class="fine"><a href="/compound/%s/structure" download="%s.sdf">Download the structure '
            "(sdf)</a></p></div>" % (name, name, esc(details.name)))
    summary = card("<h1>%s</h1>" % safe_html(details.html),
                   '<div class="summary">%s<dl class="facts">%s</dl></div>' % (viewer, listed))

    numbers: Dict[str, int] = {ref.key: i for i, ref in enumerate(details.references, 1)}
    tabs, panels = [], []
    for phase in PHASES:
        if phase in details.properties:
            tabs.append((phase, phase.capitalize()))
            panels.append('<section class="tabpanel" id="%s"><h2>%s properties</h2>%s</section>' % (
                phase, phase.capitalize(),
                property_table(details.properties[phase], details.columns[phase], numbers)))
    if spectrum:
        tabs.append(("spectrum", "Spectrum"))
        panels.append(
            '<section class="tabpanel" id="spectrum"><h2>Simulated infrared spectrum</h2>'
            '<img class="spectrum" src="/compound/%s/spectrum" alt="Simulated infrared spectrum of %s" '
            'loading="lazy"></section>' % (name, esc(plain(details.html))))
    if details.references:
        tabs.append(("references", "References"))
        panels.append('<section class="tabpanel" id="references"><h2>References</h2>%s</section>'
                      % reference_list(details.references))
    if not panels:
        panels.append('<p class="muted">The database has no values of properties of this compound.</p>')
    links = "".join('<a href="#%s" role="tab" data-tab="%s">%s</a>' % (ident, ident, esc(text))
                    for ident, text in tabs)
    data = ('<section class="card"><nav class="tabs sub sub-pad ctabs" id="ctabs" '
            'aria-label="What is known about the compound">%s</nav><div class="body">%s</div></section>'
            % (links, "".join(panels)))
    title = plain(details.html)
    return shell(site, title, summary + data, active="/compounds",
                 description="%s (%s): properties in the gas phase and the liquid, measured and "
                 "computed, with references." % (title, details.formula))


# ---- the search by properties -----------------------------------------------

def property_search(site: str, phase: str, types: Sequence[PropertyType],
                    bounds: Mapping[int, Tuple[float, float]], chosen: Mapping[str, str],
                    chosen_classes: Sequence[str], classes: Sequence[str],
                    page: Optional[Page], error: str = "") -> str:
    """!
    @brief The search for compounds with measured values in given ranges.
    @param site           The name of the website.
    @param phase          The phase that is searched in.
    @param types          The properties with measured values in that phase.
    @param bounds         The lowest and the highest measured value by property.
    @param chosen         What was asked for: min_N and max_N by property.
    @param chosen_classes The classes that were asked for.
    @param classes        The classes to choose from.
    @param page           One page of the result, None before a search.
    @param error          Why the search could not be done.
    @return The page.
    """
    phases = "".join('<a href="/search?phase=%s" role="tab"%s>%s</a>' % (
        p, ' aria-selected="true"' if p == phase else "", p.capitalize())
        for p in PHASES if p != "solid")
    rows = []
    for kind in types:
        low, high = bounds.get(kind.propid, (None, None))
        span = ("%s to %s" % (number(low, 2), number(high, 2))) if low is not None else ""
        rows.append(
            '<tr><th scope="row">%s</th><td>%s</td>'
            '<td><input type="text" inputmode="decimal" name="min_%d" value="%s" '
            'aria-label="Lowest %s" class="mono bound"></td>'
            '<td><input type="text" inputmode="decimal" name="max_%d" value="%s" '
            'aria-label="Highest %s" class="mono bound"></td><td class="n muted">%s</td></tr>'
            % (esc(kind.name), safe_html(kind.unit), kind.propid,
               esc(chosen.get("min_%d" % kind.propid, "")), esc(kind.name), kind.propid,
               esc(chosen.get("max_%d" % kind.propid, "")), esc(kind.name), span))
    boxes = "".join(
        '<label class="check"><input type="checkbox" name="class" value="%s"%s> %s</label>'
        % (esc(c), " checked" if c in chosen_classes else "", esc(c.replace("_", " ")))
        for c in classes)
    form = (
        '<form action="/search" method="get"><input type="hidden" name="phase" value="%s">'
        '<div class="xscroll"><table class="data ranges"><thead><tr><th>Property</th><th>Unit</th>'
        '<th>Lowest</th><th>Highest</th><th class="n">Measured values span</th></tr></thead>'
        "<tbody>%s</tbody></table></div>"
        '<fieldset class="classes"><legend class="lab">Only compounds of all of these classes</legend>'
        '%s</fieldset><div class="row"><button class="btn primary" type="submit">Search</button>'
        '<span class="muted fine">A compound must have a measured value in each range that is '
        "given.</span></div></form>" % (esc(phase), "".join(rows), boxes))
    result = ""
    if error:
        result = '<p class="alert" role="alert">%s</p>' % esc(error)
    elif page is not None:
        parameters: Dict[str, object] = {"phase": phase}
        parameters.update({k: v for k, v in chosen.items() if v})
        if chosen_classes:
            parameters["class"] = list(chosen_classes)
        result = "<h2 id=\"result\">Compounds</h2>" + compound_table(
            page, "/search", parameters, "No compounds have measured values in these ranges.")
    body = ('<section class="card"><nav class="tabs sub sub-pad" aria-label="Phase">%s</nav>'
            '<div class="body">%s%s</div></section>' % (phases, form, result))
    return shell(site, "Property search", body, active="/search",
                 description="Search for compounds by the measured values of their properties.")


# ---- the correlation tool ---------------------------------------------------

def _summary_rows(name: str, summary: Summary, unit: str) -> str:
    """!
    @brief The statistics of a set of points as rows of a table.
    @param name    What the points are.
    @param summary The statistics.
    @param unit    The unit of the deviations.
    @return The rows.
    """
    def cell(value: Optional[float], digits: int) -> str:
        return number(value, digits) if value is not None else "–"
    return ('<tr><th scope="row">%s</th><td class="n">%d</td><td class="n">%s</td>'
            '<td class="n">%s</td><td class="n">%s</td><td>%s</td></tr>'
            % (esc(name), summary.points, cell(summary.pearson, 4), cell(summary.rmsd, 2),
               cell(summary.mean_error, 2), esc(unit)))


def correlation(site: str, choice: Optional[Choice], types: Mapping[str, Sequence[PropertyType]],
                sources: Tuple[Sequence[Source], Sequence[Source]], classes: Sequence[str],
                result: Optional[Result], query: str, error: str = "") -> str:
    """!
    @brief The correlation tool: what to plot, the plot and the statistics.

    The plot is drawn by the script, from the positions of the points, and
    can be zoomed and clicked. Without the script the page has the picture
    that the server draws.
    @param site    The name of the website.
    @param choice  What is plotted, None if nothing can be.
    @param types   The properties by phase.
    @param sources The sources for the horizontal and for the vertical axis.
    @param classes The classes to choose from.
    @param result  The statistics, None if there is no plot.
    @param query   The plot as the part of an address after the question mark.
    @param error   Why there is no plot.
    @return The page.
    """
    def axis(letter: str, title: str, phase: str, prop: int, source: int,
             listed: Sequence[Source], log: bool) -> str:
        return (
            '<fieldset class="axis"><legend>%s</legend>'
            '<div class="field"><label for="c-p%s">Phase</label>'
            '<select id="c-p%s" name="p%s" data-submit>%s</select></div>'
            '<div class="field grow"><label for="c-%s">Property</label>'
            '<select id="c-%s" name="%s" data-submit>%s</select></div>'
            '<div class="field grow"><label for="c-s%s">Source</label>'
            '<select id="c-s%s" name="s%s">%s</select></div>'
            '<label class="check"><input type="checkbox" name="log%s" value="1"%s> Logarithmic</label>'
            "</fieldset>"
            % (title, letter, letter, letter,
               options([(p, p.capitalize()) for p in PHASES if types.get(p)], phase),
               letter, letter, letter,
               options([(t.propid, t.name) for t in types.get(phase, [])], prop),
               letter, letter, letter, options([(s.srcid, s.label) for s in listed], source),
               letter, " checked" if log else ""))

    if choice is None:
        body = card("<h2>Correlation</h2>", '<p class="alert" role="alert">%s</p>'
                    % esc(error or "There is nothing to plot."))
        return shell(site, "Correlation", body, active="/correlation")
    form = (
        '<form class="corr-form" action="/correlation" method="get">%s%s'
        '<fieldset class="axis"><legend>Which values</legend>'
        '<div class="field"><label for="c-tmin">Temperature from (K)</label>'
        '<input type="text" inputmode="decimal" id="c-tmin" name="tmin" value="%s" class="mono bound"></div>'
        '<div class="field"><label for="c-tmax">to (K)</label>'
        '<input type="text" inputmode="decimal" id="c-tmax" name="tmax" value="%s" class="mono bound"></div>'
        '<div class="field grow"><label for="c-class">Tell apart the class</label>'
        '<select id="c-class" name="class">%s</select></div>'
        '<label class="check"><input type="checkbox" name="residual" value="1"%s> Plot the difference</label>'
        '<label class="check"><input type="checkbox" name="hide" value="1"%s> Hide known errors</label>'
        '</fieldset><div class="row"><button class="btn primary" type="submit">Plot</button></div></form>'
        % (axis("x", "Horizontal axis", choice.phase_x, choice.prop_x, choice.source_x,
                sources[0], choice.log_x),
           axis("y", "Vertical axis", choice.phase_y, choice.prop_y, choice.source_y,
                sources[1], choice.log_y),
           esc("%g" % choice.tmin), esc("%g" % choice.tmax),
           options([("", "None")] + [(c, c.replace("_", " ")) for c in classes],
                   choice.chosen_class),
           " checked" if choice.residual else "", " checked" if choice.hide_noted else ""))
    if error or result is None:
        shown = '<p class="alert" role="alert">%s</p>' % esc(error or "There is nothing to plot.")
    else:
        rows = _summary_rows("All compounds", result.everything, result.unit)
        if result.chosen is not None:
            rows += _summary_rows(choice.chosen_class.replace("_", " "), result.chosen, result.unit)
        label_x, label_y = (label.replace("\n", ", ") for label in (result.label_x, result.label_y))
        about = "%s against %s for %d compounds" % (label_y, label_x, result.everything.points)
        # On the vertical axis of the plot, and the line that the points are compared with
        plotted_y, line = label_y, "equal" if result.same and choice.log_x == choice.log_y else ""
        if choice.residual:
            plotted_y, line = "Difference with the horizontal axis%s, %s" % (
                " (%s)" % result.unit if result.unit else "", result.label_y.split("\n")[-1]), "zero"
        picture = "/correlation.png?" + query
        shown = (
            '<figure class="plotfig">'
            '<div class="plot" id="corrplot" data-points="%s" data-point="%s" data-label="%s" '
            'data-xlabel="%s" data-ylabel="%s" data-xname="%s" data-yname="%s" data-logx="%d" '
            'data-logy="%d" data-line="%s" data-all="%s" data-class="%s"></div>'
            '<noscript><img src="%s" width="720" height="540" alt="%s"></noscript></figure>'
            '<p class="muted fine" id="corr-hint" hidden>Zoom with the wheel, drag to move the plot, '
            "double-click to see all of it. Click a point to see which compound it is.</p>"
            '<div class="corr-point" id="corr-point" aria-live="polite" hidden></div>'
            '<div class="xscroll"><table class="data stats"><thead><tr><th>Compounds</th>'
            '<th class="n">Number</th><th class="n">Correlation coefficient</th>'
            '<th class="n">RMSD</th><th class="n">Mean deviation</th><th>Unit</th></tr></thead>'
            "<tbody>%s</tbody></table></div>"
            '<p class="muted fine">Each point is a compound that has both values at the same '
            "temperature. The deviations are those of the vertical from the horizontal axis and "
            "are given when both axes have the same property.</p>"
            '<div class="row"><a class="btn small" href="%s" download="correlation.png">'
            "Save the plot as a picture</a></div>"
            % (esc("/correlation/points?" + query), esc("/correlation/point?" + query), esc(about),
               esc(label_x), esc(plotted_y), esc(label_x), esc(label_y),
               choice.log_x, choice.log_y and not choice.residual, line,
               esc("Other compounds" if choice.chosen_class else ""),
               esc(choice.chosen_class.replace("_", " ")),
               esc(picture), esc(about), rows, esc(picture)))
    body = card("<h2>Correlation</h2>", '<div class="corr">%s<div class="corr-out">%s</div></div>'
                % (form, shown))
    return shell(site, "Correlation", body, active="/correlation",
                 description="Plot one property against another, or computed against measured "
                 "values, for all compounds of the database.")


# ---- the properties and the text pages --------------------------------------

def properties(site: str, types: Sequence[PropertyType]) -> str:
    """!
    @brief The properties of which the database has values.
    @param site  The name of the website.
    @param types The properties with their counts.
    @return The page.
    """
    rows = "".join(
        "<tr><th scope=\"row\">%s</th><td>%s</td><td>%s</td>%s</tr>"
        % (('<a href="%s" rel="noopener">%s</a>' % (esc(kind.wikipedia), esc(kind.name)))
           if kind.wikipedia.startswith("https://") else esc(kind.name),
           safe_html(kind.abbreviation), safe_html(kind.unit),
           "".join('<td class="n">%s</td>' % ("{:,}".format(kind.counts[p]) if kind.counts.get(p) else "")
                   for p in PHASES))
        for kind in sorted(types, key=lambda k: k.name.lower()))
    table = ('<div class="xscroll"><table class="data"><thead><tr><th>Property</th><th>Symbol</th>'
             "<th>Unit</th>%s</tr></thead><tbody>%s</tbody></table></div>"
             '<p class="muted fine">The number of values by phase, measured and computed together.</p>'
             % ("".join('<th class="n">%s</th>' % p.capitalize() for p in PHASES), rows))
    return shell(site, "Properties", card("<h2>Properties</h2>", table), active="/properties",
                 description="The properties in the database and the number of values of each.")


def text(site: str, page: TextPage, active: str = "/about") -> str:
    """!
    @brief A text page.
    @param site   The name of the website.
    @param page   The page.
    @param active The page of the top bar that it belongs to.
    @return The page.
    """
    return shell(site, page.title, card("<h1>%s</h1>" % esc(page.title),
                                        '<div class="prose">%s</div>' % page.html), active=active)


def about(site: str, menu: str) -> str:
    """!
    @brief The list of the text pages.
    @param site The name of the website.
    @param menu The links as HTML.
    @return The page.
    """
    body = '<ul class="aboutlist">%s</ul>' % menu if menu else '<p class="muted">There is no text yet.</p>'
    return shell(site, "About", card("<h1>About</h1>", body), active="/about")


def message(site: str, title: str, text_: str) -> str:
    """!
    @brief A page that says that something is not there or went wrong.
    @param site  The name of the website.
    @param title The title.
    @param text_ What to say.
    @return The page.
    """
    return shell(site, title, card("<h1>%s</h1>" % esc(title), '<p>%s</p><p><a href="/">To the '
                                   "home page</a></p>" % esc(text_)))
