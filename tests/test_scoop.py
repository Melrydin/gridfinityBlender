"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_scoop.py."""

import importlib.util
import sys
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "gridfinity_scoop_test", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)


def surface_height(tree, x, y):
    hit, _, _, _ = tree.ray_cast(Vector((x, y, 1)), Vector((0, 0, -1)))
    if hit is None:
        raise AssertionError(f"No surface at {(x, y)}")
    return hit.z


class ScoopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        addon.register()

    @classmethod
    def tearDownClass(cls):
        addon.unregister()

    def setUp(self):
        bpy.ops.object.select_all(action="SELECT")
        bpy.ops.object.delete()
        self.props = bpy.context.scene.gridfinity
        for key in list(self.props.keys()):
            del self.props[key]

    def assert_closed(self, bm):
        self.assertTrue(bm.faces)
        self.assertTrue(all(face.calc_area() > 0 for face in bm.faces))
        self.assertTrue(all(edge.is_manifold and edge.is_contiguous for edge in bm.edges))
        self.assertTrue(all(vertex.is_manifold for vertex in bm.verts))
        self.assertGreater(bm.calc_volume(signed=True), 0)
        reached = {next(iter(bm.verts))}
        pending = list(reached)
        while pending:
            vert = pending.pop()
            for edge in vert.link_edges:
                neighbor = edge.other_vert(vert)
                if neighbor not in reached:
                    reached.add(neighbor)
                    pending.append(neighbor)
        self.assertEqual(len(reached), len(bm.verts))

    def test_scoop_stops_submitting_faces_ahead_of_finished_slices(self):
        geometry = addon.geometry
        bisect = geometry._bisect_faces
        planes = []

        def check_slice(bm, faces, point, normal, **kwargs):
            plane = point[1]
            planes.append(plane)
            for face in faces:
                self.assertGreaterEqual(
                    max(vert.co.y for vert in face.verts),
                    plane - geometry.SCOOP_CUT_TOLERANCE,
                )
            return bisect(bm, faces, point, normal, **kwargs)

        with patch.object(geometry, "_bisect_faces", side_effect=check_slice):
            mesh = geometry.create_bin_mesh(1, 1, 42, 1.2, use_scoop=True)
        try:
            self.assert_closed(mesh)
            self.assertGreater(len(planes), 1)
            self.assertEqual(planes, sorted(planes))
        finally:
            mesh.free()

    def test_scoop_covers_the_floor_without_side_channels(self):
        for width, depth, height, stacking in ((1, 1, 14, False), (1, 4, 42, True), (3, 2, 84, False)):
            with self.subTest(width=width, depth=depth, height=height, stacking=stacking):
                mesh = addon.geometry.create_bin_mesh(width, depth, height, 1.2, stacking, use_scoop=True)
                plain = addon.geometry.create_bin_mesh(width, depth, height, 1.2, stacking)
                try:
                    self.assert_closed(mesh)
                    tree = BVHTree.FromBMesh(mesh)
                    original = BVHTree.FromBMesh(plain)
                    inset = 0.0026 if stacking else 0.0012
                    half_width = (0.042 * width - 0.0005) / 2 - inset
                    rear = (0.042 * depth - 0.0005) / 2 - inset
                    floor = 0.00595

                    # Near the two side walls the surface may round upwards,
                    # but must never dip below the same section at the center.
                    self.assertAlmostEqual(surface_height(tree, 0, -rear * 0.5), floor, places=6)
                    for y in (rear * 0.5, rear * 0.8, rear * 0.94):
                        center = surface_height(tree, 0, y)
                        self.assertGreater(center, floor + 0.0002)
                        for offset in range(1, 100):
                            x = half_width * offset / 100
                            for side in (-1, 1):
                                # The rounded corners have no material outside the original outline.
                                if original.ray_cast((side * x, y, 1), (0, 0, -1))[0] is None:
                                    continue
                                with self.subTest(y=y, x=side * x):
                                    self.assertGreaterEqual(
                                        surface_height(tree, side * x, y),
                                        center - 0.000015,
                                        "Scoop has a low channel alongside the rear ramp",
                                    )
                finally:
                    mesh.free()
                    plain.free()

    def test_scoop_corner_is_level_with_the_same_floor_section(self):
        mesh = addon.geometry.create_bin_mesh(2, 1, 600.4, 0.4, use_scoop=True)
        try:
            tree = BVHTree.FromBMesh(mesh)
            center = surface_height(tree, 0, 0.018722)
            for x in (-0.037215, 0.037215):
                self.assertGreaterEqual(surface_height(tree, x, 0.018722), center - 0.000005)
        finally:
            mesh.free()

    def test_scoop_is_a_deep_bowl_with_increasing_slope(self):
        mesh = addon.geometry.create_bin_mesh(1, 1, 42, 1.2, use_scoop=True)
        try:
            tree = BVHTree.FromBMesh(mesh)
            floor, rim = 0.00595, 0.04675
            start, rear = 0, 0.01955
            heights = [
                surface_height(tree, 0, start + (rear - start) * fraction) for fraction in (0, 0.25, 0.5, 0.75, 0.98)
            ]
            self.assertLess(heights[2], floor + (rim - floor) * 0.2)
            self.assertAlmostEqual(surface_height(tree, 0, -0.009), floor, places=6)
            self.assertGreater(heights[-1], floor + (rim - floor) * 0.75)
            slopes = [
                (b - a) / step for a, b, step in zip(heights, heights[1:], (0.25, 0.25, 0.25, 0.23), strict=False)
            ]
            self.assertTrue(all(b > a > 0 for a, b in zip(slopes, slopes[1:], strict=False)))
        finally:
            mesh.free()

    def test_scoop_reaches_rear_rim_and_blends_into_the_side_fillets(self):
        for depth, height, stacking in product((1, 4), (7, 42, 84), (False, True)):
            with self.subTest(depth=depth, height=height, stacking=stacking):
                baseline = addon.geometry.create_bin_mesh(1, depth, height, 1.2, stacking)
                scoop = addon.geometry.create_bin_mesh(1, depth, height, 1.2, stacking, use_scoop=True)
                try:
                    self.assert_closed(scoop)
                    before, after = BVHTree.FromBMesh(baseline), BVHTree.FromBMesh(scoop)
                    floor = 0.00595
                    rear = (depth * 0.042 - 0.0005) / 2 - (0.0026 if stacking else 0.0012)
                    rim = 0.00475 + height / 1000 - (0.0044 if stacking else 0)
                    stations = [-rear + 0.001, -rear * 0.5, 0, rear * 0.9, rear * 0.99, rear * 0.999]
                    heights = [surface_height(after, 0, y) for y in stations]
                    self.assertAlmostEqual(heights[0], floor, delta=0.00003)
                    self.assertGreater(heights[3], floor + (rim - floor) * 0.3)
                    self.assertGreater(heights[-1], floor + (rim - floor) * 0.95)
                    self.assertTrue(all(b >= a - 0.000001 for a, b in zip(heights, heights[1:], strict=False)))

                    near_side = (0.042 - 0.0005) / 2 - (0.0026 if stacking else 0.0012) - 0.0002
                    for x in (-near_side, near_side):
                        side_height = surface_height(after, x, 0)
                        self.assertGreater(side_height, heights[2] + 0.00005)
                        self.assertLess(side_height, heights[2] + 0.001)
                    front_bevel = surface_height(before, 0, -rear + 0.0002)
                    self.assertGreater(front_bevel, floor + 0.0002)
                    self.assertAlmostEqual(surface_height(after, 0, -rear + 0.0002), front_bevel, delta=0.000005)
                    for axis in (0, 1, 2):
                        for extreme in (min, max):
                            self.assertAlmostEqual(
                                extreme(v.co[axis] for v in scoop.verts),
                                extreme(v.co[axis] for v in baseline.verts),
                                places=6,
                            )
                    if stacking:
                        # The central rear reveal and the complete stacking rim stay in place.
                        y = (depth * 0.042 - 0.0005) / 2 - 0.001
                        self.assertAlmostEqual(surface_height(after, 0, y), surface_height(before, 0, y), places=6)
                finally:
                    baseline.free()
                    scoop.free()

    def test_default_and_both_hollow_bin_operators(self):
        self.assertFalse(self.props.use_scoop)
        self.props.x = self.props.y = 1
        self.props.bin_add_label_tab = True
        self.props.label_text = ""
        self.props.bin_add_profile = True
        self.props.use_official_height = True
        self.props.gridfinity_z = 6

        for operator, prefix in (
            (bpy.ops.gridfinity.create_bin, "Gridfinity_Box"),
            (bpy.ops.gridfinity.create_baseplate_with_bin, "Gridfinity_Complete_Box"),
        ):
            volumes = []
            for enabled in (False, True):
                self.props.use_scoop = enabled
                self.assertEqual(operator(), {"FINISHED"})
                obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith(prefix))
                bm = bmesh.new()
                bm.from_mesh(obj.data)
                try:
                    self.assert_closed(bm)
                    volumes.append(bm.calc_volume())
                    if enabled:
                        tree = BVHTree.FromBMesh(bm)
                        self.assertGreater(surface_height(tree, 0, 0.018), 0.03)
                        # The tab on the negative-Y front still projects into the cavity.
                        self.assertGreater(surface_height(tree, 0, -0.016), 0.025)
                finally:
                    bm.free()
                    mesh = obj.data
                    bpy.data.objects.remove(obj, do_unlink=True)
                    bpy.data.meshes.remove(mesh)
            self.assertGreater(volumes[1], volumes[0])

    def test_scoop_and_label_text_share_a_printable_bin(self):
        self.props.x = self.props.y = 1
        self.props.use_scoop = True
        self.props.bin_add_label_tab = True
        self.props.bin_add_profile = True
        volumes = []
        for text, style in (("", "EMBOSSED"), ("A", "EMBOSSED"), ("A", "DEBOSSED")):
            self.props.label_text = text
            self.props.label_style = style
            self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
            obj = next(obj for obj in bpy.context.scene.objects if obj.name.startswith("Gridfinity_Box"))
            bm = bmesh.new()
            try:
                bm.from_mesh(obj.data)
                self.assert_closed(bm)
                tree = BVHTree.FromBMesh(bm)
                self.assertGreater(surface_height(tree, 0, 0.018), 0.03)
                volumes.append(bm.calc_volume() * 1e9)
            finally:
                bm.free()
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        blank, embossed, debossed = volumes
        self.assertGreater(embossed, blank + 0.5)
        self.assertLess(debossed, blank - 0.5)

    def test_divider_can_join_the_floor_and_rear_scoop(self):
        bm = addon.geometry.create_bin_mesh(1, 1, 42, 1.2, use_scoop=True)
        scoop_tree = BVHTree.FromBMesh(bm)
        side_heights = {x: surface_height(scoop_tree, x, 0) for x in (-0.005, 0.005)}
        bin_obj = addon.operators.create_object_from_bmesh("Bin", bm, bpy.context.collection)
        divider_mesh = bmesh.new()
        bmesh.ops.create_cube(divider_mesh, size=1)
        bmesh.ops.scale(divider_mesh, vec=(0.0016, 0.04, 0.023), verts=divider_mesh.verts)
        bmesh.ops.translate(divider_mesh, vec=(0, 0, 0.0165), verts=divider_mesh.verts)
        divider = addon.operators.create_object_from_bmesh("Divider", divider_mesh, bpy.context.collection)
        modifier = bin_obj.modifiers.new(name="Divider", type="BOOLEAN")
        modifier.operation = "UNION"
        modifier.solver = "EXACT"
        modifier.object = divider
        bpy.context.view_layer.update()
        addon.operators.apply_modifiers_via_depsgraph(bin_obj, bpy.context.evaluated_depsgraph_get())
        combined = bmesh.new()
        try:
            combined.from_mesh(bin_obj.data)
            self.assert_closed(combined)
            tree = BVHTree.FromBMesh(combined)
            self.assertAlmostEqual(surface_height(tree, 0, 0), 0.028, places=6)
            for side, expected in side_heights.items():
                self.assertAlmostEqual(surface_height(tree, side, 0), expected, places=6)
                self.assertGreater(surface_height(tree, side, 0.01925), 0.038)
        finally:
            combined.free()

    def test_scoop_with_no_room_reports_error_before_creating_a_baseplate(self):
        self.props.use_scoop = True
        self.props.use_official_height = False
        self.props.bin_height = 5
        self.props.bin_wall_thickness = 1.2
        self.props.bin_add_profile = True
        with self.assertRaisesRegex(RuntimeError, "finger scoop needs more than 1 mm"):
            bpy.ops.gridfinity.create_baseplate_with_bin()
        self.assertFalse(bpy.context.scene.objects)


if __name__ == "__main__":
    if not unittest.main(argv=[__file__], exit=False).result.wasSuccessful():
        raise RuntimeError("Gridfinity scoop tests failed")
