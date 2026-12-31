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
@brief The correlation tool: the points of a plot, without their compounds.

The values of two properties of all compounds are many rows of the
database, which is not to be had in its entirety. A visitor gets a few
numbers about all points together (how many there are, the correlation
coefficient, the deviations) and where the points are: two numbers for
each, ordered by value, such that the browser can draw a plot that can be
zoomed and clicked. Which compound a point is, is not sent with them. A
click on a point asks for that one compound: one row at a time, as on the
pages of the compounds, and counted in the same way.

The same plot is also drawn here, as a PNG file: for a browser without
JavaScript and to save. No names of compounds are in that picture.
"""
from __future__ import annotations

import io
import math
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .database import Compound, Database, DatabaseError, Pairs, PHASES

## The colours of the picture by screen mode: the ground of a card, the text,
## the lines of the grid, and the two series. The series are the first two
## of a set of colours that was checked for colour blindness, in both modes.
THEMES = {
    "light": {"surface": "#ffffff", "ink": "#15202b", "muted": "#5a6b7a", "grid": "#d9e0e6",
              "series": ("#257de0", "#f47230")},
    "dark": {"surface": "#0d0d0d", "ink": "#ffffff", "muted": "#b4b4b4", "grid": "#2e2e2e",
             "series": ("#338ced", "#e76624")},
}
## The size of the picture in points of the screen, and the dots per point
WIDTH, HEIGHT, SCALE = 720, 540, 2
## The most plots of which the points, and the most pictures, that are kept
CACHE_SIZE = 64
## The number of digits of the positions that the browser gets
PLOT_DIGITS = 6


@dataclass(frozen=True)
class Choice:
    """!
    @brief What a visitor chose to plot.
    """
    phase_x: str
    prop_x: int
    source_x: int
    phase_y: str
    prop_y: int
    source_y: int
    ## The lowest and the highest temperature (K)
    tmin: float = 0.0
    tmax: float = 10000.0
    log_x: bool = False
    log_y: bool = False
    ## Whether to plot the difference between the two against the first
    residual: bool = False
    ## Whether to leave out values that are known to be wrong
    hide_noted: bool = False
    ## A class of compounds to tell apart, empty for none
    chosen_class: str = ""


@dataclass
class Summary:
    """!
    @brief Numbers about all points of a plot together.
    """
    points: int = 0
    ## The correlation coefficient of Pearson, None with fewer than three points
    pearson: Optional[float] = None
    ## The root mean square and the mean of y - x, None if the two axes
    ## have different properties
    rmsd: Optional[float] = None
    mean_error: Optional[float] = None


@dataclass
class Result:
    """!
    @brief The statistics of a plot and what is on its axes.
    """
    label_x: str
    label_y: str
    unit: str
    ## Of all points, and of the compounds of the chosen class
    everything: Summary = field(default_factory=Summary)
    chosen: Optional[Summary] = None
    ## The number of decimals of the values on the two axes
    digits: Tuple[int, int] = (2, 2)
    ## Whether the two axes have the same property
    same: bool = False


@dataclass
class Point:
    """!
    @brief One point of a plot: its compound and its two values.
    """
    compound: Compound
    x: float
    y: float
    ## The temperature of the two values (K)
    temperature: float


def summarize(x: List[float], y: List[float], same_unit: bool) -> Summary:
    """!
    @brief The statistics of a set of points.
    @param x         The values on the horizontal axis.
    @param y         The values on the vertical axis.
    @param same_unit Whether a difference between the two means something.
    @return The statistics.
    """
    n = len(x)
    summary = Summary(points=n)
    if n == 0:
        return summary
    if same_unit:
        differences = [b - a for a, b in zip(x, y)]
        summary.rmsd = math.sqrt(sum(d * d for d in differences) / n)
        summary.mean_error = sum(differences) / n
    if n >= 3:
        mean_x, mean_y = sum(x) / n, sum(y) / n
        sxx = sum((a - mean_x) ** 2 for a in x)
        syy = sum((b - mean_y) ** 2 for b in y)
        sxy = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y))
        if sxx > 0 and syy > 0:
            summary.pearson = sxy / math.sqrt(sxx * syy)
    return summary


class Correlations:
    """!
    @brief Makes the points, the statistics and the pictures of plots, and
    keeps the last ones.
    """

    def __init__(self, database: Database) -> None:
        """!
        @brief Start without plots.
        @param database The database.
        """
        self.database = database
        self._values: Dict[Choice, Tuple[Result, Pairs]] = {}
        self._pictures: Dict[Tuple[Choice, str], bytes] = {}
        self._lock = threading.Lock()

    def _labels(self, choice: Choice) -> Tuple[str, str, str, Tuple[int, int]]:
        """!
        @brief What is on the axes.
        @param choice What the visitor chose.
        @return The texts for the two axes, the unit of a difference, empty
        if the two axes have different properties, and the number of
        decimals of the values on the two axes.
        @throws DatabaseError for a property or a source that is not there.
        """
        types = {p.propid: p for p in self.database.property_types()}
        labels = []
        for phase, propid, srcid in ((choice.phase_x, choice.prop_x, choice.source_x),
                                     (choice.phase_y, choice.prop_y, choice.source_y)):
            if phase not in PHASES or propid not in types:
                raise DatabaseError("There is no such property")
            source = [s.label for s in self.database.sources(phase, propid) if s.srcid == srcid]
            if not source:
                raise DatabaseError("There are no such values for the %s phase" % phase)
            kind = types[propid]
            unit = " (%s)" % kind.unit_text if kind.unit_text else ""
            labels.append("%s%s\n%s, %s" % (kind.name, unit, source[0], phase))
        same = choice.prop_x == choice.prop_y
        return (labels[0], labels[1], types[choice.prop_x].unit_text if same else "",
                (types[choice.prop_x].digits, types[choice.prop_y].digits))

    def values(self, choice: Choice) -> Tuple[Result, Pairs]:
        """!
        @brief The statistics and the points of a plot, for the server.
        @param choice What the visitor chose.
        @return The statistics, and the points with their compounds.
        @throws DatabaseError for a choice that cannot be plotted.
        """
        with self._lock:
            if choice in self._values:
                return self._values[choice]
        if not (math.isfinite(choice.tmin) and math.isfinite(choice.tmax)):
            raise DatabaseError("A temperature must be a number")
        label_x, label_y, unit, digits = self._labels(choice)
        same = choice.prop_x == choice.prop_y
        pairs = self.database.pairs(
            choice.phase_x, choice.prop_x, choice.source_x, choice.phase_y, choice.prop_y,
            choice.source_y, temperatures=(choice.tmin, choice.tmax),
            hide_noted=choice.hide_noted, chosen_class=choice.chosen_class)
        if choice.log_x or choice.log_y:
            # A logarithmic axis has positive values only
            keep = [i for i in range(len(pairs.x))
                    if (not choice.log_x or pairs.x[i] > 0) and (not choice.log_y or pairs.y[i] > 0)]
            pairs = Pairs(x=[pairs.x[i] for i in keep], y=[pairs.y[i] for i in keep],
                          chosen=[pairs.chosen[i] for i in keep],
                          molid=[pairs.molid[i] for i in keep],
                          temperature=[pairs.temperature[i] for i in keep])
        result = Result(label_x=label_x, label_y=label_y, unit=unit, digits=digits, same=same,
                        everything=summarize(pairs.x, pairs.y, same))
        if choice.chosen_class:
            inside = [i for i, yes in enumerate(pairs.chosen) if yes]
            result.chosen = summarize([pairs.x[i] for i in inside],
                                      [pairs.y[i] for i in inside], same)
        with self._lock:
            if len(self._values) >= CACHE_SIZE:
                self._values.pop(next(iter(self._values)))
            self._values[choice] = (result, pairs)
        return result, pairs

    def make(self, choice: Choice, theme: str = "light") -> Tuple[Result, bytes]:
        """!
        @brief The statistics and the picture of a plot.
        @param choice What the visitor chose.
        @param theme  light or dark.
        @return The statistics and the PNG file.
        @throws DatabaseError for a choice that cannot be plotted.
        """
        if theme not in THEMES:
            theme = "light"
        result, pairs = self.values(choice)
        with self._lock:
            if (choice, theme) in self._pictures:
                return result, self._pictures[choice, theme]
        picture = draw(pairs, choice, result, theme, result.same)
        with self._lock:
            if len(self._pictures) >= CACHE_SIZE:
                self._pictures.pop(next(iter(self._pictures)))
            self._pictures[choice, theme] = picture
        return result, picture

    def points(self, choice: Choice) -> Dict[str, Any]:
        """!
        @brief Where the points of a plot are, for the browser to draw them.
        @param choice What the visitor chose.
        @return The positions on the two axes, the difference between the
        two on the vertical one if that is plotted, and the numbers of the
        points of the chosen class. No compounds: the number of a point is
        its place by value.
        @throws DatabaseError for a choice that cannot be plotted.
        """
        _, pairs = self.values(choice)
        y = [b - a for a, b in zip(pairs.x, pairs.y)] if choice.residual else pairs.y
        return {"x": [_rounded(v) for v in pairs.x], "y": [_rounded(v) for v in y],
                "chosen": [i for i, yes in enumerate(pairs.chosen) if yes]}

    def point(self, choice: Choice, number: int) -> Optional[Point]:
        """!
        @brief The compound of one point of a plot.
        @param choice What the visitor chose.
        @param number The number of the point, as in points().
        @return The point, None if the plot has no such point.
        @throws DatabaseError for a choice that cannot be plotted.
        """
        _, pairs = self.values(choice)
        if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number < len(pairs.x):
            return None
        compound = self.database.compound_of(pairs.molid[number])
        if compound is None:
            return None
        return Point(compound=compound, x=pairs.x[number], y=pairs.y[number],
                     temperature=pairs.temperature[number])


def _rounded(value: float) -> float:
    """!
    @brief A position in a plot, with the digits that a plot can show.
    @param value The value.
    @return The value with PLOT_DIGITS digits.
    """
    return float("%.*g" % (PLOT_DIGITS, value))


def draw(pairs: Pairs, choice: Choice, result: Result, theme: str, same: bool) -> bytes:
    """!
    @brief Draw the points of a correlation.
    @param pairs  The values.
    @param choice What the visitor chose.
    @param result What is on the axes.
    @param theme  light or dark.
    @param same   Whether the two axes have the same property: the line
    y = x is drawn then.
    @return A PNG file. Its points have no names.
    """
    # Not pyplot, which keeps one state for the whole program: requests
    # are answered by several threads
    from matplotlib.backends.backend_agg import FigureCanvasAgg  # pylint: disable=import-outside-toplevel
    from matplotlib.figure import Figure  # pylint: disable=import-outside-toplevel

    colors = THEMES[theme]
    figure = Figure(figsize=(WIDTH / 72, HEIGHT / 72), dpi=72 * SCALE,
                    facecolor=colors["surface"])
    FigureCanvasAgg(figure)
    # Room above the plot for the key of the two series, if there are two
    axes = figure.add_axes((0.13, 0.17, 0.84, 0.74 if choice.chosen_class else 0.79))
    axes.set_facecolor(colors["surface"])
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color(colors["grid"])
    axes.tick_params(colors=colors["muted"], labelsize=10, length=0, pad=6)
    axes.grid(True, color=colors["grid"], linewidth=0.75)
    axes.set_axisbelow(True)

    x = pairs.x
    y = [b - a for a, b in zip(pairs.x, pairs.y)] if choice.residual else pairs.y
    label_y = result.label_y
    if choice.residual:
        label_y = "Difference with the horizontal axis%s\n%s" % (
            " (%s)" % result.unit if result.unit else "", result.label_y.split("\n")[-1])
    if choice.log_x:
        axes.set_xscale("log")
    if choice.log_y and not choice.residual:
        axes.set_yscale("log")
    if x:
        low, high = min(x), max(x)
        if choice.residual:
            axes.plot([low, high], [0, 0], color=colors["muted"], linewidth=2, zorder=1)
        elif same:
            # Where the two agree
            both = (min(low, min(y)), max(high, max(y)))
            axes.plot(both, both, color=colors["muted"], linewidth=2, zorder=1)
    # A dot of 8 points with a ring in the colour of the ground, so that
    # dots that overlap can be told apart
    groups = [("Other compounds" if choice.chosen_class else "", [not c for c in pairs.chosen]),
              (choice.chosen_class, pairs.chosen)]
    for number, (name, member) in enumerate(groups):
        chosen_x = [a for a, yes in zip(x, member) if yes]
        chosen_y = [b for b, yes in zip(y, member) if yes]
        if chosen_x:
            axes.scatter(chosen_x, chosen_y, s=64, color=colors["series"][number],
                         edgecolors=colors["surface"], linewidths=1.5, zorder=2 + number,
                         label=name or None)
    if not x:
        axes.text(0.5, 0.5, "No compounds have both values", transform=axes.transAxes,
                  ha="center", va="center", color=colors["muted"], fontsize=12)
        axes.set_xticks([])
        axes.set_yticks([])
    axes.set_xlabel(result.label_x, color=colors["ink"], fontsize=11, labelpad=8)
    axes.set_ylabel(label_y, color=colors["ink"], fontsize=11, labelpad=8)
    if choice.chosen_class and x:
        legend = axes.legend(loc="upper left", bbox_to_anchor=(0, 1.11), ncol=2, frameon=False,
                             fontsize=10, handletextpad=0.3, columnspacing=1.4,
                             borderaxespad=0)
        for text in legend.get_texts():
            text.set_color(colors["ink"])
    out = io.BytesIO()
    # No text in the file: the picture is all that leaves the server
    figure.savefig(out, format="png", facecolor=colors["surface"],
                   metadata={"Software": None})
    return out.getvalue()
