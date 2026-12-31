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
@brief The electrostatic potential of a compound on a surface around it:
that of the quantum chemistry in a molprop file, that of a force field,
and the difference between them.

A molprop file has the potential of a compound at points around it, a few
thousand of them in layers between about 1.2 and 2 times the Van der Waals
radii of the atoms. alexandria gentop -esp computes the potential of the
charges of a force field at the same points and writes both to a file in
JSON format. Points are not a picture, so here a surface is made that goes
through the middle of the points: where the distance to an atom, divided
by the Van der Waals radius of that atom, has the value that half of the
points are within. The potential at each corner of the surface is that of
the points close to it, see interpolate(). The browser draws the surface
and colours it.

The surface is made with marching tetrahedra: the space around the
compound is divided in cubes, each cube in six tetrahedra, and the surface
cuts each tetrahedron of which some corners are inside it and some outside
in one or two triangles. All of it is plain Python, since the interface
does not need numpy for anything else, and a surface takes a second.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

## The Van der Waals radii of the elements in Angstrom, those of Bondi (J.
## Phys. Chem. 68 (1964) 441) and of Mantina et al. (J. Phys. Chem. A 113
## (2009) 5806) for the elements that Bondi has none for
RADII: Mapping[str, float] = {
    "H": 1.20, "He": 1.40, "Li": 1.82, "Be": 1.53, "B": 1.92, "C": 1.70, "N": 1.55, "O": 1.52,
    "F": 1.47, "Ne": 1.54, "Na": 2.27, "Mg": 1.73, "Al": 1.84, "Si": 2.10, "P": 1.80, "S": 1.80,
    "Cl": 1.75, "Ar": 1.88, "K": 2.75, "Ca": 2.31, "Zn": 1.39, "As": 1.85, "Se": 1.90,
    "Br": 1.85, "Kr": 2.02, "Rb": 3.03, "Sr": 2.49, "I": 1.98, "Xe": 2.16, "Cs": 3.43,
    "Ba": 2.68}
## The radius of an element that is not in the table
DEFAULT_RADIUS = 2.0

## The smallest and the largest distance of the surface from the atoms, in
## Van der Waals radii
MIN_LEVEL, MAX_LEVEL = 1.0, 3.0
## The size of the cubes in Angstrom, and the most corners of a surface: one
## with more is made again with larger cubes
SPACING = 0.3
MAX_VERTICES = 60000
## The number of points that the potential at a corner is made of, and the
## size in Angstrom of the boxes in which the points are looked up
NEIGHBOURS = 16
BOX = 1.2
## The most points of a calculation that are used
MAX_POINTS = 200000
## The name of the file of gentop -esp in the directory of the job, and nm in Angstrom
ESP_FILE = "esp.json"
NM = 10.0

## The corners of the six tetrahedra of a cube. A corner has the number
## x + 2y + 4z with x, y and z zero or one. All six have the diagonal of
## the cube from corner 0 to corner 7, and the faces of cubes next to each
## other are divided the same way, such that the surface has no holes.
TETRAHEDRA = ((0, 1, 3, 7), (0, 1, 5, 7), (0, 2, 3, 7), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 6, 7))

Vector = Tuple[float, float, float]


class EspError(ValueError):
    """!
    @brief A potential that cannot be shown. The message is for the user.
    """


def radius(element: Any) -> float:
    """!
    @brief The Van der Waals radius of an element.
    @param element The symbol of the element.
    @return The radius in Angstrom, DEFAULT_RADIUS for an element that is not known.
    """
    return RADII.get(element, DEFAULT_RADIUS) if isinstance(element, str) else DEFAULT_RADIUS


class _Boxes:
    """!
    @brief Points in boxes, to find the points close to a place without
    looking at all of them.
    """

    def __init__(self, points: Sequence[Sequence[float]], size: float):
        """!
        @brief Put points in boxes.
        @param points The points.
        @param size   The length of the side of a box.
        """
        self._points = points
        self._size = size
        self._boxes: Dict[Tuple[int, int, int], List[int]] = {}
        for index, point in enumerate(points):
            self._boxes.setdefault(self._box(point), []).append(index)
        keys = list(self._boxes)
        ## The boxes that have points: the lowest and the highest in each direction
        self._low = tuple(min(key[m] for key in keys) for m in range(3)) if keys else (0, 0, 0)
        self._high = tuple(max(key[m] for key in keys) for m in range(3)) if keys else (0, 0, 0)

    def _box(self, point: Sequence[float]) -> Tuple[int, int, int]:
        """!
        @brief The box of a place.
        @param point The place.
        @return The numbers of the box.
        """
        return (math.floor(point[0] / self._size), math.floor(point[1] / self._size),
                math.floor(point[2] / self._size))

    def nearest(self, place: Sequence[float], count: int) -> List[Tuple[float, int]]:
        """!
        @brief The points closest to a place.
        @param place The place.
        @param count The number of points that is wanted.
        @return The square of the distance and the number of each point,
        the closest first; fewer than count if there are no more points.
        """
        centre = self._box(place)
        found: List[Tuple[float, int]] = []
        # The most shells of boxes that can have points
        most = max(max(abs(centre[m] - self._low[m]), abs(centre[m] - self._high[m]))
                   for m in range(3))
        shell = 0
        while shell <= most:
            for i in range(centre[0] - shell, centre[0] + shell + 1):
                for j in range(centre[1] - shell, centre[1] + shell + 1):
                    on_face = abs(i - centre[0]) == shell or abs(j - centre[1]) == shell
                    # Only the boxes of this shell: the others were done
                    ks = range(centre[2] - shell, centre[2] + shell + 1) if on_face \
                        else (centre[2] - shell, centre[2] + shell)
                    for k in ks:
                        for index in self._boxes.get((i, j, k), ()):
                            point = self._points[index]
                            found.append(((point[0] - place[0]) ** 2 + (point[1] - place[1]) ** 2
                                          + (point[2] - place[2]) ** 2, index))
            # A point in a box further out is at least this far away
            if len(found) >= count:
                found.sort()
                if found[count - 1][0] <= (shell * self._size) ** 2:
                    break
            shell += 1
        found.sort()
        return found[:count]


def level(atoms: Sequence[Sequence[float]], points: Sequence[Sequence[float]]) -> float:
    """!
    @brief How far from the atoms the surface is drawn: as far as the
    middle one of the points, in Van der Waals radii.
    @param atoms  The atoms: x, y, z and the radius of each, in Angstrom.
    @param points The points of the potential in Angstrom.
    @return The distance to the closest atom divided by its radius that half
    of the points are within, not less than MIN_LEVEL or more than MAX_LEVEL.
    @throws EspError without atoms or points.
    """
    if not atoms or not points:
        raise EspError("There are no atoms or no points of the potential")
    scaled = sorted(min(math.dist(point, atom[:3]) / atom[3] for atom in atoms)
                    for point in points)
    middle = scaled[len(scaled) // 2] if len(scaled) % 2 else \
        0.5 * (scaled[len(scaled) // 2 - 1] + scaled[len(scaled) // 2])
    return min(max(middle, MIN_LEVEL), MAX_LEVEL)


def _mesh(atoms: Sequence[Sequence[float]], where: float,
          spacing: float) -> Tuple[List[Vector], List[Tuple[int, int, int]]]:
    """!
    @brief The surface on which the distance to the closest atom, divided
    by the radius of that atom, has a given value.
    @param atoms   The atoms: x, y, z and the radius of each, in Angstrom.
    @param where   The value, in radii.
    @param spacing The size of the cubes in Angstrom.
    @return The corners of the surface in Angstrom and the triangles, each
    with the numbers of its three corners, seen from outside in the
    direction against the clock.
    """
    smallest = min(atom[3] for atom in atoms)
    # A corner of a cube that the surface goes through is at most this much
    # further from the atoms than the surface
    reach = where + spacing * math.sqrt(3.0) / smallest + 1e-9
    low = [min(atom[m] - reach * atom[3] for atom in atoms) - spacing for m in range(3)]
    high = [max(atom[m] + reach * atom[3] for atom in atoms) + spacing for m in range(3)]
    count = [int(math.ceil((high[m] - low[m]) / spacing)) + 1 for m in range(3)]
    ny, nz = count[1], count[2]
    # The scaled distance at the corners of the cubes that are close enough
    # to an atom, by the number (i*ny + j)*nz + k of the corner
    field: Dict[int, float] = {}
    for x, y, z, size in atoms:
        far = reach * size
        far2 = far * far
        for i in range(max(0, int(math.ceil((x - far - low[0]) / spacing))),
                       min(count[0] - 1, int(math.floor((x + far - low[0]) / spacing))) + 1):
            dx2 = (low[0] + i * spacing - x) ** 2
            left = far2 - dx2
            if left < 0:
                continue
            wide = math.sqrt(left)
            for j in range(max(0, int(math.ceil((y - wide - low[1]) / spacing))),
                           min(ny - 1, int(math.floor((y + wide - low[1]) / spacing))) + 1):
                dxy2 = dx2 + (low[1] + j * spacing - y) ** 2
                left = far2 - dxy2
                if left < 0:
                    continue
                deep = math.sqrt(left)
                base = (i * ny + j) * nz
                for k in range(max(0, int(math.ceil((z - deep - low[2]) / spacing))),
                               min(nz - 1, int(math.floor((z + deep - low[2]) / spacing))) + 1):
                    value = math.sqrt(dxy2 + (low[2] + k * spacing - z) ** 2) / size
                    index = base + k
                    if value < field.get(index, math.inf):
                        field[index] = value
    # The cubes with a corner inside the surface
    cubes = set()
    for index, value in field.items():
        if value >= where:
            continue
        i, rest = divmod(index, ny * nz)
        j, k = divmod(rest, nz)
        for a in (i - 1, i):
            if not 0 <= a < count[0] - 1:
                continue
            for b in (j - 1, j):
                if not 0 <= b < ny - 1:
                    continue
                for c in (k - 1, k):
                    if 0 <= c < nz - 1:
                        cubes.add((a, b, c))
    vertices: List[Vector] = []
    faces: List[Tuple[int, int, int]] = []
    on_edge: Dict[Tuple[int, int], int] = {}
    outside = where + reach

    def place(index: int) -> Vector:
        """!
        @brief Where a corner of a cube is.
        @param index The number of the corner.
        @return Its coordinates.
        """
        i, rest = divmod(index, ny * nz)
        j, k = divmod(rest, nz)
        return (low[0] + i * spacing, low[1] + j * spacing, low[2] + k * spacing)

    def cut(inner: int, outer: int, value_in: float, value_out: float) -> int:
        """!
        @brief The corner of the surface on the edge between a corner of a
        cube inside the surface and one outside it.
        @param inner     The number of the corner inside.
        @param outer     The number of the corner outside.
        @param value_in  The scaled distance at the corner inside.
        @param value_out The scaled distance at the corner outside.
        @return The number of the corner of the surface.
        """
        key = (inner, outer)
        found = on_edge.get(key)
        if found is None:
            part = (where - value_in) / (value_out - value_in)
            start, end = place(inner), place(outer)
            found = on_edge[key] = len(vertices)
            vertices.append((start[0] + part * (end[0] - start[0]),
                             start[1] + part * (end[1] - start[1]),
                             start[2] + part * (end[2] - start[2])))
        return found

    def triangle(first: int, second: int, third: int, outward: Vector) -> None:
        """!
        @brief Add a triangle, seen from outside against the clock.
        @param first   A corner.
        @param second  A corner.
        @param third   A corner.
        @param outward A direction that points out of the surface.
        """
        one, two, three = vertices[first], vertices[second], vertices[third]
        u = (two[0] - one[0], two[1] - one[1], two[2] - one[2])
        v = (three[0] - one[0], three[1] - one[1], three[2] - one[2])
        normal = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        side = normal[0] * outward[0] + normal[1] * outward[1] + normal[2] * outward[2]
        if side > 0:
            faces.append((first, second, third))
        elif side < 0:
            faces.append((first, third, second))

    for a, b, c in sorted(cubes):
        corners = [((a + (n & 1)) * ny + b + ((n >> 1) & 1)) * nz + c + ((n >> 2) & 1)
                   for n in range(8)]
        values = [field.get(index, outside) for index in corners]
        if all(value < where for value in values):
            continue
        for tetrahedron in TETRAHEDRA:
            inside = [n for n in tetrahedron if values[n] < where]
            if len(inside) in (0, 4):
                continue
            others = [n for n in tetrahedron if values[n] >= where]
            # From the corners inside to those outside
            centre_in = [sum((n >> m) & 1 for n in inside) / len(inside) for m in range(3)]
            centre_out = [sum((n >> m) & 1 for n in others) / len(others) for m in range(3)]
            outward = (centre_out[0] - centre_in[0], centre_out[1] - centre_in[1],
                       centre_out[2] - centre_in[2])
            cuts = [[cut(corners[n], corners[o], values[n], values[o]) for o in others]
                    for n in inside]
            if len(inside) == 1:
                triangle(cuts[0][0], cuts[0][1], cuts[0][2], outward)
            elif len(inside) == 3:
                triangle(cuts[0][0], cuts[1][0], cuts[2][0], outward)
            else:
                # Four cuts, on the edges from two corners inside to two outside
                triangle(cuts[0][0], cuts[0][1], cuts[1][1], outward)
                triangle(cuts[0][0], cuts[1][1], cuts[1][0], outward)
    return vertices, faces


def surface(atoms: Sequence[Sequence[float]], where: float, spacing: float = SPACING,
            most: int = MAX_VERTICES) -> Dict[str, Any]:
    """!
    @brief The surface around a compound on which the distance to the
    closest atom, divided by the radius of that atom, has a given value.
    @param atoms   The atoms: x, y, z and the radius of each, in Angstrom.
    @param where   The value, in radii.
    @param spacing The size of the cubes in Angstrom. With more corners than
    @p most the surface is made again with cubes that are half as large again.
    @param most    The most corners of the surface.
    @return "vertices" with the corners in Angstrom, "faces" with the
    numbers of the three corners of each triangle, seen from outside against
    the clock, "normals" with the direction out of the surface at each
    corner, and "spacing" with the size of the cubes that were used.
    @throws EspError without atoms, or for a radius or a value that is not above zero.
    """
    if not atoms:
        raise EspError("There are no atoms to draw a surface around")
    if not where > 0 or not spacing > 0 or any(not atom[3] > 0 for atom in atoms):
        raise EspError("The radii of the atoms and the distance of the surface must be above zero")
    while True:
        vertices, faces = _mesh(atoms, where, spacing)
        if len(vertices) <= most:
            break
        spacing *= 1.5
    # At a corner the surface is a sphere around the closest atom, in radii
    largest = max(atom[3] for atom in atoms)
    boxes = _Boxes(atoms, where * largest + 1e-6)
    normals: List[Vector] = []
    for vertex in vertices:
        best, direction = math.inf, (0.0, 0.0, 1.0)
        centre = boxes._box(vertex)  # pylint: disable=protected-access
        for i in (centre[0] - 1, centre[0], centre[0] + 1):
            for j in (centre[1] - 1, centre[1], centre[1] + 1):
                for k in (centre[2] - 1, centre[2], centre[2] + 1):
                    for index in boxes._boxes.get((i, j, k), ()):  # pylint: disable=protected-access
                        atom = atoms[index]
                        d = (vertex[0] - atom[0], vertex[1] - atom[1], vertex[2] - atom[2])
                        length = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
                        if length / atom[3] < best and length > 0:
                            best = length / atom[3]
                            direction = (d[0] / length, d[1] / length, d[2] / length)
        normals.append(direction)
    return {"vertices": vertices, "faces": faces, "normals": normals, "spacing": spacing}


def interpolate(points: Sequence[Sequence[float]], values: Sequence[Sequence[float]],
                places: Sequence[Sequence[float]], neighbours: int = NEIGHBOURS,
                box: float = BOX) -> List[List[float]]:
    """!
    @brief The potential at places between the points where it is known.

    A straight line in each direction is put through the values at the
    points closest to the place, with the least squares of the differences,
    in which a point counts less the further away it is. The value of that
    line at the place is taken, unless it is outside the values at those
    points: a potential between points is between their potentials, and a
    line through points on one side of the place could give anything.
    @param points     The points where the potential is known, in Angstrom.
    @param values     One or more potentials, each with a value for every point.
    @param places     The places in Angstrom.
    @param neighbours The number of points that are used for a place.
    @param box        The size in Angstrom of the boxes in which the points are looked up.
    @return For each of the potentials its value at each place.
    @throws EspError without points, or if a potential has not a value for each point.
    """
    if not points:
        raise EspError("There are no points of the potential")
    if any(len(series) != len(points) for series in values):
        raise EspError("The potential does not have a value for each point")
    boxes = _Boxes(points, box)
    result: List[List[float]] = [[] for _ in values]
    for place in places:
        close = boxes.nearest(place, neighbours)
        # The weights fall to zero at the furthest of the points
        furthest = math.sqrt(close[-1][0]) if len(close) > 1 else 1.0
        weights: List[float] = []
        offsets: List[Vector] = []
        exact: Optional[int] = None
        for square, index in close:
            distance = math.sqrt(square)
            if distance < 1e-9:
                exact = index
                break
            weights.append(((furthest * 1.0001 - distance) / (furthest * distance)) ** 2)
            point = points[index]
            offsets.append((point[0] - place[0], point[1] - place[1], point[2] - place[2]))
        if exact is not None:
            for series, out in zip(values, result):
                out.append(series[exact])
            continue
        total = sum(weights)
        plane = _plane(weights, offsets) if len(close) >= 4 else None
        for series, out in zip(values, result):
            known = [series[index] for _, index in close]
            mean = sum(w * v for w, v in zip(weights, known)) / total
            value = mean
            if plane is not None:
                fitted = sum(row * v for row, v in zip(plane, known))
                if min(known) <= fitted <= max(known):
                    value = fitted
            out.append(value)
    return result


def _plane(weights: Sequence[float], offsets: Sequence[Vector]) -> Optional[List[float]]:
    """!
    @brief How much the value at each point counts in the value at the
    place of the line through the points, see interpolate().

    The line is v = c0 + c1 x + c2 y + c3 z with the place at the origin,
    so its value at the place is c0: the first row of the inverse of the
    matrix of the weighted least squares, times the weighted values.
    @param weights The weight of each point.
    @param offsets Where each point is from the place.
    @return The number to multiply the value at each point with, None if
    the points do not determine a line, such as points in one plane.
    """
    matrix = [[0.0] * 4 for _ in range(4)]
    for weight, (x, y, z) in zip(weights, offsets):
        basis = (1.0, x, y, z)
        for row in range(4):
            for column in range(4):
                matrix[row][column] += weight * basis[row] * basis[column]
    # Solve matrix * solution = (1, 0, 0, 0): the matrix is symmetric, so
    # the solution is the first row of its inverse
    size = max(matrix[m][m] for m in range(4))
    if not size > 0:
        return None
    work = [row[:] + [1.0 if n == 0 else 0.0] for n, row in enumerate(matrix)]
    for column in range(4):
        pivot = max(range(column, 4), key=lambda r, c=column: abs(work[r][c]))
        if abs(work[pivot][column]) < 1e-10 * size:
            return None
        work[column], work[pivot] = work[pivot], work[column]
        for row in range(column + 1, 4):
            factor = work[row][column] / work[column][column]
            for n in range(column, 5):
                work[row][n] -= factor * work[column][n]
    solution = [0.0] * 4
    for row in range(3, -1, -1):
        rest = work[row][4] - sum(work[row][n] * solution[n] for n in range(row + 1, 4))
        solution[row] = rest / work[row][row]
    return [weight * (solution[0] + solution[1] * x + solution[2] * y + solution[3] * z)
            for weight, (x, y, z) in zip(weights, offsets)]


def _numbers(value: Any, count: Optional[int] = None) -> Optional[List[float]]:
    """!
    @brief A list of numbers of a file, checked.
    @param value What the file has.
    @param count The number of numbers that it must have, None for any.
    @return The numbers, None if it is not such a list.
    """
    if not isinstance(value, list) or (count is not None and len(value) != count):
        return None
    for number in value:
        if isinstance(number, bool) or not isinstance(number, (int, float)) \
                or not math.isfinite(number):
            return None
    return [float(number) for number in value]


def _rounded(values: Sequence[float], digits: int) -> List[float]:
    """!
    @brief Numbers with the digits that a picture needs.
    @param values The numbers.
    @param digits The number of decimals.
    @return The rounded numbers.
    """
    return [round(value, digits) for value in values]


def calculation(molecule: Mapping[str, Any], told: Mapping[str, Any],
                mark: Optional[int] = None) -> Dict[str, Any]:
    """!
    @brief The surface with the potentials of one calculation.
    @param molecule The object "molecule" of the compound in the file of
    gentop -esp: its particles.
    @param told     The calculation in that file.
    @param mark     The place of a point of the quantum chemistry to tell
    about, None for none.
    @return What the browser draws: "datafile", "method" and "basisset" of
    the calculation, "atoms" with the element and x, y and z in Angstrom of
    each atom, "points" with the number of points, "unit" of the
    potentials, "rmsd" and "mse" of the potential of the force field
    against that of the quantum chemistry at the points, "level" with the
    distance of the surface in Van der Waals radii, and "surface" with
    "vertices" (x, y and z of each corner after each other, in Angstrom),
    "normals" (the same for the direction out of the surface), "faces" (the
    numbers of the corners of each triangle after each other), and "qm"
    and "act" with the potential at each corner. "at_points" has the
    points of the quantum chemistry themselves, such that the browser can
    tell about any of them without another calculation: "positions" (x, y
    and z of each point after each other, in Angstrom) and "qm" and "act"
    with the two potentials at each point. With a point to tell about also
    "marked": its "index", x, y and z in Angstrom, and "qm" and "act" with
    the two potentials at the point itself, the numbers of "at_points".
    @throws EspError if the file does not describe the calculation, or it
    does not have the point.
    """
    particles = molecule.get("particles") if isinstance(molecule, Mapping) else None
    coordinates = told.get("coordinates") if isinstance(told, Mapping) else None
    positions = coordinates.get("positions") if isinstance(coordinates, Mapping) else None
    where = told.get("points") if isinstance(told, Mapping) else None
    potential = told.get("potential") if isinstance(told, Mapping) else None
    if not isinstance(particles, list) or not isinstance(positions, list) \
            or len(particles) != len(positions) or not isinstance(where, Mapping) \
            or not isinstance(potential, Mapping):
        raise EspError("The file with the potential does not describe the calculation")
    atoms: List[Dict[str, Any]] = []
    spheres: List[Tuple[float, float, float, float]] = []
    for particle, position in zip(particles, positions):
        x = _numbers(position, 3)
        if not isinstance(particle, Mapping) or x is None:
            raise EspError("The file with the potential does not describe the particles")
        if particle.get("particletype") != "Atom":
            continue
        element = particle.get("element")
        atoms.append({"element": element if isinstance(element, str) else "X",
                      "x": round(x[0] * NM, 4), "y": round(x[1] * NM, 4), "z": round(x[2] * NM, 4)})
        spheres.append((x[0] * NM, x[1] * NM, x[2] * NM, radius(element)))
    listed = where.get("positions")
    if not isinstance(listed, list) or not listed or len(listed) > MAX_POINTS:
        raise EspError("The calculation has no points of the potential, or more than %d"
                       % MAX_POINTS)
    points: List[Vector] = []
    for position in listed:
        x = _numbers(position, 3)
        if x is None:
            raise EspError("The file with the potential does not describe the points")
        points.append((x[0] * NM, x[1] * NM, x[2] * NM))
    reference = _numbers(potential.get("qm"), len(points))
    forcefield = _numbers(potential.get("act"), len(points))
    if reference is None or forcefield is None or not atoms:
        raise EspError("The file with the potential does not have a value for each point")
    here = level(spheres, points)
    made = surface(spheres, here)
    on_surface = interpolate(points, [reference, forcefield], made["vertices"])

    def number(key: str) -> Optional[float]:
        """!
        @brief A number with a unit of the calculation.
        @param key The name of the number.
        @return The value, None if the file does not have it.
        """
        entry = told.get(key)
        value = entry.get("value") if isinstance(entry, Mapping) else None
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(value) else None

    unit = potential.get("unit")
    drawn = {"datafile": str(told.get("datafile") or ""), "method": str(told.get("method") or ""),
             "basisset": str(told.get("basisset") or ""), "atoms": atoms, "points": len(points),
             "unit": unit if isinstance(unit, str) else "", "rmsd": number("rmsd"),
             "mse": number("mse"), "level": round(here, 3),
             "surface": {"vertices": _rounded([c for vertex in made["vertices"] for c in vertex], 3),
                         "normals": _rounded([c for normal in made["normals"] for c in normal], 3),
                         "faces": [n for face in made["faces"] for n in face],
                         "qm": [float("%.4g" % value) for value in on_surface[0]],
                         "act": [float("%.4g" % value) for value in on_surface[1]]},
             "at_points": {"positions": _rounded([c for point in points for c in point], 4),
                           "qm": [float("%.6g" % value) for value in reference],
                           "act": [float("%.6g" % value) for value in forcefield]}}
    if mark is not None:
        if isinstance(mark, bool) or not isinstance(mark, int) or not 0 <= mark < len(points):
            raise EspError("The calculation has %d points of the potential, there is no point %s"
                           % (len(points), mark))
        told_at = drawn["at_points"]
        x, y, z = told_at["positions"][3 * mark:3 * mark + 3]
        drawn["marked"] = {"index": mark, "x": x, "y": y, "z": z,
                           "qm": told_at["qm"][mark], "act": told_at["act"][mark]}
    return drawn


def digest(data: Any, mark: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """!
    @brief What the browser draws of the file of gentop -esp.
    @param data The content of the file.
    @param mark A point of the quantum chemistry to tell about, None for
    none: "point" with its place among the points of a calculation, and
    "datafile" with the data file of that calculation, the first one of
    the compound if None.
    @return "name" with the name of the compound and "calculations" with
    the surface and the potentials of each of its calculations that has a
    potential, see calculation().
    @throws EspError if the file does not describe a compound, the
    compound has no potential, or it does not have the point.
    """
    listed = data.get("esp", {}).get("molecules") if isinstance(data, Mapping) \
        and isinstance(data.get("esp"), Mapping) else None
    if not isinstance(listed, list) or not listed or not isinstance(listed[0], Mapping):
        raise EspError("The program wrote no potential for the compound")
    compound = listed[0]
    molecule = compound.get("molecule")
    calculations = compound.get("calculations")
    if not isinstance(molecule, Mapping) or not isinstance(calculations, list) or not calculations:
        raise EspError("The molprop file has no electrostatic potential for this compound")
    which = None
    if mark is not None:
        datafile = mark.get("datafile")
        which = next((number for number, told in enumerate(calculations)
                      if datafile is None
                      or (isinstance(told, Mapping) and told.get("datafile") == datafile)), None)
        if which is None:
            raise EspError("The compound has no potential of the calculation %s" % (datafile,))
    return {"name": str(molecule.get("name") or ""),
            "calculations": [calculation(molecule, told,
                                         mark["point"] if mark is not None and number == which
                                         else None)
                             for number, told in enumerate(calculations)]}


def run_potential(run: Callable[..., Any], command: str, *, workdir: Any,
                  timeout: Optional[float] = None, stop: Any = None, **options: Any) -> Any:
    """!
    @brief Compute the potential of a force field at the points of the
    quantum chemistry with gentop, and make the surface with the potentials.
    @param run     The function that runs a command of alexandria, act.run.
    @param command The command of the task, gentop.
    @param workdir The directory of the job.
    @param timeout The time limit of the command.
    @param stop    The event that stops the job.
    @param options The options of gentop: the molprop file, the compound,
    the force field and the file for the potential. "mark" is not for
    gentop: a point to tell about, see digest(), None for none.
    @return The result of gentop, with as its data what digest() makes of
    the file with the potential.
    @throws EspError if there is no potential to show.
    """
    mark = options.pop("mark", None)
    result = run(command, workdir=workdir, timeout=timeout, stop=stop, **options)
    name = options.get("esp")
    path = Path(name) if isinstance(name, (str, os.PathLike)) else Path(ESP_FILE)
    if not path.is_absolute():
        path = Path(workdir) / path
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise EspError("The program wrote no potential for the compound") from exc
    return SimpleNamespace(data=digest(data, mark), files=result.files)
