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
@brief The server of the website.

Only what the website needs is here: the pages of the database, the text
pages, the points and the picture of the correlation tool, the structure of
a compound and the completion of the search box. The calculations, the uploads, the
clusters and the settings of the desktop program are another application
(act_gui.app) and cannot be reached through this one.

Every answer gets the security headers, and every address a limit on its
number of requests in a minute. The database is read through the module
database only, a few rows at a time. The correlation tool is the one place
where more leaves the server at once: the positions of the points of a
plot, without their compounds (see the module correlation).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, Response)
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__
from . import pages
from .content import Content, menu
from .correlation import Choice, Correlations
from .database import PHASES, Database, DatabaseError, NAME_PATTERN
from .limits import RateLimiter
from .markup import number, plain
from .settings import SiteSettings

## The directory of the package act_gui, with the style sheet and the scripts
PACKAGE_DIR = Path(__file__).resolve().parent.parent

## What a page may load: only files of the website itself. Forms go to the
## website itself.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "font-src 'self'; connect-src 'self'; worker-src 'self' blob:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

## The addresses of the website in PHP, which papers and other sites link
## to, and where they are now
OLD_ADDRESSES = {
    "index.php": "/", "moldb.php": "/compounds", "search.php": "/search",
    "correlation.php": "/correlation", "properties.php": "/properties", "ff.php": "/forcefields",
    "alexandria.php": "/about/alexandria", "news.php": "/about/news", "faq.php": "/about/faq",
    "links.php": "/about/links", "people.php": "/about/people",
    "sponsors.php": "/about/funding", "contact.php": "/about/contact",
}

ROBOTS = ("User-agent: *\nCrawl-delay: 10\nDisallow: /correlation\nDisallow: /search\n"
          "Disallow: /api/\n")


def _number(text: Optional[str]) -> Optional[float]:
    """!
    @brief A number that a visitor typed.
    @param text The text, with a point or a comma.
    @return The number, None for no text.
    @throws DatabaseError if it is no number.
    """
    if text is None or not text.strip():
        return None
    try:
        value = float(text.strip().replace(",", ".").replace("\u2212", "-"))
    except ValueError as exc:
        raise DatabaseError("'%s' is not a number" % text.strip()[:40]) from exc
    if value != value or value in (float("inf"), float("-inf")):
        raise DatabaseError("'%s' is not a number" % text.strip()[:40])
    return value


def _whole(text: Optional[str], default: int = 0) -> int:
    """!
    @brief A whole number from an address.
    @param text    The text.
    @param default The number for no text.
    @return The number.
    @throws DatabaseError if it is no whole number.
    """
    if text is None or text == "":
        return default
    if not text.isdigit() or len(text) > 9:
        raise DatabaseError("'%s' is not a number that can be used here" % text[:40])
    return int(text)


def create_site_app(settings: SiteSettings) -> FastAPI:
    """!
    @brief Make the application of the website.
    @param settings What is configured.
    @return The application.
    @throws DatabaseError if the database cannot be read.
    """
    for name, directory in settings.file_directories().items():
        if directory in settings.database.parents:
            raise DatabaseError("The database %s is in the directory %s, whose files visitors "
                                "can fetch. Move it out of there." % (settings.database.name, name))
    database = Database(settings.database)
    content = Content(settings.content_dir)
    correlations = Correlations(database)
    requests = RateLimiter(settings.requests_per_minute)
    plots = RateLimiter(settings.plots_per_minute)
    site = settings.name

    app = FastAPI(title=site, version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.settings = settings
    app.state.database = database
    app.state.requests = requests
    app.state.plots = plots
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=list(settings.hosts) + ["127.0.0.1", "localhost"])

    def address(request: Request) -> str:
        """!
        @brief Who asks.
        @param request The request.
        @return The address of the visitor: behind a reverse proxy the last
        one that the proxy added to X-Forwarded-For, which a visitor cannot set.
        """
        if settings.behind_proxy:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[-1].strip()
        return request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Response:
        """!
        @brief Hold every address to its number of requests and add the
        security headers to every answer.
        @param request   The request.
        @param call_next The rest of the application.
        @return The answer.
        """
        path = request.url.path
        if not path.startswith("/static/") and not requests.allow(address(request)):
            response: Response = PlainTextResponse(
                "Too many requests. Wait a minute.", status_code=429,
                headers={"Retry-After": "60"})
        elif (path.startswith("/correlation") and path != "/correlation/point"
              and not plots.allow(address(request))):
            # The compound of one point is a small request, like a page
            response = PlainTextResponse("Too many plots. Wait a minute.", status_code=429,
                                         headers={"Retry-After": "60"})
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def html(text: str, status: int = 200) -> HTMLResponse:
        """!
        @brief A page as an answer.
        @param text   The page.
        @param status The status of the answer.
        @return The answer.
        """
        return HTMLResponse(text, status_code=status)

    def missing(what: str = "This page does not exist.") -> HTMLResponse:
        """!
        @brief The answer for what is not there.
        @param what What to say.
        @return The page, with status 404.
        """
        return html(pages.message(site, "Not found", what), 404)

    @app.exception_handler(StarletteHTTPException)
    async def problem(_request: Request, exc: StarletteHTTPException) -> Response:
        """!
        @brief A page for an address that does not exist or cannot be used.
        @param _request The request.
        @param exc      What went wrong.
        @return The page.
        """
        if exc.status_code == 404:
            return missing()
        return html(pages.message(site, "Error %d" % exc.status_code,
                                  "The request could not be answered."), exc.status_code)

    @app.exception_handler(DatabaseError)
    async def unreadable(_request: Request, exc: DatabaseError) -> Response:
        """!
        @brief A page for a request that the database cannot answer.
        @param _request The request.
        @param exc      What went wrong.
        @return The page.
        """
        return html(pages.message(site, "This cannot be shown", str(exc)), 400)

    def cite(keys: Sequence[str]) -> str:
        """!
        @brief The list of the papers of a text page.
        @param keys The keys of the papers.
        @return The list as HTML.
        """
        return pages.reference_list(database.references(keys))

    get = {"methods": ["GET", "HEAD"]}

    @app.api_route("/", **get)
    def home() -> Response:
        """!
        @brief The home page.
        @return The page.
        """
        return html(pages.home(site, database.statistics(), database.property_types(),
                               content.news(3), content.page("introduction", cite)))

    @app.api_route("/robots.txt", **get)
    def robots() -> Response:
        """!
        @brief What programs that read the website should leave alone.
        @return The text.
        """
        return PlainTextResponse(ROBOTS)

    @app.api_route("/compounds", **get)
    def compounds(request: Request) -> Response:
        """!
        @brief The list of compounds, or a search in it.
        @param request The request, with q, formula, kind, phase, class, sort and page.
        @return The page.
        """
        asked = request.query_params
        chosen = {key: asked.get(key, "").strip()[:200]
                  for key in ("q", "formula", "kind", "phase", "class", "sort")}
        kinds = {"": None, "organic": True, "inorganic": False}
        try:
            if chosen["kind"] not in kinds:
                raise DatabaseError("There is no kind '%s'" % chosen["kind"])
            page = database.compounds(
                query=chosen["q"], formula=chosen["formula"], organic=kinds[chosen["kind"]],
                phase=chosen["phase"], classes=[chosen["class"]] if chosen["class"] else [],
                page=_whole(asked.get("page")), order=chosen["sort"])
        except DatabaseError as exc:
            return html(pages.compounds(site, None, chosen, database.classes(), str(exc)), 400)
        return html(pages.compounds(site, page, chosen, database.classes()))

    def structure_file(name: str) -> Optional[Path]:
        """!
        @brief The file with the structure of a compound.
        @param name The name of the compound, checked.
        @return The file, None if there is none.
        """
        for directory in settings.compounds_dirs:
            path = directory / (name + ".sdf")
            if path.is_file():
                return path
        return None

    def spectrum_file(name: str) -> Optional[Path]:
        """!
        @brief The picture of the simulated spectrum of a compound.
        @param name The name of the compound, checked.
        @return The file, None if there is none.
        """
        if settings.spectrum_dir is None:
            return None
        path = settings.spectrum_dir / (name + ".png")
        return path if path.is_file() else None

    @app.api_route("/compound/{name}", **get)
    def compound(name: str) -> Response:
        """!
        @brief The page of a compound.
        @param name The name of the compound in the address.
        @return The page.
        """
        details = database.compound(name)
        if details is None:
            return missing("There is no compound with this name.")
        return html(pages.compound(site, details, structure_file(name) is not None,
                                   spectrum_file(name) is not None))

    @app.api_route("/compound/{name}/structure", **get)
    def structure(name: str) -> Response:
        """!
        @brief The structure of a compound.
        @param name The name of the compound in the address.
        @return The sdf file.
        """
        path = structure_file(name) if NAME_PATTERN.match(name) else None
        if path is None or database.compound(name) is None:
            return missing("There is no structure of this compound.")
        return FileResponse(path, media_type="chemical/x-mdl-sdfile", filename=name + ".sdf",
                            content_disposition_type="inline")

    @app.api_route("/compound/{name}/spectrum", **get)
    def spectrum(name: str) -> Response:
        """!
        @brief The picture of the simulated spectrum of a compound.
        @param name The name of the compound in the address.
        @return The PNG file.
        """
        path = spectrum_file(name) if NAME_PATTERN.match(name) else None
        if path is None:
            return missing("There is no spectrum of this compound.")
        return FileResponse(path, media_type="image/png")

    @app.api_route("/api/suggest", **get)
    def suggest(q: str = "") -> Response:
        """!
        @brief A few compounds for the completion of the search box.
        @param q What the visitor typed so far.
        @return Names and addresses, at most database.SUGGESTIONS.
        """
        return JSONResponse([{"name": plain(c.html), "formula": c.formula,
                              "address": "/compound/" + quote(c.name)}
                             for c in database.suggest(q[:200])])

    @app.api_route("/search", **get)
    def search(request: Request) -> Response:
        """!
        @brief The search for compounds by measured values.
        @param request The request, with phase, min_N and max_N by property, class and page.
        @return The page.
        """
        asked = request.query_params
        phase = asked.get("phase", "liquid")
        if phase not in PHASES:
            return missing()
        bounds = database.bounds(phase)
        types = [kind for kind in database.property_types() if kind.propid in bounds]
        chosen = {key: asked.get(key, "").strip()[:40] for kind in types
                  for key in ("min_%d" % kind.propid, "max_%d" % kind.propid)}
        classes = [c for c in asked.getlist("class") if c][:20]
        page, error, status = None, "", 200
        if any(chosen.values()) or classes:
            try:
                ranges = {kind.propid: (_number(chosen["min_%d" % kind.propid]),
                                        _number(chosen["max_%d" % kind.propid]))
                          for kind in types}
                page = database.property_search(phase, ranges, classes, _whole(asked.get("page")))
            except DatabaseError as exc:
                error, status = str(exc), 400
        return html(pages.property_search(site, phase, types, bounds, chosen, classes,
                                          database.classes(), page, error), status)

    def correlation_choice(asked: Mapping[str, str]) -> Tuple[Choice, Dict[str, List[Any]]]:
        """!
        @brief What a visitor wants to plot, completed with what is usual.
        @param asked The parameters of the request.
        @return The choice, and the properties by phase and the sources of
        the two axes to choose from.
        @throws DatabaseError if there is nothing to plot or a parameter cannot be used.
        """
        by_phase = {phase: [k for k in database.property_types() if k.counts.get(phase)]
                    for phase in PHASES}
        by_phase = {phase: kinds for phase, kinds in by_phase.items() if kinds}
        if not by_phase:
            raise DatabaseError("The database has no values")
        axes = []
        listed: Dict[str, List[Any]] = {}
        for letter in ("x", "y"):
            phase = asked.get("p" + letter, "")
            if phase not in by_phase:
                phase = axes[0][0] if axes else ("gas" if "gas" in by_phase else list(by_phase)[0])
            kinds = by_phase[phase]
            known = {k.propid: k for k in kinds}
            prop = _whole(asked.get(letter), -1)
            if prop not in known:
                usual = [k.propid for k in kinds if k.name == "Enthalpy of formation"]
                prop = axes[0][1] if axes and axes[0][1] in known else (usual or [kinds[0].propid])[0]
            sources = database.sources(phase, prop)
            source = _whole(asked.get("s" + letter), -1)
            if source not in {s.srcid for s in sources}:
                # Measured values on the horizontal axis, something else on the vertical
                other = [s.srcid for s in sources if axes and s.srcid != axes[0][2]]
                source = (other or [sources[0].srcid])[0] if letter == "y" else sources[0].srcid
            axes.append((phase, prop, source))
            listed[letter] = sources
        tmin, tmax = _number(asked.get("tmin")), _number(asked.get("tmax"))
        chosen_class = asked.get("class", "")
        if chosen_class and chosen_class not in database.classes():
            raise DatabaseError("There is no class '%s'" % chosen_class[:40])
        choice = Choice(
            phase_x=axes[0][0], prop_x=axes[0][1], source_x=axes[0][2],
            phase_y=axes[1][0], prop_y=axes[1][1], source_y=axes[1][2],
            tmin=0.0 if tmin is None else tmin, tmax=10000.0 if tmax is None else tmax,
            log_x=asked.get("logx") == "1", log_y=asked.get("logy") == "1",
            residual=asked.get("residual") == "1", hide_noted=asked.get("hide") == "1",
            chosen_class=chosen_class)
        listed["types"] = by_phase  # type: ignore[assignment]
        return choice, listed

    def choice_query(choice: Choice) -> str:
        """!
        @brief A plot in an address.
        @param choice What is plotted.
        @return The part of an address after the question mark, with which
        the points, one point and the picture of the plot are asked for.
        """
        parameters: Dict[str, Any] = {
            "px": choice.phase_x, "x": choice.prop_x, "sx": choice.source_x,
            "py": choice.phase_y, "y": choice.prop_y, "sy": choice.source_y,
            "tmin": "%g" % choice.tmin, "tmax": "%g" % choice.tmax}
        for key, value in (("logx", choice.log_x), ("logy", choice.log_y),
                           ("residual", choice.residual), ("hide", choice.hide_noted)):
            if value:
                parameters[key] = "1"
        if choice.chosen_class:
            parameters["class"] = choice.chosen_class
        return urlencode(parameters)

    @app.api_route("/correlation", **get)
    def correlation(request: Request) -> Response:
        """!
        @brief The correlation tool.
        @param request The request, with what to plot.
        @return The page, with the statistics and the addresses of the points
        and of the picture.
        """
        try:
            choice, listed = correlation_choice(request.query_params)
        except DatabaseError as exc:
            return html(pages.correlation(site, None, {}, ([], []), [], None, "", str(exc)), 400)
        result, error, status = None, "", 200
        try:
            result, _ = correlations.values(choice)
        except DatabaseError as exc:
            error, status = str(exc), 400
        return html(pages.correlation(site, choice, listed["types"],  # type: ignore[arg-type]
                                      (listed["x"], listed["y"]), database.classes(), result,
                                      choice_query(choice), error), status)

    @app.api_route("/correlation/points", **get)
    def correlation_points(request: Request) -> Response:
        """!
        @brief Where the points of a correlation are, for the plot in the
        browser. Two numbers for each point: no compounds.
        @param request The request, with what to plot.
        @return The positions.
        """
        choice, _ = correlation_choice(request.query_params)
        return JSONResponse(correlations.points(choice),
                            headers={"Cache-Control": "private, max-age=600"})

    @app.api_route("/correlation/point", **get)
    def correlation_point(request: Request) -> Response:
        """!
        @brief The compound of one point of a correlation, which was clicked.
        @param request The request, with what is plotted and the number of the point.
        @return The name and the address of the compound and its two values.
        """
        choice, _ = correlation_choice(request.query_params)
        result, _ = correlations.values(choice)
        point = correlations.point(choice, _whole(request.query_params.get("i"), -1))
        if point is None:
            return JSONResponse({"detail": "There is no such point."}, status_code=404)
        compound = point.compound
        return JSONResponse(
            {"name": plain(compound.html) or compound.name, "formula": compound.formula,
             "address": "/compound/" + quote(compound.name),
             "x": number(point.x, result.digits[0]),
             "y": number(point.y, result.digits[1]),
             "temperature": "%g" % point.temperature},
            headers={"Cache-Control": "private, max-age=600"})

    @app.api_route("/correlation.png", **get)
    def correlation_picture(request: Request) -> Response:
        """!
        @brief The picture of a correlation, for a browser without
        JavaScript and to save.
        @param request The request, with what to plot and the screen mode.
        @return The PNG file.
        """
        choice, _ = correlation_choice(request.query_params)
        _, picture = correlations.make(choice, request.query_params.get("theme", "light"))
        return Response(picture, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=600"})

    @app.api_route("/properties", **get)
    def properties() -> Response:
        """!
        @brief The properties of which the database has values.
        @return The page.
        """
        return html(pages.properties(site, database.property_types()))

    @app.api_route("/forcefields", **get)
    def forcefields() -> Response:
        """!
        @brief The force field files that can be fetched.
        @return The text page forcefields.
        """
        page = content.page("forcefields", cite)
        if page is None:
            return missing("There are no force field files here.")
        return html(pages.text(site, page, active="/forcefields"))

    @app.api_route("/about", **get)
    def about() -> Response:
        """!
        @brief The list of the text pages.
        @return The page.
        """
        return html(pages.about(site, menu(content)))

    @app.api_route("/about/{name}", **get)
    def about_page(name: str) -> Response:
        """!
        @brief A text page.
        @param name The name of the page.
        @return The page.
        """
        if name == "news":
            news = content.news()
            if news:
                return html(pages.shell(site, "News", pages.card(
                    "<h1>News</h1>", '<div class="prose">%s</div>' % news), active="/about"))
        page = content.page(name, cite)
        if page is None:
            return missing()
        return html(pages.text(site, page))

    @app.api_route("/molecule.php", **get)
    def old_compound(filename: str = "") -> Response:
        """!
        @brief The address of a compound in the website in PHP.
        @param filename The name of the file of the compound, with or without .sdf.
        @return A redirect to the page of the compound.
        """
        name = filename[:-4] if filename.lower().endswith(".sdf") else filename
        if not NAME_PATTERN.match(name):
            return RedirectResponse("/compounds", status_code=301)
        return RedirectResponse("/compound/" + quote(name), status_code=301)

    @app.api_route("/{page}.php", **get)
    def old_page(page: str) -> Response:
        """!
        @brief An address of the website in PHP.
        @param page The name of the page.
        @return A redirect to where the page is now.
        """
        target = OLD_ADDRESSES.get(page + ".php")
        if target is None:
            return missing()
        return RedirectResponse(target, status_code=301)

    for name, directory in settings.file_directories().items():
        app.mount("/" + name, StaticFiles(directory=directory), name="files-" + name)
    static_dir = PACKAGE_DIR / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")
    return app
