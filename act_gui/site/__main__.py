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
@brief Starts the website: `python -m act_gui.site`.

The server listens on the local machine. For the public a web server such
as Apache stands in front of it as a reverse proxy, which has the
certificate; give --behind-proxy then, and the names of the website with
--host-name.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

import uvicorn

from .. import __version__
from .app import create_site_app
from .database import DatabaseError
from .settings import SiteSettings


def main(argv: Optional[List[str]] = None) -> int:
    """!
    @brief Start the server of the website.
    @param argv The command line without the name of the program, that of
    Python if None.
    @return The exit status.
    """
    parser = argparse.ArgumentParser(
        prog="act-gui-site", description="The website of the Alexandria database: "
        "compounds and their properties, a few at a time.")
    parser.add_argument("--database", type=Path, required=True,
                        help="the Alexandria database, an SQLite file. Keep it out of every "
                        "directory that a web server gives out")
    parser.add_argument("--compounds", type=Path, action="append", default=[], metavar="DIR",
                        help="directory with the structures of the compounds (name.sdf); can "
                        "be given more than once, the first that has a file is used")
    parser.add_argument("--content", type=Path, default=None, metavar="DIR",
                        help="directory with the text of the website: pages/*.html, news.html "
                        "and site.json")
    parser.add_argument("--files", type=Path, default=None, metavar="DIR",
                        help="directory with the directories ff, papers and images, whose "
                        "files visitors can fetch. Not needed if the web server in front "
                        "gives them out")
    parser.add_argument("--spectra", type=Path, default=None, metavar="DIR",
                        help="directory with the pictures of the simulated spectra (name.png)")
    parser.add_argument("--name", default=SiteSettings.name, help="the name of the website")
    parser.add_argument("--host-name", action="append", default=[], metavar="NAME",
                        help="a name under which the website is reached, such as "
                        "virtualchemistry.org; can be given more than once")
    parser.add_argument("--behind-proxy", action="store_true",
                        help="the server is behind a reverse proxy that sets X-Forwarded-For: "
                        "the limit on requests then counts by that address")
    parser.add_argument("--port", type=int, default=8500, help="port to listen on, 8500 by default")
    parser.add_argument("--version", action="version", version="act-gui-site " + __version__)
    args = parser.parse_args(argv)
    settings = SiteSettings(database=args.database, compounds_dirs=args.compounds,
                            content_dir=args.content, files_dir=args.files,
                            spectrum_dir=args.spectra, name=args.name, hosts=args.host_name,
                            behind_proxy=args.behind_proxy)
    try:
        app = create_site_app(settings)
    except DatabaseError as exc:
        sys.stderr.write("%s\n" % exc)
        return 1
    print("%s %s\nOpen http://127.0.0.1:%d/\nStop with Ctrl-C." % (settings.name, __version__,
                                                                 args.port), flush=True)
    # Only the local machine can connect: the public comes through the proxy
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning",
                proxy_headers=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
