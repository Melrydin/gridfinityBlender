"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_compartments.py."""

import importlib.util
from itertools import product
from pathlib import Path
import sys
import unittest

import bpy
import bmesh
from mathutils.bvhtree import BVHTree


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "gridfinity_compartment_test", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)


def hit(tree, point, direction):
    location, _, _, _ = tree.ray_cast(point, direction)
    if location is None:
        raise AssertionError(f"No surface from {point} in direction {direction}")
    return location


def height_at(tree, x, y):
    return hit(tree, (x, y, 0.1), (0, 0, -1)).z


class CompartmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        addon.register()

    @classmethod
    def tearDownClass(cls):
        addon.unregister()

    def setUp(self):
        for obj in list(bpy.context.scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        self.props = bpy.context.scene.gridfinity
        for key in list(self.props.keys()):
            del self.props[key]

    def assert_closed_bin(self, mesh):
        self.assertTrue(mesh.faces)
        self.assertTrue(all(face.calc_area() > 0 for face in mesh.faces))
        self.assertTrue(all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges))
        self.assertTrue(all(vert.is_manifold for vert in mesh.verts))
        self.assertGreater(mesh.calc_volume(signed=True), 0)
        visited = {next(iter(mesh.verts))}
        todo = list(visited)
        while todo:
            vertex = todo.pop()
            for edge in vertex.link_edges:
                other = edge.other_vert(vertex)
                if other not in visited:
                    visited.add(other)
                    todo.append(other)
        self.assertEqual(len(visited), len(mesh.verts))

    def test_equal_bays_share_wall_thickness_and_have_rounded_floors(self):
        for thickness, x_count, y_count in product((0.4, 1.2, 2.5), (1, 2), (1, 3)):
            if (x_count, y_count) == (1, 1):
                continue
            with self.subTest(thickness=thickness, divisions=(x_count, y_count)):
                mesh = addon.geometry.create_bin_mesh(
                    2,
                    2,
                    42,
                    thickness,
                    divisions_x=x_count,
                    divisions_y=y_count,
                )
                try:
                    self.assert_closed_bin(mesh)
                    tree = BVHTree.FromBMesh(mesh)
                    wall = thickness / 1000
                    outer = 0.04175
                    floor = 0.00475 + wall
                    span_x = (2 * outer - (x_count + 1) * wall) / x_count
                    span_y = (2 * outer - (y_count + 1) * wall) / y_count
                    for column, row in product(range(x_count), range(y_count)):
                        left = -outer + wall + column * (span_x + wall)
                        front = -outer + wall + row * (span_y + wall)
                        cx, cy = left + span_x / 2, front + span_y / 2
                        point = (cx, cy, floor + 0.003)
                        for direction, axis, expected in (
                            ((-1, 0, 0), 0, left),
                            ((1, 0, 0), 0, left + span_x),
                            ((0, -1, 0), 1, front),
                            ((0, 1, 0), 1, front + span_y),
                        ):
                            self.assertAlmostEqual(hit(tree, point, direction)[axis], expected, delta=0.000002)
                        self.assertAlmostEqual(height_at(tree, cx, cy), floor, places=6)
                        for px, py in (
                            (left + 0.0002, cy),
                            (left + span_x - 0.0002, cy),
                            (cx, front + 0.0002),
                            (cx, front + span_y - 0.0002),
                        ):
                            self.assertAlmostEqual(height_at(tree, px, py) - floor, 0.0004, delta=0.000008)
                    if x_count > 1 and y_count > 1:
                        divider_x = -outer + 1.5 * wall + span_x
                        divider_y = -outer + 1.5 * wall + span_y
                        self.assertAlmostEqual(height_at(tree, divider_x, divider_y), 0.04675, places=6)
                finally:
                    mesh.free()

    def test_defaults_and_both_hollow_bin_operators(self):
        self.assertEqual((self.props.divisions_x, self.props.divisions_y), (1, 1))
        self.props.x = self.props.y = 2
        self.props.divisions_x, self.props.divisions_y = 2, 3
        for operator, prefix in (
            (bpy.ops.gridfinity.create_bin, "Gridfinity_Box"),
            (bpy.ops.gridfinity.create_baseplate_with_bin, "Gridfinity_Complete_Box"),
        ):
            self.assertEqual(operator(), {"FINISHED"})
            obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith(prefix))
            mesh = bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                self.assert_closed_bin(mesh)
                tree = BVHTree.FromBMesh(mesh)
                self.assertAlmostEqual(height_at(tree, 0, 0), 0.042, places=6)
                self.assertAlmostEqual(height_at(tree, -0.02, 0), 0.0012, places=6)
            finally:
                mesh.free()

    def test_impossible_compartment_sizes_leave_no_baseplate(self):
        self.props.x = self.props.y = 1
        self.props.bin_wall_thickness = 2.5
        self.props.divisions_x = 20
        with self.assertRaisesRegex(RuntimeError, r"(?i)compartment"):
            bpy.ops.gridfinity.create_baseplate_with_bin()
        self.assertFalse(bpy.context.scene.objects)

    def test_rounding_does_not_cross_itself_near_narrow_corner_fins(self):
        mesh = addon.geometry.create_bin_mesh(1, 1, 25, 0.4, divisions_y=6)
        try:
            self.assert_closed_bin(mesh)
            mesh.faces.index_update()
            vertices = {face.index: set(face.verts) for face in mesh.faces}
            tree = BVHTree.FromBMesh(mesh)
            intersections = [
                (a, b) for a, b in tree.overlap(tree) if a < b and not vertices[a].intersection(vertices[b])
            ]
            self.assertFalse(intersections, "A floor fillet crosses another surface in a rounded corner")
        finally:
            mesh.free()

    def test_each_compartment_has_its_own_label_surface_and_half_depth_scoop(self):
        labels = []
        mesh = addon.geometry.create_bin_mesh(
            2,
            2,
            42,
            1.2,
            add_label_tab=True,
            use_scoop=True,
            divisions_x=2,
            divisions_y=3,
            label_surfaces=labels,
        )
        try:
            self.assert_closed_bin(mesh)
            self.assertEqual(len(labels), 6)
            tree = BVHTree.FromBMesh(mesh)
            for x, front in product((-0.02, 0.02), (-0.04055, -0.0131167, 0.0143167)):
                self.assertAlmostEqual(height_at(tree, x, front + 0.012), 0.00595, places=5)
                self.assertGreater(height_at(tree, x, front + 0.025), 0.02)
                self.assertGreater(height_at(tree, x, front + 0.004), 0.02)
        finally:
            mesh.free()

    def test_stacking_and_scoop_keep_the_dividers_and_cavity_closed(self):
        for stacking in (False, True):
            with self.subTest(stacking=stacking):
                mesh = addon.geometry.create_bin_mesh(
                    2,
                    2,
                    42,
                    1.2,
                    stacking,
                    use_scoop=True,
                    divisions_x=2,
                    divisions_y=3,
                )
                try:
                    self.assert_closed_bin(mesh)
                    tree = BVHTree.FromBMesh(mesh)
                    rim = 0.04675 - (0.0044 if stacking else 0)
                    self.assertAlmostEqual(height_at(tree, 0, 0), rim, places=6)
                    limit = 0.04175 - (0.0026 if stacking else 0.0012)
                    opening = (2 * limit - 0.0024) / 3
                    for x, row in product((-0.020, 0.020), range(3)):
                        front = -limit + row * (opening + 0.0012)
                        self.assertAlmostEqual(height_at(tree, x, front + opening * 0.45), 0.00595, places=6)
                        y = front + opening * 0.95
                        slope = height_at(tree, x, y)
                        self.assertGreater(slope, 0.025)
                        side = -0.001 if x < 0 else 0.001
                        self.assertGreaterEqual(height_at(tree, side, y), slope - 0.000005)
                    self.assertAlmostEqual(height_at(tree, 0, 0.0415), 0.04675, delta=0.0003)
                finally:
                    mesh.free()

    def test_label_tabs_and_text_are_generated_in_every_compartment(self):
        self.props.x = self.props.y = 2
        self.props.divisions_x, self.props.divisions_y = 2, 3
        self.props.bin_add_profile = True
        self.props.use_scoop = True
        volumes = []
        for enabled, text, style in (
            (False, "", "EMBOSSED"),
            (True, "", "EMBOSSED"),
            (True, "A", "EMBOSSED"),
            (True, "A", "DEBOSSED"),
        ):
            self.props.bin_add_label_tab = enabled
            self.props.label_text = text
            self.props.label_style = style
            self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
            obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith("Gridfinity_Box"))
            mesh = bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                self.assert_closed_bin(mesh)
                tree = BVHTree.FromBMesh(mesh)
                for x, front in product((-0.02, 0.02), (-0.03915, -0.01265, 0.01385)):
                    label_height = height_at(tree, x, front + 0.004)
                    if enabled:
                        self.assertGreater(label_height, 0.025)
                    else:
                        self.assertAlmostEqual(label_height, 0.0012, places=6)
                self.assertAlmostEqual(height_at(tree, 0, -0.02), 0.0376, places=6)
                volumes.append(mesh.calc_volume() * 1e9)
            finally:
                mesh.free()
                data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.meshes.remove(data)
        self.assertGreater(volumes[1], volumes[0])
        self.assertGreater(volumes[2], volumes[1] + 4)
        self.assertLess(volumes[3], volumes[1] - 4)

    def test_individual_text_can_be_assigned_without_a_default_label(self):
        self.props.x = self.props.y = 2
        self.props.divisions_x, self.props.divisions_y = 2, 2
        self.props.bin_add_label_tab = True
        self.props.label_style = "EMBOSSED"
        counts = []
        samples = []
        for text in ("", "A"):
            self.props.label_column = 2
            self.props.label_row = 2
            self.props.compartment_label_text = text
            self.props.label_column = 1
            self.assertEqual(self.props.compartment_label_text, "")
            self.props.label_column = 2
            self.assertEqual(self.props.compartment_label_text, text)
            self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
            obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith("Gridfinity_Box"))
            mesh = bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                self.assert_closed_bin(mesh)
                counts.append(len(mesh.verts))
                samples.append({tuple(v.co) for v in mesh.verts if v.co.x > 0.005 and v.co.y > 0.001})
            finally:
                mesh.free()
                data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.meshes.remove(data)
        self.assertGreater(counts[1], counts[0])
        self.assertTrue(samples[1] - samples[0])

    def test_corner_compartments_without_a_flat_front_also_get_a_label(self):
        labels = []
        mesh = addon.geometry.create_bin_mesh(
            1,
            1,
            25,
            0.4,
            add_label_tab=True,
            use_scoop=True,
            divisions_x=6,
            divisions_y=1,
            label_surfaces=labels,
        )
        try:
            self.assert_closed_bin(mesh)
            self.assertEqual({label.compartment for label in labels}, {(x, 1) for x in range(1, 7)})
        finally:
            mesh.free()

    def test_label_tabs_are_level_and_reach_both_side_walls(self):
        cases = [
            (stacking, divisions, 42, 1.2, 0.04135 if stacking else 0.04575)
            for stacking, divisions in product((False, True), ((1, 1), (2, 3), (6, 1)))
        ]
        cases.append((True, (1, 1), 7, 2.5, 0.007325))
        for stacking, divisions, height, thickness, top in cases:
            with self.subTest(stacking=stacking, divisions=divisions, height=height):
                width = 2 if divisions == (2, 3) else 1
                kwargs = dict(
                    add_profile=stacking,
                    divisions_x=divisions[0],
                    divisions_y=divisions[1],
                )
                labels = []
                base = addon.geometry.create_bin_mesh(width, 2, height, thickness, **kwargs)
                mesh = addon.geometry.create_bin_mesh(
                    width,
                    2,
                    height,
                    thickness,
                    add_label_tab=True,
                    label_surfaces=labels,
                    **kwargs,
                )
                try:
                    self.assert_closed_bin(mesh)
                    self.assertEqual(len(labels), divisions[0] * divisions[1])
                    before, after = BVHTree.FromBMesh(base), BVHTree.FromBMesh(mesh)
                    for label in labels:
                        self.assertAlmostEqual(label.top, top, places=6)
                        for fraction in (0.50, 0.80):
                            y = label.wall + label.depth * fraction
                            center = (label.left + label.right) / 2
                            for side in (-1, 1):
                                x = hit(before, (center, y, top), (side, 0, 0)).x - side * 0.00015
                                self.assertAlmostEqual(height_at(after, x, y), top, places=6)
                finally:
                    base.free()
                    mesh.free()

    def test_long_embossed_text_stays_attached_in_a_small_front_compartment(self):
        self.props.x = self.props.y = 1
        self.props.divisions_x, self.props.divisions_y = 2, 1
        self.props.gridfinity_z = 1
        self.props.bin_wall_thickness = 0.4
        self.props.bin_add_label_tab = True
        self.props.label_style = "EMBOSSED"
        volumes = []
        for text in ("", "Hello World"):
            self.props.label_text = text
            self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
            obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith("Gridfinity_Box"))
            mesh = bmesh.new()
            try:
                mesh.from_mesh(obj.data)
                self.assert_closed_bin(mesh)
                volumes.append(mesh.calc_volume() * 1e9)
            finally:
                mesh.free()
                data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.meshes.remove(data)
        self.assertGreater(volumes[1], volumes[0])


if __name__ == "__main__":
    if not unittest.main(argv=[__file__], exit=False).result.wasSuccessful():
        raise RuntimeError("Gridfinity compartment tests failed")
