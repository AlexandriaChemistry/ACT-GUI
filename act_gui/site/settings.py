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
@brief What can be configured of the website.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

## The directories of the files of the present website that visitors can
## fetch, by the first part of their address: the archives of the force
## fields, the papers and the pictures. Never the directory above them,
## which may hold the database.
FILE_DIRECTORIES = ("ff", "papers", "images")


@dataclass
class SiteSettings:
    """!
    @brief Everything that can be configured of the website.
    """
    ## The Alexandria database, an SQLite file. It must not be in a
    ## directory that a web server gives out.
    database: Path
    ## The directories with the structures of the compounds, name.sdf; the
    ## first that has a file is used
    compounds_dirs: List[Path] = field(default_factory=list)
    ## The directory with the text of the website: pages/*.html, news.html
    ## and site.json. None for a website without text pages.
    content_dir: Optional[Path] = None
    ## The directory with the directories of FILE_DIRECTORIES. None if
    ## the web server in front gives these files out, or there are none.
    files_dir: Optional[Path] = None
    ## The directory with the pictures of the simulated spectra, name.png
    spectrum_dir: Optional[Path] = None
    ## The name of the website in the top bar and the titles
    name: str = "Virtual Chemistry"
    ## The names under which the website is reached, for the check of the
    ## Host header; the local machine is always allowed
    hosts: List[str] = field(default_factory=list)
    ## The number of pages that one address can ask for in a minute
    requests_per_minute: int = 120
    ## The number of correlation plots that one address can ask for in a minute
    plots_per_minute: int = 20
    ## Whether the address of the visitor is in the header X-Forwarded-For,
    ## which is so behind a reverse proxy that sets it, and only then
    behind_proxy: bool = False

    def __post_init__(self) -> None:
        """!
        @brief Make the paths absolute.
        """
        self.database = Path(self.database).expanduser().resolve()
        self.compounds_dirs = [Path(d).expanduser().resolve() for d in self.compounds_dirs]
        for name in ("content_dir", "files_dir", "spectrum_dir"):
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, Path(value).expanduser().resolve())

    def file_directories(self) -> Dict[str, Path]:
        """!
        @brief The directories of files that visitors can fetch.
        @return The directories that exist, by the first part of the address.
        """
        if self.files_dir is None:
            return {}
        return {name: self.files_dir / name for name in FILE_DIRECTORIES
                if (self.files_dir / name).is_dir()}
