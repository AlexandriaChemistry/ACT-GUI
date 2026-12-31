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
@brief Tests of the surface around a compound and the electrostatic
potential on it.
"""
import json
import math
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from act_gui import esp

## Water in Angstrom, with the radius of each atom, and charges that add up to zero
WATER = [(0.0, 0.0, 0.1173, 1.52), (0.0, 0.7572, -0.4692, 1.20), (0.0, -0.7572, -0.4692, 1.20)]
CHARGES = [-0.8, 0.4, 0.4]
## Coulomb's constant in kJ/mol e with distances in Angstrom
COULOMB = 1389.35


def layers(atoms, factors=(1.4, 1.6, 1.8, 2.0), count=120):
    """!
    @brief Points around a compound as programs for quantum chemistry make
    them for a fit of the charges: on spheres around the atoms, at a few
    times their radius, without those that are closer to another atom.
    @param atoms   The atoms: x, y, z and radius.
    @param factors The sizes of the spheres, in radii.
    @param count   The number of points on each sphere.
    @return The points.
    """
    points = []
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for factor in factors:
        for x, y, z, size in atoms:
            for n in range(count):
                height = 1.0 - 2.0 * (n + 0.5) / count
                wide = math.sqrt(1.0 - height * height)
                point = (x + factor * size * wide * math.cos(golden * n),
                         y + factor * size * wide * math.sin(golden * n),
                         z + factor * size * height)
                if all(math.dist(point, other[:3]) >= factor * other[3] - 1e-9 for other in atoms):
                    points.append(point)
    return points


def potential(place, atoms=None, charges=None):
    """!
    @brief The potential of point charges on the atoms.
    @param place   Where.
    @param atoms   The atoms, those of water if None.
    @param charges Their charges, those of water if None.
    @return The potential in kJ/mol e.
    """
    atoms = WATER if atoms is None else atoms
    charges = CHARGES if charges is None else charges
    return COULOMB * sum(q / math.dist(place, atom[:3]) for q, atom in zip(charges, atoms))


def scaled(place, atoms):
    """!
    @brief The distance to the closest atom in radii of that atom.
    @param place Where.
    @param atoms The atoms.
    @return The distance.
    """
    return min(math.dist(place, atom[:3]) / atom[3] for atom in atoms)


def edges(faces):
    """!
    @brief How often each edge of a surface is used.
    @param faces The triangles.
    @return The number of triangles of each edge.
    """
    count = Counter()
    for a, b, c in faces:
        for edge in ((a, b), (b, c), (c, a)):
            count[tuple(sorted(edge))] += 1
    return count


def told(points=None, shell=True):
    """!
    @brief What gentop -esp writes for water, with the potential of its
    point charges as that of the quantum chemistry and half of it as that
    of the force field.
    @param points The points in Angstrom, those of layers() if None.
    @param shell  Whether the oxygen has a shell.
    @return The content of the file.
    """
    points = layers(WATER) if points is None else points
    particles = [{"name": name, "element": name, "particletype": "Atom", "charge": q}
                 for name, q in zip("OHH", CHARGES)]
    positions = [[c / 10 for c in atom[:3]] for atom in WATER]
    if shell:
        particles.append({"name": "Os", "element": "O", "particletype": "Shell", "charge": -1.0,
                          "parents": [0]})
        positions.append([0.0, 0.0, 0.012])
    values = [potential(point) for point in points]
    return {"esp": {"molecules": [{
        "molecule": {"name": "water", "particles": particles},
        "calculations": [{
            "datafile": "water.log", "method": "B3LYP", "basisset": "aug-cc-pVTZ",
            "coordinates": {"unit": "nm", "positions": positions},
            "points": {"count": len(points), "unit": "nm",
                       "positions": [[c / 10 for c in point] for point in points]},
            "potential": {"unit": "kJ/mol e", "qm": values, "act": [0.5 * v for v in values]},
            "rmsd": {"value": 12.5, "unit": "kJ/mol e"},
            "mse": {"value": -1.5, "unit": "kJ/mol e"}}]}]}}


class SurfaceTest(unittest.TestCase):
    """!
    @brief The surface around a compound.
    """

    def test_radii(self):
        """!
        @brief The radius of an element, and of what is no element.
        """
        self.assertEqual((1.2, 1.7, 1.52), (esp.radius("H"), esp.radius("C"), esp.radius("O")))
        for unknown in ("Xx", "", None, 8):
            self.assertEqual(esp.DEFAULT_RADIUS, esp.radius(unknown))

    def test_level_is_the_middle_of_the_points(self):
        """!
        @brief The surface is as far from the atoms as the middle one of
        the points, within limits.
        """
        points = layers(WATER)
        here = esp.level(WATER, points)
        distances = sorted(scaled(point, WATER) for point in points)
        self.assertTrue(1.4 < here < 2.0, here)
        self.assertLessEqual(abs(sum(d < here for d in distances) - sum(d > here for d in distances)),
                             1 + sum(d == here for d in distances))
        # One atom with points at one and three radii: in between
        atom = [(0.0, 0.0, 0.0, 2.0)]
        self.assertAlmostEqual(2.0, esp.level(atom, [(2.0, 0, 0), (0, 6.0, 0)]))
        self.assertAlmostEqual(1.5, esp.level(atom, [(3.0, 0, 0)]))
        # Not closer than the atoms are large, and not far away
        self.assertEqual(esp.MIN_LEVEL, esp.level(atom, [(0.5, 0, 0)]))
        self.assertEqual(esp.MAX_LEVEL, esp.level(atom, [(50.0, 0, 0)]))
        for atoms, where in (([], points), (WATER, [])):
            with self.assertRaises(esp.EspError):
                esp.level(atoms, where)

    def test_surface_is_closed_and_where_it_should_be(self):
        """!
        @brief The surface around water has no holes, is at the distance
        that was asked for, and its triangles and directions point outward.
        """
        made = esp.surface(WATER, 1.7)
        vertices, faces, normals = made["vertices"], made["faces"], made["normals"]
        self.assertEqual(esp.SPACING, made["spacing"])
        self.assertGreater(len(vertices), 1000)
        self.assertEqual(len(vertices), len(normals))
        used = edges(faces)
        # Each edge between two triangles, and one piece without handles
        self.assertEqual({2}, set(used.values()))
        self.assertEqual(2, len(vertices) - len(used) + len(faces))
        self.assertEqual(set(range(len(vertices))), {n for face in faces for n in face})
        for vertex, normal in zip(vertices, normals):
            # The distance changes in a straight line within a cube, which
            # it does not where the spheres of two atoms meet
            self.assertAlmostEqual(1.7, scaled(vertex, WATER), delta=0.08)
            self.assertAlmostEqual(1.0, math.hypot(*normal), places=6)
            closest = min(WATER, key=lambda atom: math.dist(vertex, atom[:3]) / atom[3])
            outward = [vertex[m] - closest[m] for m in range(3)]
            self.assertGreater(sum(n * o for n, o in zip(normal, outward)), 0)
        for a, b, c in faces:
            u = [vertices[b][m] - vertices[a][m] for m in range(3)]
            v = [vertices[c][m] - vertices[a][m] for m in range(3)]
            cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            # Seen from outside against the clock: along the direction at a corner
            self.assertGreater(sum(cross[m] * normals[a][m] for m in range(3)), -1e-9)

    def test_surface_of_one_atom_is_a_sphere(self):
        """!
        @brief Around one atom the surface is a sphere of the right size.
        """
        made = esp.surface([(1.0, -2.0, 0.5, 1.5)], 2.0)
        vertices, faces = made["vertices"], made["faces"]
        area = 0.0
        for a, b, c in faces:
            u = [vertices[b][m] - vertices[a][m] for m in range(3)]
            v = [vertices[c][m] - vertices[a][m] for m in range(3)]
            area += 0.5 * math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2],
                                     u[0] * v[1] - u[1] * v[0])
        self.assertAlmostEqual(4 * math.pi * 9.0, area, delta=0.02 * 4 * math.pi * 9.0)
        for vertex in vertices:
            self.assertAlmostEqual(3.0, math.dist(vertex, (1.0, -2.0, 0.5)), delta=0.02)

    def test_surface_of_atoms_far_apart(self):
        """!
        @brief Two atoms far from each other have a surface each.
        """
        made = esp.surface([(0.0, 0.0, 0.0, 1.5), (12.0, 0.0, 0.0, 1.2)], 1.5)
        used = edges(made["faces"])
        self.assertEqual({2}, set(used.values()))
        self.assertEqual(4, len(made["vertices"]) - len(used) + len(made["faces"]))

    def test_large_surface_gets_larger_cubes(self):
        """!
        @brief A surface with too many corners is made with larger cubes.
        """
        fine = esp.surface(WATER, 1.7)
        coarse = esp.surface(WATER, 1.7, most=len(fine["vertices"]) // 3)
        self.assertGreater(coarse["spacing"], fine["spacing"])
        self.assertLessEqual(len(coarse["vertices"]), len(fine["vertices"]) // 3)
        self.assertEqual({2}, set(edges(coarse["faces"]).values()))

    def test_surface_needs_atoms_with_a_size(self):
        """!
        @brief No surface without atoms, or with a radius or a distance of zero.
        """
        for atoms, where, spacing in (([], 1.7, 0.3), ([(0, 0, 0, 0.0)], 1.7, 0.3),
                                      (WATER, 0.0, 0.3), (WATER, 1.7, 0.0),
                                      ([(0, 0, 0, -1.0)], 1.7, 0.3)):
            with self.assertRaises(esp.EspError):
                esp.surface(atoms, where, spacing)


class InterpolationTest(unittest.TestCase):
    """!
    @brief The potential between the points where it is known.
    """

    def test_straight_line_is_exact(self):
        """!
        @brief A potential that changes in a straight line is found exactly
        between the points.
        """
        points = [(x * 0.7, y * 0.7, z * 0.7) for x in range(5) for y in range(5) for z in range(5)]

        def line(p):
            return 3.0 - 2.0 * p[0] + 0.5 * p[1] + 4.0 * p[2]
        places = [(1.05, 1.3, 0.9), (2.0, 0.4, 1.7), (1.4, 1.4, 1.4)]
        found = esp.interpolate(points, [[line(p) for p in points]], places)[0]
        for place, value in zip(places, found):
            self.assertAlmostEqual(line(place), value, places=8)

    def test_at_a_point_it_is_the_value_there(self):
        """!
        @brief At a point the potential is that of the point, and with a
        few points it is between theirs.
        """
        points = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        values = [1.0, 5.0, -3.0]
        self.assertEqual([[5.0, 1.0]], esp.interpolate(points, [values], [points[1], points[0]]))
        between = esp.interpolate(points, [values], [(0.3, 0.3, 0.2), (9.0, 9.0, 9.0)])[0]
        for value in between:
            self.assertTrue(-3.0 <= value <= 5.0, value)
        # One point: its value everywhere
        self.assertEqual([[2.5]], esp.interpolate([(1.0, 1.0, 1.0)], [[2.5]], [(4.0, 0.0, 0.0)]))
        # Points in one plane determine no line through space: their mean
        flat = [(x, y, 0.0) for x in range(4) for y in range(4)]
        found = esp.interpolate(flat, [[float(x) for x, _, _ in flat]], [(1.5, 1.5, 0.3)])[0][0]
        self.assertAlmostEqual(1.5, found, places=6)

    def test_never_outside_the_values_of_the_points(self):
        """!
        @brief A place next to all points does not get a potential beyond theirs.
        """
        points = [(x * 0.5, y * 0.5, z * 0.5) for x in range(3) for y in range(3) for z in range(3)]
        values = [10.0 * p[0] for p in points]
        found = esp.interpolate(points, [values], [(5.0, 0.5, 0.5), (-5.0, 0.5, 0.5)])[0]
        self.assertTrue(0.0 <= found[1] <= found[0] <= 10.0, found)

    def test_several_potentials_at_once(self):
        """!
        @brief Each potential is interpolated the same way, such that the
        difference of two is the interpolated difference.
        """
        points = layers(WATER)
        first = [potential(p) for p in points]
        second = [math.sin(p[0]) + p[1] * p[2] for p in points]
        places = esp.surface(WATER, 1.7, spacing=0.6)["vertices"][:50]
        both = esp.interpolate(points, [first, second, [a - b for a, b in zip(first, second)]], places)
        self.assertEqual([3, 50], [len(both), len(both[0])])
        alone = esp.interpolate(points, [second], places)[0]
        self.assertEqual(alone, both[1])
        # Unless one of them was kept between the values of the points
        close = sum(abs(a - b - c) < 1e-6 for a, b, c in zip(*both))
        self.assertGreater(close, 40)

    def test_potential_of_charges_on_the_surface(self):
        """!
        @brief The potential of the charges of water on the surface through
        the middle of the points is found within a few percent.
        """
        points = layers(WATER)
        made = esp.surface(WATER, esp.level(WATER, points))
        exact = [potential(vertex) for vertex in made["vertices"]]
        found = esp.interpolate(points, [[potential(p) for p in points]], made["vertices"])[0]
        size = math.sqrt(sum(v * v for v in exact) / len(exact))
        error = math.sqrt(sum((a - b) ** 2 for a, b in zip(found, exact)) / len(exact))
        self.assertGreater(size, 20)
        self.assertLess(error, 0.05 * size)
        self.assertLess(max(abs(a - b) for a, b in zip(found, exact)), 0.3 * size)

    def test_wrong_input(self):
        """!
        @brief No points, or not a value for each point.
        """
        with self.assertRaises(esp.EspError):
            esp.interpolate([], [[]], [(0, 0, 0)])
        with self.assertRaises(esp.EspError):
            esp.interpolate([(0, 0, 0), (1, 0, 0)], [[1.0]], [(0, 0, 0)])


class DigestTest(unittest.TestCase):
    """!
    @brief What the browser gets of the file of gentop -esp.
    """

    def test_surface_with_both_potentials(self):
        """!
        @brief The atoms in Angstrom without the shells, the surface, and
        the two potentials at its corners.
        """
        made = esp.digest(told())
        self.assertEqual("water", made["name"])
        self.assertEqual(1, len(made["calculations"]))
        found = made["calculations"][0]
        self.assertEqual(("water.log", "B3LYP", "aug-cc-pVTZ", "kJ/mol e", 12.5, -1.5),
                         (found["datafile"], found["method"], found["basisset"], found["unit"],
                          found["rmsd"], found["mse"]))
        # The shell is no atom
        self.assertEqual([{"element": "O", "x": 0.0, "y": 0.0, "z": 0.1173},
                          {"element": "H", "x": 0.0, "y": 0.7572, "z": -0.4692},
                          {"element": "H", "x": 0.0, "y": -0.7572, "z": -0.4692}], found["atoms"])
        self.assertEqual(len(layers(WATER)), found["points"])
        self.assertTrue(1.4 < found["level"] < 2.0)
        surface = found["surface"]
        corners = len(surface["vertices"]) // 3
        self.assertGreater(corners, 1000)
        self.assertEqual((3 * corners, corners, corners),
                         (len(surface["normals"]), len(surface["qm"]), len(surface["act"])))
        self.assertEqual(0, len(surface["faces"]) % 3)
        self.assertEqual(corners - 1, max(surface["faces"]))
        for n in range(0, corners, 7):
            vertex = surface["vertices"][3 * n:3 * n + 3]
            self.assertAlmostEqual(found["level"], scaled(vertex, WATER), delta=0.08)
            self.assertAlmostEqual(potential(vertex), surface["qm"][n], delta=12)
            # Rounded, which keeps the half within a hair
            self.assertAlmostEqual(0.5 * surface["qm"][n], surface["act"][n],
                                   delta=1e-3 * abs(surface["qm"][n]) + 1e-3)
        # Negative at the oxygen, positive at the hydrogens
        top = max(range(corners), key=lambda n: surface["vertices"][3 * n + 2])
        bottom = min(range(corners), key=lambda n: surface["vertices"][3 * n + 2])
        self.assertLess(surface["qm"][top], -50)
        self.assertGreater(surface["qm"][bottom], 50)
        # It goes to the browser as it is
        self.assertLess(len(json.dumps(made)), 2e6)

    def test_what_is_no_potential(self):
        """!
        @brief A file without compound, a compound without calculations, and
        a calculation that is not complete are told.
        """
        def broken(change):
            data = told(shell=False)
            change(data["esp"]["molecules"][0])
            return data
        calc = lambda compound: compound["calculations"][0]  # noqa: E731
        cases = [
            None, {}, {"esp": {}}, {"esp": {"molecules": []}}, {"esp": {"molecules": ["water"]}},
            broken(lambda c: c.update(calculations=[])),
            broken(lambda c: c.pop("molecule")),
            broken(lambda c: c["molecule"].update(particles=c["molecule"]["particles"][:2])),
            broken(lambda c: calc(c)["points"].update(positions=[])),
            broken(lambda c: calc(c)["points"]["positions"].__setitem__(0, [0.1, 0.2])),
            broken(lambda c: calc(c)["points"]["positions"].__setitem__(0, [0.1, 0.2, "x"])),
            broken(lambda c: calc(c)["potential"].update(qm=calc(c)["potential"]["qm"][:-1])),
            broken(lambda c: calc(c)["potential"]["act"].__setitem__(3, float("nan"))),
            broken(lambda c: calc(c)["potential"]["act"].__setitem__(3, True)),
            broken(lambda c: calc(c).pop("potential")),
            broken(lambda c: calc(c)["coordinates"]["positions"].__setitem__(1, [0.0, None, 0.0])),
            broken(lambda c: [p.update(particletype="Shell") for p in c["molecule"]["particles"]]),
        ]
        for data in cases:
            with self.assertRaises(esp.EspError, msg=str(data)[:200]):
                esp.digest(data)
        with self.assertRaisesRegex(esp.EspError, "no electrostatic potential for this compound"):
            esp.digest(cases[5])
        # Without the numbers of the comparison the surface is made all the same
        data = broken(lambda c: (calc(c).pop("rmsd"), calc(c)["mse"].update(value="much")))
        found = esp.digest(data)["calculations"][0]
        self.assertEqual((None, None), (found["rmsd"], found["mse"]))

    def test_a_point_that_is_told_about(self):
        """!
        @brief One of the points of the quantum chemistry with its place
        and the two potentials there, as they are and not interpolated.
        """
        data = told()
        where = data["esp"]["molecules"][0]["calculations"][0]
        for mark in ({"point": 17, "datafile": "water.log"}, {"point": 17, "datafile": None},
                     {"point": 17}):
            found = esp.digest(data, mark)["calculations"][0]
            marked = found["marked"]
            self.assertEqual(17, marked["index"])
            point = [10 * c for c in where["points"]["positions"][17]]
            for axis, value in zip("xyz", point):
                self.assertAlmostEqual(value, marked[axis], places=3)
            self.assertAlmostEqual(potential(point), marked["qm"], delta=1e-4 * abs(marked["qm"]))
            self.assertAlmostEqual(0.5 * marked["qm"], marked["act"], delta=1e-4 * abs(marked["qm"]))
            # The rest is what it is without
            self.assertEqual(esp.digest(data)["calculations"][0],
                             {key: value for key, value in found.items() if key != "marked"})
            # The point is one of the points that are all told, such that
            # the page can tell about another one without a calculation
            every = found["at_points"]
            self.assertEqual(marked, {"index": 17, "x": every["positions"][51],
                                      "y": every["positions"][52], "z": every["positions"][53],
                                      "qm": every["qm"][17], "act": every["act"][17]})
        every = esp.digest(data)["calculations"][0]["at_points"]
        count = len(where["points"]["positions"])
        self.assertEqual((3 * count, count, count),
                         (len(every["positions"]), len(every["qm"]), len(every["act"])))
        for number in (0, count // 2, count - 1):
            for axis in range(3):
                self.assertAlmostEqual(10 * where["points"]["positions"][number][axis],
                                       every["positions"][3 * number + axis], places=3)
            self.assertAlmostEqual(where["potential"]["qm"][number], every["qm"][number],
                                   delta=1e-5 * abs(every["qm"][number]))
            self.assertAlmostEqual(where["potential"]["act"][number], every["act"][number],
                                   delta=1e-5 * abs(every["act"][number]))
        self.assertNotIn("marked", esp.digest(data)["calculations"][0])
        last = len(where["points"]["positions"]) - 1
        self.assertEqual(last, esp.digest(data, {"point": last})["calculations"][0]["marked"]["index"])
        for mark, message in (({"point": last + 1}, "there is no point"),
                              ({"point": -1}, "there is no point"),
                              ({"point": True}, "there is no point"),
                              ({"point": "3"}, "there is no point"),
                              ({"point": 3, "datafile": "other.log"}, "no potential of the calculation")):
            with self.assertRaisesRegex(esp.EspError, message, msg=str(mark)):
                esp.digest(data, mark)
        # Of two calculations the one with the data file
        second = dict(where, datafile="second.log")
        data["esp"]["molecules"][0]["calculations"].append(second)
        both = esp.digest(data, {"point": 5, "datafile": "second.log"})["calculations"]
        self.assertEqual([False, True], ["marked" in found for found in both])
        both = esp.digest(data, {"point": 5})["calculations"]
        self.assertEqual([True, False], ["marked" in found for found in both])

    def test_too_many_points(self):
        """!
        @brief A calculation with more points than the limit is refused.
        """
        most = esp.MAX_POINTS
        esp.MAX_POINTS = 100
        try:
            with self.assertRaisesRegex(esp.EspError, "more than 100"):
                esp.digest(told())
        finally:
            esp.MAX_POINTS = most


class RunTest(unittest.TestCase):
    """!
    @brief gentop is run and its file becomes the result.
    """

    def test_file_of_gentop_is_the_result(self):
        """!
        @brief The runner gives gentop its options and reads the file with
        the potential from the directory of the job.
        """
        calls = []

        def run(command, *, workdir, timeout=None, stop=None, **options):
            calls.append((command, options, timeout, stop))
            if options.get("write", True):
                (Path(workdir) / "esp.json").write_text(json.dumps(told()), encoding="utf-8")
            return SimpleNamespace(data=None, files={"esp": [Path(workdir) / "esp.json"]})
        with tempfile.TemporaryDirectory() as tmp:
            result = esp.run_potential(run, "gentop", workdir=tmp, timeout=5, stop="event",
                                       ff="ff.xml", esp=Path(tmp) / "esp.json")
            self.assertEqual("water", result.data["name"])
            self.assertEqual([Path(tmp) / "esp.json"], result.files["esp"])
            self.assertEqual(("gentop", 5, "event"), (calls[0][0], calls[0][2], calls[0][3]))
            self.assertEqual("ff.xml", calls[0][1]["ff"])
            # By its name in the directory of the job as well
            self.assertEqual("water", esp.run_potential(run, "gentop", workdir=tmp,
                                                        esp="esp.json").data["name"])
            # The point to tell about is not an option of the program
            result = esp.run_potential(run, "gentop", workdir=tmp, esp="esp.json",
                                       mark={"point": 2, "datafile": "water.log"})
            self.assertNotIn("mark", calls[-1][1])
            self.assertEqual(2, result.data["calculations"][0]["marked"]["index"])
        with tempfile.TemporaryDirectory() as tmp:
            # A program that wrote nothing, or something else
            with self.assertRaisesRegex(esp.EspError, "wrote no potential"):
                esp.run_potential(run, "gentop", workdir=tmp, write=False)
            (Path(tmp) / "esp.json").write_text("{ not json", encoding="utf-8")
            with self.assertRaisesRegex(esp.EspError, "wrote no potential"):
                esp.run_potential(run, "gentop", workdir=tmp, write=False)


if __name__ == "__main__":
    unittest.main()
