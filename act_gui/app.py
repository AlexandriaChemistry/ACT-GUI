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
@brief The web application: the pages for the browser and the interface
(API) through which the pages start calculations and fetch results.

Rules that hold for every request:
- The interface under /api needs the token that was made when the server
  started. A browser gets it by opening the address with the token once.
  Requests that change something must send it in a header, which a page
  from another site cannot do.
- Requests must be addressed to one of the host names of the server, such
  that a page from another site cannot reach it under another name.
- Answers carry headers that keep the page from loading scripts or data
  from anywhere else.
"""
from __future__ import annotations

import dataclasses
import hmac
import functools
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, Mapping, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, cluster, cluster_api, evaluation, ffgen, openmm_package, plots, preferences
from . import dimerscan, esp, geometry, library, shells, training
from .cluster_queue import ClusterQueue
from .jobs import FINISHED, JobError, JobManager
from .settings import PACKAGE_DIR, Settings
from .tasks import (TASKS, Prepared, RequestError, Task, build_request, describe_task,
                    find_task, program_lacks)
from .uploads import UploadError, UploadStore

## The name of the cookie and of the header with the token
TOKEN_COOKIE = "act_token"
TOKEN_HEADER = "x-act-token"

## What the page may load: only what this server gives it
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
    "font-src 'self'; connect-src 'self'; worker-src 'self' blob:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

## The media types of the files of jobs that can be downloaded
_MEDIA_TYPES = {".pdb": "chemical/x-pdb", ".xvg": "text/plain", ".log": "text/plain",
                ".json": "application/json", ".gro": "text/plain", ".xml": "application/xml",
                ".csv": "text/csv"}


## The title and the label of the y-axis of series that are not what the
## header of their file says: the temperature is in the file with energies
_SERIES_LABELS = {"TEMPERATURE": ("Temperature", "Temperature (K)")}


def create_app(settings: Settings, run: Optional[Callable[..., Any]] = None,
               program_info: Optional[Callable[[], Any]] = None,
               plotter: Optional[Callable[..., Any]] = None,
               allowed_hosts: Optional[list] = None,
               arguments: Optional[Callable[..., Any]] = None) -> FastAPI:
    """!
    @brief Make the web application.
    @param settings      The settings.
    @param run           The function that runs a command, act.run() if None.
    @param program_info  The function that describes the commands,
    act.program_info() if None.
    @param plotter       The function that makes a PDF file of an xvg file,
    plots.make_pdf() if None.
    @param allowed_hosts The host names under which the server may be
    reached, the local machine if None.
    @param arguments     The function that makes the arguments of a command
    from its name, its options and the directory it runs in, and tells
    which files it writes: act.build_arguments() if None. Used for jobs on
    the cluster, which are not started by act.run().
    @return The application, to be served by uvicorn.
    """
    if run is None or program_info is None:
        import act  # pylint: disable=import-outside-toplevel
        run = run or act.run
        program_info = program_info or act.program_info

    if arguments is None:
        def arguments(command: str, options: Dict[str, Any], workdir: Path) -> Any:
            """!
            @brief The arguments of a command as act makes them.
            @param command The command.
            @param options The options.
            @param workdir The directory the command runs in.
            @return See act.build_arguments().
            """
            import act  # pylint: disable=import-outside-toplevel
            return act.build_arguments(act.program_info().find_command(command), options,
                                       workdir)

    # Without plotXVG the page does not offer to save plots
    can_plot = plotter is not None or plots.available()
    plotter = plotter or plots.make_pdf
    uploads = UploadStore(settings.uploads_dir, settings.max_upload_bytes,
                          limits={"molprop": settings.max_molprop_bytes})
    manager = JobManager(settings.jobs_dir, run, max_workers=settings.max_workers,
                         max_active=settings.max_active_jobs, timeout=settings.job_timeout,
                         max_progress=settings.max_progress_points)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """!
        @brief Stop the calculations when the server stops.
        @param _app The application.
        """
        yield
        manager.shutdown()

    app = FastAPI(title="ACT", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.jobs = manager
    app.state.uploads = uploads
    # The clusters for long jobs, from the file with the settings of the
    # user. A file that cannot be used does not stop the interface.
    try:
        app.state.clusters = cluster.load_all(settings.config_file)
        app.state.cluster_error = ""
    except cluster.ClusterError as exc:
        app.state.clusters = cluster.Clusters()
        app.state.cluster_error = str(exc)
    # The preferences of the user for the page, such as the screen mode. A
    # server for several users keeps none: the page keeps them in the browser.
    keeps_preferences = settings.mode == "desktop"
    app.state.preferences = (preferences.load(settings.config_file) if keeps_preferences
                             else dict(preferences.DEFAULTS))
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "testserver"])

    def token_ok(candidate: Optional[str]) -> bool:
        """!
        @brief Compare a token with that of the server, in constant time.
        @param candidate What the request sent.
        @return Whether it is the token.
        """
        return bool(candidate) and hmac.compare_digest(candidate.encode(),
                                                       settings.token.encode())

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Response:
        """!
        @brief Check the token of requests to the interface and add the
        security headers to every answer.
        @param request   The request.
        @param call_next The rest of the application.
        @return The answer.
        """
        path = request.url.path
        response: Response
        if path.startswith("/api/"):
            header = request.headers.get(TOKEN_HEADER)
            cookie = request.cookies.get(TOKEN_COOKIE)
            # Reading needs the token in the header or the cookie, changing
            # something needs the header: another site can make the browser
            # send a cookie, but it cannot read the token to put in a header.
            if request.method in ("GET", "HEAD"):
                allowed = token_ok(header) or token_ok(cookie)
            else:
                allowed = token_ok(header)
            if not allowed:
                response = JSONResponse({"detail": "Open the address that the program "
                                         "printed when it started, it has the key."},
                                        status_code=401)
            else:
                response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
        else:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def fail(status: int, message: str) -> HTTPException:
        """!
        @brief An answer that tells the user what is wrong.
        @param status  The HTTP status.
        @param message The message.
        @return The exception to raise.
        """
        return HTTPException(status_code=status, detail=message)

    @app.get("/")
    async def index(request: Request) -> Response:
        """!
        @brief The page. With the token in the address, remember it in a
        cookie and go to the address without it.
        @param request The request.
        @return The page or a redirect.
        """
        token = request.query_params.get("token")
        if token is not None:
            if not token_ok(token):
                raise fail(401, "This key is not valid. Use the address that the "
                           "program printed when it started.")
            response: Response = RedirectResponse("/", status_code=303)
            response.set_cookie(TOKEN_COOKIE, settings.token, httponly=True,
                                samesite="strict", path="/")
            return response
        # The page starts in the screen mode of the user, without first
        # showing itself in another one
        page = (PACKAGE_DIR / "static" / "index.html").read_text(encoding="utf-8")
        page = page.replace('<html lang="en">', '<html lang="en" data-theme="%s">'
                            % app.state.preferences["theme"], 1)
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        """!
        @brief The icon of the page, the logo of ACT, where browsers ask for it.
        @return The icon.
        """
        return FileResponse(PACKAGE_DIR / "static" / "favicon.ico",
                            media_type="image/vnd.microsoft.icon")

    @app.get("/api/session")
    async def session() -> Dict[str, Any]:
        """!
        @brief What the page needs to start: the token for requests that
        change something, and what the server offers.
        @return Token, version, mode, limits, the default force field, the
        installed force fields, whether plots can be saved as PDF files and
        the working directory of the user, empty if there is none.
        """
        return {
            "token": settings.token,
            "version": __version__,
            "mode": settings.mode,
            "default_forcefield": settings.default_forcefield_label,
            "has_default_forcefield": settings.default_forcefield is not None,
            "forcefields": [ff.describe() for ff in library.scan(settings.forcefield_dirs)],
            "max_upload_bytes": settings.max_upload_bytes,
            "max_smiles_length": settings.max_smiles_length,
            "max_molprop_bytes": settings.max_molprop_bytes,
            "limits": settings.limits,
            "pdf": can_plot,
            "observables": evaluation.describe(),
            "training": training.describe(),
            "max_processes": settings.max_processes,
            "cluster": settings.mode == "desktop",
            "work_dir": (str(settings.work_dir) if settings.mode == "desktop"
                         and settings.work_dir is not None else ""),
            "preferences": app.state.preferences,
            "keeps_preferences": keeps_preferences,
        }

    @app.get("/api/preferences")
    async def get_preferences() -> Dict[str, str]:
        """!
        @brief The preferences of the user for the page.
        @return The preferences, such as {"theme": "dark"}.
        """
        return app.state.preferences

    @app.put("/api/preferences")
    async def put_preferences(request: Request) -> Dict[str, str]:
        """!
        @brief Set the preferences of the user, and keep them in the file
        with the settings if there is one.
        @param request The request with the preferences as JSON.
        @return The preferences.
        """
        if not keeps_preferences:
            raise fail(404, "This server keeps no preferences of its users")
        try:
            chosen = preferences.parse(await request.json())
        except ValueError as exc:
            raise fail(400, str(exc)) from exc
        if settings.config_file is not None:
            try:
                preferences.save(settings.config_file, chosen)
            except cluster.ClusterError as exc:
                raise fail(500, str(exc)) from exc
        app.state.preferences = chosen
        return chosen

    def cluster_state() -> Dict[str, Any]:
        """!
        @brief The settings of the clusters, for the browser.
        @return Whether there is a cluster, the clusters with their name,
        whether each is the default and its settings, the name of the
        default and its settings ("cluster"), where they are kept and what
        was wrong with the file, if anything.
        """
        clusters = app.state.clusters
        current = clusters.get()
        return {"configured": current is not None,
                "clusters": clusters.describe(), "default": clusters.default,
                "cluster": None if current is None else dataclasses.asdict(current),
                # What is proposed for the settings that the user need not give
                "proposed": {key: value for key, value in dataclasses.asdict(
                    cluster.ClusterSettings("", "", "")).items()
                             if key not in cluster.REQUIRED},
                "load_kinds": list(cluster.LOAD_KINDS), "launchers": list(cluster.LAUNCHERS),
                "file": str(settings.config_file) if settings.config_file else "",
                "problem": app.state.cluster_error}

    def desktop_only() -> None:
        """!
        @brief Refuse a request that is for the interface of one user: on a
        server for several users nobody logs in elsewhere as somebody else.
        """
        if settings.mode != "desktop":
            raise fail(404, "This server sends no jobs to a cluster for its users")

    def keep_clusters(changed: cluster.Clusters) -> None:
        """!
        @brief Keep the clusters in the file with the settings of the user,
        and use them from now on.
        @param changed The clusters as they are to be.
        @throws HTTPException if the file cannot be written.
        """
        try:
            if settings.config_file is not None:
                cluster.save_all(settings.config_file, changed)
        except cluster.ClusterError as exc:
            raise fail(500, str(exc)) from exc
        app.state.clusters = changed
        app.state.cluster_error = ""

    def named(name: Optional[str]) -> str:
        """!
        @brief The name of a cluster that a request gives, or that of the default.
        @param name The name in the request, None or empty for the default.
        @return The name.
        @throws HTTPException if there is no such cluster.
        """
        clusters = app.state.clusters
        chosen = name or clusters.default
        if not chosen or chosen not in clusters.entries:
            raise fail(404 if name else 400, "There is no cluster %s" % name if name else
                       "Give the server, your user name and a working directory first")
        return chosen

    @app.get("/api/cluster")
    async def get_cluster() -> Dict[str, Any]:
        """!
        @brief The clusters on which long jobs run.
        @return See cluster_state().
        """
        desktop_only()
        return cluster_state()

    @app.put("/api/cluster")
    async def put_cluster(request: Request) -> Dict[str, Any]:
        """!
        @brief Add a cluster on which long jobs run, or change one, and keep
        the clusters in the file with the settings of the user.
        @param request The request, with a JSON object: the settings (server,
        user, workdir and the others of cluster.parse()), and optionally
        "name", the name of the cluster; "previous", the name it had, empty
        for a new cluster, and without it the cluster with the name is
        changed if there is one; and "default", true to make it the
        default. Without a name the default cluster is changed, or, if
        there is none, a cluster named after its server is added.
        @return See cluster_state().
        """
        desktop_only()
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise cluster.ClusterError("The settings of the cluster must be an object")
            body = dict(body)
            name, previous = body.pop("name", None), body.pop("previous", None)
            make_default = body.pop("default", False)
            if not isinstance(make_default, bool):
                raise cluster.ClusterError("Whether the cluster is the default is true or false")
            if previous is not None and not isinstance(previous, str):
                raise cluster.ClusterError("The name the cluster had is text")
            chosen = cluster.parse(body)
            current = app.state.clusters
            if name is None:
                previous = current.default if previous is None else previous
                name = previous or cluster.name_for(chosen)
            elif previous is None:
                checked = cluster.check_cluster_name(name)
                previous = checked if checked in current.entries else ""
            changed = cluster.Clusters(dict(current.entries), current.default)
            changed.put(name, chosen, previous=previous, make_default=make_default)
        except ValueError as exc:
            # Also what is no JSON
            raise fail(400, str(exc)) from exc
        keep_clusters(changed)
        return cluster_state()

    @app.delete("/api/cluster")
    async def delete_cluster(name: Optional[str] = None) -> Dict[str, Any]:
        """!
        @brief Forget a cluster, also in the file.
        @param name The name of the cluster, the default if None.
        @return See cluster_state().
        """
        desktop_only()
        current = app.state.clusters
        if name is None and not current.entries:
            # Nothing to forget, as before there were several clusters
            keep_clusters(cluster.Clusters())
            return cluster_state()
        chosen = named(name)
        changed = cluster.Clusters(dict(current.entries), current.default)
        changed.remove(chosen)
        keep_clusters(changed)
        return cluster_state()

    @app.post("/api/cluster/check")
    def check_cluster(name: Optional[str] = None) -> Dict[str, Any]:
        """!
        @brief Log in on a cluster once, with the ssh program of this
        machine, and see whether jobs can be sent. Not an async function,
        so that the server does other things while ssh waits.
        @param name The name of the cluster, the default if None.
        @return Whether it worked and a message for the user, see
        cluster.check().
        """
        desktop_only()
        current = app.state.clusters.get(named(name))
        return cluster.check(current, program=settings.ssh_program)

    @app.get("/api/generator")
    async def generator() -> Dict[str, Any]:
        """!
        @brief What a new force field can be made from.
        @return The atom types, the potentials, the charge models and the
        predefined virtual sites that can be chosen, see ffgen.describe().
        Only the functions for bonds, angles and dihedrals that the program
        has are offered.
        """
        try:
            gen_ff = program_info().commands.get("gen_ff")
        except Exception:  # pylint: disable=broad-except
            # Without the program the choices can still be shown
            gen_ff = None
        try:
            return ffgen.describe(ffgen.read_atom_types(), gen_ff)
        except (OSError, ffgen.GeneratorError) as exc:
            raise fail(500, "The atom types cannot be read: %s" % exc) from exc

    @app.get("/api/tasks")
    async def tasks() -> Dict[str, Any]:
        """!
        @brief The calculations that can be done, with their options.
        @return For each task its options with type, default and help text.
        """
        try:
            info = program_info()
        except Exception as exc:  # pylint: disable=broad-except
            raise fail(503, "The alexandria program is not available: %s" % exc) from exc
        described = []
        for task in TASKS.values():
            command = info.commands.get(task.command)
            described.append(describe_task(task, command))
        return {"tasks": described}

    @app.post("/api/uploads")
    async def upload(request: Request, kind: str, name: str) -> Dict[str, Any]:
        """!
        @brief Take a file from the user.
        @param request The request, of which the body is the file.
        @param kind    molecule, forcefield or molprop.
        @param name    The name of the file, used as a label only.
        @return The identifier with which the file is referred to.
        """
        # A molprop file can be gigabytes: it is written to a file as it
        # comes in and checked there, and is never in memory as a whole
        try:
            uploads.named(name, kind)
        except UploadError as exc:
            raise fail(400, str(exc)) from exc
        limit = uploads.limit(kind)
        too_large = fail(413, "The file is larger than %d kB" % (limit // 1024))
        announced = request.headers.get("content-length", "")
        if announced.isdigit() and int(announced) > limit:
            raise too_large
        incoming = uploads.incoming()
        try:
            size = 0
            with open(incoming, "wb") as out:
                async for chunk in request.stream():
                    # Stop reading as soon as the file is too large
                    size += len(chunk)
                    if size > limit:
                        raise too_large
                    await run_in_threadpool(out.write, chunk)
            # Reading gigabytes takes seconds, in which the server answers others
            saved = await run_in_threadpool(uploads.keep, name, kind, incoming)
        except UploadError as exc:
            raise fail(400, str(exc)) from exc
        finally:
            incoming.unlink(missing_ok=True)
        return {"id": saved.id, "label": saved.label, "kind": saved.kind, "size": saved.size}

    def written_forcefield(job_id: str) -> Optional[Path]:
        """!
        @brief The force field that a job wrote, for use in another job.
        @param job_id The identifier of the job.
        @return The file, None if there is no such job, if it is not done
        or if its task writes no force field.
        """
        job = manager.get(job_id)
        task = TASKS.get(job.task) if job is not None else None
        if job is None or task is None or task.forcefield is None or job.status != FINISHED:
            return None
        path = job.files.get(task.forcefield)
        return path if path is not None and path.is_file() else None

    def described_molprop(job_id: str) -> Optional[Any]:
        """!
        @brief The compounds of a molprop file as a job described them.
        @param job_id The identifier of the job.
        @return The compounds, None if there is no such job, if it is not
        done or if it did not describe a molprop file.
        """
        job = manager.get(job_id)
        if job is None or job.task != "mp_describe" or job.status != FINISHED:
            return None
        result = job.result
        return result.get("molecules") if isinstance(result, dict) else None

    def gene_pool(job_id: str) -> Optional[Path]:
        """!
        @brief The population that a training wrote at its end.
        @param job_id The identifier of the job.
        @return The file, None if there is no such job, if it is not done,
        if it was no training or if it wrote none, as Monte Carlo alone.
        """
        job = manager.get(job_id)
        if job is None or job.task != "train" or job.status != FINISHED:
            return None
        path = job.files.get("gpout")
        return path if path is not None and path.is_file() else None

    def prepare(body: Any, processes: Optional[int] = None,
                seconds: Optional[float] = None) -> Tuple[Task, Prepared]:
        """!
        @brief Check a request for a calculation.
        @param body      The request.
        @param processes The number of processes that the command will run
        on when that is not up to the request, as for a job on a cluster.
        @param seconds   The longest time the calculation may take when that
        is not the limit of this computer, as for a job on a cluster.
        @return The task and the options of its command.
        """
        try:
            if not isinstance(body, dict):
                raise RequestError("The request must be an object")
            task = find_task(body.get("task"))
            try:
                info = program_info()
                lacking = program_lacks(task, info)
            except Exception:  # pylint: disable=broad-except
                # A program that cannot be asked is reported when it is started
                info = lacking = None
            if lacking:
                raise fail(409, lacking)
            prepared = build_request(task, body, settings, uploads, written_forcefield,
                                     described_molprop,
                                     processes if task.parallel else None, gene_pool)
            # A training stops in time by itself and leaves its results,
            # instead of being stopped without them, if the program can
            limit = settings.job_timeout if seconds is None else seconds
            command = info.commands.get(task.command) if info is not None else None
            for name, value in task.optional.items():
                if command is not None and command.has_option(name):
                    prepared.options[name] = value
            # The files that only a simulation with beads writes
            if prepared.options.get("nbeads", 0) > 0:
                for name, filename in task.bead_outputs.items():
                    if command is not None and command.has_option(name):
                        prepared.outputs[name] = filename
            if task.name == "train" and limit and limit > 0 and command is not None \
                    and command.has_option("maxh"):
                prepared.options["maxh"] = training.max_hours(limit)
            return task, prepared
        except RequestError as exc:
            raise fail(400, str(exc)) from exc

    @app.post("/api/selection")
    async def selection_file(request: Request) -> Response:
        """!
        @brief Write a selection file: which compounds of a molprop file
        are for training and which for testing.
        @param request The request, with a JSON object: "described", the
        job that read the molprop file, and the choices: "sets" with the
        compounds for testing and those that are not used, "monomers" to
        choose compounds by what they consist of, "test" for a part that
        is drawn for testing, "seed" for that draw and "weights" with the
        weights of the compounds that do not count once.
        @return The file, with a line for each compound that is used.
        """
        try:
            body = await request.json()
        except ValueError as exc:
            raise fail(400, "The request is not valid JSON") from exc
        if not isinstance(body, dict):
            raise fail(400, "The request must be an object")
        job_id = body.get("described")
        molecules = described_molprop(job_id) if isinstance(job_id, str) else None
        if molecules is None:
            raise fail(400, "The molprop file has to be read before it is used, open it again")
        try:
            text = evaluation.selection_file(molecules, body, training.test_fraction(body))
        except (evaluation.EvaluationError, training.TrainingError) as exc:
            raise fail(400, str(exc)) from exc
        return Response(text, media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": "attachment"})

    @app.post("/api/selection/read")
    async def read_selection(request: Request) -> Dict[str, Any]:
        """!
        @brief Read a selection file of the user for a molprop file that
        was read: what each compound of the molprop file is used for.
        @param request The request, with a JSON object: "described", the
        job that read the molprop file, and "text", the content of the
        selection file.
        @return The compounds for testing and those that are not used, and
        the weights of compounds, as a request for a calculation or for a
        selection file takes them, and what of the selection file could
        not be used.
        """
        # Not more than a selection file can be, whatever is sent
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            length = 0
        if length > 4 * evaluation.MAX_SELECTION_SIZE + 4096:
            raise fail(413, "The selection file is too large")
        try:
            body = await request.json()
        except ValueError as exc:
            raise fail(400, "The request is not valid JSON") from exc
        if not isinstance(body, dict):
            raise fail(400, "The request must be an object")
        job_id = body.get("described")
        molecules = described_molprop(job_id) if isinstance(job_id, str) else None
        if molecules is None:
            raise fail(400, "The molprop file has to be read before it is used, open it again")
        try:
            return evaluation.read_selection(molecules, body.get("text"))
        except evaluation.EvaluationError as exc:
            raise fail(400, str(exc)) from exc

    @app.get("/api/jobs/{job_id}/population")
    async def population(job_id: str) -> Dict[str, Any]:
        """!
        @brief The population that a training ended with, from which
        another training can continue.
        @param job_id The identifier of the training.
        @return The number of individuals, which is the number of
        processes that a training needs to continue from it.
        """
        pool = gene_pool(job_id)
        if pool is None:
            raise fail(404, "This calculation has no population to continue from")
        try:
            return {"individuals": training.pool_size(pool)}
        except training.TrainingError as exc:
            raise fail(500, str(exc)) from exc

    @app.post("/api/jobs")
    async def submit(request: Request) -> Dict[str, Any]:
        """!
        @brief Start a calculation.
        @param request The request, with a JSON object: task and what the
        task needs of molecule, forcefield, molprop, generator and options.
        @return The job.
        """
        try:
            body = await request.json()
        except ValueError as exc:
            raise fail(400, "The request is not valid JSON") from exc
        # Not in the loop that answers all requests: a request can need a
        # structure of a molprop file, which is large
        task, prepared = await run_in_threadpool(prepare, body)
        if task.cluster_only:
            raise fail(400, "%s runs as a job on the cluster only" % task.title)
        # A scan runs the command once for each distance, as one job; the
        # particles of a molecule take gentop and a single point calculation
        runners = {"dimer_scan": dimerscan.run_scan, "particles": shells.run_particles,
                   "potential": esp.run_potential}
        runner = functools.partial(runners[task.runner], run) if task.runner else None
        try:
            job = manager.submit(task.name, task.command, prepared.options,
                                 progress=task.progress,
                                 outputs={**task.outputs, **prepared.outputs},
                                 inputs=prepared.inputs, collect=task.collect,
                                 digest=task.digest, processes=prepared.processes,
                                 observables=prepared.observables, runner=runner)
        except JobError as exc:
            raise fail(429, str(exc)) from exc
        return manager.summary(job)

    @app.get("/api/jobs")
    async def list_jobs() -> Dict[str, Any]:
        """!
        @brief The calculations of this session.
        @return The jobs without their results, the newest first.
        """
        jobs = []
        for job in manager.list():
            summary = manager.summary(job, progress_from=len(job.progress))
            summary.pop("result")
            jobs.append(summary)
        return {"jobs": jobs}

    def find_job(job_id: str) -> Any:
        """!
        @brief Look up a job or answer that it does not exist.
        @param job_id The identifier.
        @return The job.
        """
        job = manager.get(job_id)
        if job is None:
            raise fail(404, "There is no such calculation")
        return job

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, progress_from: int = 0) -> Dict[str, Any]:
        """!
        @brief The state of a calculation, with its results when it is done.
        @param job_id        The identifier.
        @param progress_from The number of progress reports the page has.
        @return The job.
        """
        return manager.summary(find_job(job_id), max(0, progress_from))

    @app.delete("/api/jobs/{job_id}")
    async def cancel_job(job_id: str) -> Dict[str, Any]:
        """!
        @brief Stop a calculation.
        @param job_id The identifier.
        @return The job.
        """
        job = find_job(job_id)
        manager.cancel(job_id)
        return manager.summary(job)

    @app.get("/api/jobs/{job_id}/files/{option}")
    async def job_file(job_id: str, option: str) -> Response:
        """!
        @brief An output file of a calculation.
        @param job_id The identifier.
        @param option The option of the command that wrote the file. Only
        the files that the task lists can be fetched.
        @return The file.
        """
        job = find_job(job_id)
        task = TASKS.get(job.task)
        path: Optional[Path] = job.files.get(option)
        if task is None or option not in task.downloads or path is None or not path.is_file():
            raise fail(404, "There is no such file")
        media = _MEDIA_TYPES.get(path.suffix.lower(), "text/plain")
        # A force field and the files that were made for the job keep the
        # name the server gave them, the others are named after the task
        named = option == task.forcefield or option in job.inputs
        return FileResponse(path, media_type=media,
                            filename=path.name if named
                            else "%s-%s%s" % (job.task, option, path.suffix))

    def whole_result(job_id: str) -> Any:
        """!
        @brief The whole result of a comparison or a training, from the file
        in which the program wrote it.
        @param job_id The identifier of the calculation.
        @return The result, without the outer key.
        @throws HTTPException 404 for a calculation without such a result,
        500 if the file cannot be read.
        """
        job = find_job(job_id)
        task = TASKS.get(job.task)
        path: Optional[Path] = job.files.get("json")
        if task is None or task.digest not in (evaluation.digest, training.digest, geometry.digest) \
                or job.status != FINISHED or path is None or not path.is_file():
            raise fail(404, "This calculation has no such result")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise fail(500, "The result of the calculation cannot be read") from exc
        # As act does: the file has one key, the name of the command
        if isinstance(data, dict) and len(data) == 1:
            data = next(iter(data.values()))
        return data

    @app.get("/api/jobs/{job_id}/compounds/{index}")
    def job_compound(job_id: str, index: int) -> Dict[str, Any]:
        """!
        @brief The energies of one compound of a comparison or a training,
        from the file in which the program wrote its whole result.
        @param job_id The identifier of the calculation.
        @param index  The place of the compound in the list of the result.
        @return See evaluation.compound().
        """
        data = whole_result(job_id)
        try:
            return evaluation.compound(data, index)
        except evaluation.EvaluationError as exc:
            raise fail(404, str(exc)) from exc

    @app.get("/api/jobs/{job_id}/scan/{index}")
    def job_scan_structure(job_id: str, index: int) -> FileResponse:
        """!
        @brief The minimized structure at one distance of a scan of a
        dimer, also while the scan goes on.
        @param job_id The identifier of the scan.
        @param index  The place of the distance.
        @return The structure as a pdb file.
        """
        job = find_job(job_id)
        if job.task != "dimer_scan":
            raise fail(404, "This calculation is no scan")
        try:
            path = dimerscan.structure(job.workdir, index)
        except dimerscan.DimerScanError as exc:
            raise fail(404, str(exc)) from exc
        return FileResponse(path, media_type="chemical/x-pdb")

    @app.get("/api/jobs/{job_id}/histograms")
    def job_histogram(job_id: str, type: str, identifier: str) -> Mapping[str, Any]:  # pylint: disable=redefined-builtin
        """!
        @brief One histogram of the bond lengths, angles or dihedrals that
        geometry_ff found, with where its values come from.
        @param job_id     The identifier of the calculation.
        @param type       The interaction type, such as BONDS.
        @param identifier The identifier, such as c3_b~h_b.
        @return See geometry.histogram().
        """
        data = whole_result(job_id)
        try:
            return geometry.histogram(data, type, identifier)
        except geometry.GeometryError as exc:
            raise fail(404, str(exc)) from exc

    @app.get("/api/molprops/{upload_id}/structure")
    def molprop_structure(upload_id: str, molecule: str, calculation: str) -> Dict[str, Any]:
        """!
        @brief The structure of one calculation of a compound in an
        uploaded molprop file, such as the one that geometry_ff read, to
        show where a bond length or an angle comes from. Not an async
        function, so that reading a large molprop file does not hold up
        other requests.
        @param upload_id   The upload of the molprop file.
        @param molecule    The name or the IUPAC name of the compound.
        @param calculation The data file of the calculation.
        @return "molecule", "calculation" and "atoms", see
        evaluation.structure(), in the order of the file.
        """
        upload = uploads.get(upload_id)
        if upload is None or upload.kind != "molprop":
            raise fail(404, "The molprop file is not known, open it again")
        try:
            atoms = evaluation.structure([uploads.path(upload)], molecule, calculation)
        except evaluation.EvaluationError as exc:
            raise fail(404, str(exc)) from exc
        return {"molecule": molecule, "calculation": calculation, "atoms": atoms}

    @app.get("/api/jobs/{job_id}/points/{term}")
    def job_points(job_id: str, term: str) -> Dict[str, Any]:
        """!
        @brief The points of a comparison of energies of all compounds,
        each with its compound and calculation, such that the page can
        show the structure of a point.
        @param job_id The identifier of the calculation.
        @param term   The comparison: a term of the interaction energy,
        such as INTERACTION or DISPERSION, or epotcorr for the potential
        energy.
        @return See evaluation.points().
        """
        data = whole_result(job_id)
        try:
            return evaluation.points(data, term)
        except evaluation.EvaluationError as exc:
            raise fail(404, str(exc)) from exc

    @app.get("/api/jobs/{job_id}/potentials")
    def job_potentials(job_id: str) -> Dict[str, Any]:
        """!
        @brief Where the points of the electrostatic potential of each
        compound are in the file with the comparison, such that the page
        can tell the compound of a point.
        @param job_id The identifier of the calculation.
        @return See evaluation.potentials().
        """
        return evaluation.potentials(whole_result(job_id))

    @app.get("/api/jobs/{job_id}/compounds/{index}/calculations/{key}")
    def job_calculation(job_id: str, index: int, key: str,
                        molprop: Optional[str] = None) -> Dict[str, Any]:
        """!
        @brief The energies of one calculation of a compound and, from the
        molprop file that the page has open, its structure. Not an async
        function, so that reading a large molprop file does not hold up
        other requests.
        @param job_id  The identifier of the calculation.
        @param index   The place of the compound in the list of the result.
        @param key     The calculation, as the result names it.
        @param molprop The upload of the molprop file, None for no structure.
        @return See evaluation.calculation(), with "atoms", see
        evaluation.structure(), empty if there is no structure, and
        "structure_error", why not, empty if no file was given.
        """
        data = whole_result(job_id)
        try:
            told = evaluation.calculation(data, index, key)
        except evaluation.EvaluationError as exc:
            raise fail(404, str(exc)) from exc
        told["atoms"] = []
        told["structure_error"] = ""
        if molprop is not None:
            upload = uploads.get(molprop)
            if upload is None or upload.kind != "molprop":
                raise fail(404, "The molprop file is not known, open it again")
            try:
                told["atoms"] = evaluation.structure([uploads.path(upload)], told["name"],
                                                     told["datafile"])
            except evaluation.EvaluationError as exc:
                told["structure_error"] = str(exc)
        return told

    @app.get("/api/jobs/{job_id}/plots/{option}")
    def job_plot(job_id: str, option: str, series: str = "",
                 reverse: bool = False) -> Response:
        """!
        @brief A plot of an output file of a calculation, as a PDF file
        made by plotXVG. Not an async function, so that the server does
        other things while the plot is made.
        @param job_id The identifier.
        @param option The option of the command that wrote the data. Only
        the plots that the task lists can be made.
        @param series  The names of the series to plot, with commas between
        them; all series if empty.
        @param reverse Whether the x-axis runs from large to small values.
        @return The PDF file.
        """
        job = find_job(job_id)
        task = TASKS.get(job.task)
        source: Optional[Path] = job.files.get(option)
        if task is None or option not in task.plots or source is None or not source.is_file():
            raise fail(404, "There is no such plot")
        try:
            # Checked before the names become part of a file name
            names = plots.check_series(source, [name for name in series.split(",") if name])
        except plots.PlotError as exc:
            raise fail(400, str(exc)) from exc
        label = "-".join([option] + names + (["reversed"] if reverse else []))
        target = source.parent / ("plot-%s.pdf" % label)
        if not target.is_file():
            if not can_plot:
                raise fail(503, "plotXVG is not installed on the server, so plots cannot "
                           "be saved as PDF")
            try:
                # A series with another unit than the file says
                labels = {_SERIES_LABELS.get(name) for name in names}
                extra = {}
                if len(labels) == 1 and None not in labels:
                    title, ylabel = labels.pop()
                    extra = {"title": title, "ylabel": ylabel}
                if task.scatter:
                    extra["scatter"] = True
                plotter(source, target, series=names, reverse_x=reverse, **extra)
            except plots.PlotError as exc:
                raise fail(500, str(exc)) from exc
        return FileResponse(target, media_type="application/pdf",
                            filename="%s-%s.pdf" % (job.task, label))

    @app.get("/api/jobs/{job_id}/package")
    async def job_package(job_id: str, steps: Optional[str] = None, dt: Optional[str] = None,
                          temperature: Optional[str] = None) -> Response:
        """!
        @brief The archive with which the molecule of a job is simulated
        with OpenMM: the files that gentop wrote, the settings of the
        simulation, a script and an explanation.
        @param job_id      The identifier of a job of a task with a package.
        @param steps       The number of steps of the simulation.
        @param dt          The time step in fs.
        @param temperature The temperature in K.
        @return The zip archive.
        """
        job = find_job(job_id)
        task = TASKS.get(job.task)
        pdb: Optional[Path] = job.files.get("c")
        xml: Optional[Path] = job.files.get("openmm")
        if task is None or not task.package or pdb is None or xml is None:
            raise fail(404, "There is no such package")
        try:
            chosen = openmm_package.parse_settings(steps, dt, temperature)
            data = openmm_package.build(pdb, xml, chosen, __version__)
        except openmm_package.PackageError as exc:
            raise fail(400, str(exc)) from exc
        return Response(content=data, media_type="application/zip",
                        headers={"Content-Disposition":
                                 'attachment; filename="%s.zip"' % openmm_package.FOLDER})

    if settings.mode == "desktop":
        # Jobs on the cluster of the user. On a server for several users
        # nobody logs in elsewhere as somebody else.
        app.state.cluster_queue = ClusterQueue(
            settings.cluster_jobs_dir, program=settings.ssh_program,
            work_dir=settings.work_dir,
            deliver=[task.name for task in TASKS.values() if task.deliver])
        def written(command: str) -> Dict[str, str]:
            """!
            @brief The files that a command writes under their default
            names when their option is not given.
            @param command The command.
            @return The names by option.
            """
            try:
                options = program_info().commands[command].options
            except Exception:  # pylint: disable=broad-except
                return {}
            values = options.values() if isinstance(options, dict) else options
            return {option.name: option.default for option in values
                    if getattr(option, "is_file", False) and getattr(option, "is_output", False)
                    and getattr(option, "required", False) and isinstance(option.default, str)}
        cluster_api.register(app, manager, app.state.cluster_queue, prepare, arguments, fail,
                             written)

    static_dir = PACKAGE_DIR / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")
    return app
