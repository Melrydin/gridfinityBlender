"""Run with Blender 4.5: blender -b --python-exit-code 1 --python tests/test_print_bed.py."""

import importlib.util
import struct
import sys
import tempfile
import unittest
from collections import Counter
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "gridfinity_test_addon", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)


def generated_objects(prefix):
    return [obj for obj in bpy.context.scene.objects if obj.name.startswith(prefix)]


def bounds_mm(obj):
    points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    return [
        (min(point[axis] for point in points) * 1000, max(point[axis] for point in points) * 1000) for axis in (0, 1)
    ]


def world_bvh(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.transform(obj.matrix_world)
        return BVHTree.FromBMesh(bm)
    finally:
        bm.free()


def overlap_mm3(first, second):
    mesh = addon.print_bed.boolean_mesh(bpy.context, first, second, "INTERSECT")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return abs(bm.calc_volume()) * 1e9
    finally:
        bm.free()
        bpy.data.meshes.remove(mesh)


def stl_size_mm(path):
    data = path.read_bytes()
    triangles = list(struct.iter_unpack("<12fH", data[84:]))
    if not triangles:
        raise AssertionError(f"STL contains no triangles: {path}")
    edges = Counter()
    for triangle in triangles:
        points = [triangle[i : i + 3] for i in (3, 6, 9)]
        if len(set(points)) != 3:
            raise AssertionError(f"STL contains a degenerate triangle: {path}")
        for side in range(3):
            edges[tuple(sorted((points[side], points[(side + 1) % 3])))] += 1
    if any(count != 2 for count in edges.values()):
        raise AssertionError(f"STL has open or non-manifold edges: {path}")
    return tuple(
        max(t[i] for t in triangles for i in range(3 + axis, 12, 3))
        - min(t[i] for t in triangles for i in range(3 + axis, 12, 3))
        for axis in (0, 1)
    )


class PrintBedTest(unittest.TestCase):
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
        self.props.x = 3
        self.props.y = 2
        self.props.use_magnets = False
        self.props.use_infill = False
        self.props.stackable_baseplate = False
        self.props.split_to_fit_print_bed = True
        self.props.divisions_x = self.props.divisions_y = 1
        self.props.bin_add_profile = self.props.bin_add_label_tab = self.props.use_scoop = False
        self.props.label_text = ""
        self.props.baseplate_dovetails = False
        self.props.dovetail_clearance = 0.20

    def set_bed(self, x, y):
        self.assertIn("print_bed_x", self.props.bl_rna.properties)
        self.assertIn("print_bed_y", self.props.bl_rna.properties)
        self.props.print_bed_x = x
        self.props.print_bed_y = y

    def assert_printable(self, obj, x, y):
        for (lower, upper), limit in zip(bounds_mm(obj), (x, y), strict=False):
            self.assertLessEqual(upper - lower, limit + 0.001)
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            self.assertTrue(bm.faces)
            self.assertTrue(all(edge.is_manifold and edge.is_contiguous for edge in bm.edges))
            self.assertTrue(all(vertex.is_manifold for vertex in bm.verts))
            self.assertGreater(bm.calc_volume(signed=True), 0)
            return bm.calc_volume(signed=True) * 1e9
        finally:
            bm.free()

    def test_exact_fit_stays_one_object(self):
        self.set_bed(126, 84)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(len(parts), 1)
        self.assert_printable(parts[0], 126, 84)

    def test_splitting_can_be_turned_off_for_all_generators_that_use_the_print_bed(self):
        for operator, prefixes in (
            ("create_bin", ("Gridfinity_Box",)),
            ("create_solid_bin", ("Gridfinity_Complete_SolidBox",)),
            ("create_baseplate", ("Gridfinity_Baseplate",)),
            ("create_baseplate_with_bin", ("Gridfinity_Baseplate", "Gridfinity_Complete_Box")),
            ("create_baseplate_with_solid_bin", ("Gridfinity_Baseplate", "Gridfinity_Complete_SolidBox")),
            ("create_stacking_lip_array", ("Gridfinity_Lip_Array",)),
            ("create_drawer_fitted_grid", ("Gridfinity_Drawer_Grid",)),
        ):
            with self.subTest(operator=operator):
                self.setUp()
                self.set_bed(45, 50)
                self.props.split_to_fit_print_bed = False
                self.props.baseplate_dovetails = True
                self.props.drawer_x, self.props.drawer_y = 120.5, 65.5
                self.assertEqual(getattr(bpy.ops.gridfinity, operator)(), {"FINISHED"})
                self.assertEqual(len(bpy.context.scene.objects), len(prefixes))
                for prefix in prefixes:
                    (obj,) = generated_objects(prefix)
                    self.assertNotIn("_Part_", obj.name)
                    self.assert_printable(obj, 126, 84)
                    self.assertGreater(bounds_mm(obj)[0][1] - bounds_mm(obj)[0][0], 120)

    def test_split_axes_keep_assembled_grid_and_export_each_part(self):
        for x, y, x_sizes, y_sizes in (
            (84, 84, (84, 42), (84,)),
            (126, 42, (126,), (42, 42)),
            (84, 42, (84, 42), (42, 42)),
        ):
            with self.subTest(bed=(x, y)):
                self.setUp()
                self.set_bed(x, y)
                self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
                parts = generated_objects("Gridfinity_Baseplate")
                self.assertEqual(len(parts), len(x_sizes) * len(y_sizes))
                for part in parts:
                    self.assert_printable(part, x, y)

                def intervals(lower, sizes):
                    result = []
                    for size in sizes:
                        result.append((lower, lower + size))
                        lower += size
                    return result

                actual = {
                    tuple(tuple(round(value, 3) for value in interval) for interval in bounds_mm(part))
                    for part in parts
                }
                expected = set(product(intervals(-63, x_sizes), intervals(-42, y_sizes)))
                self.assertEqual(actual, expected)
                with tempfile.TemporaryDirectory() as folder:
                    self.props.export_path = folder
                    self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
                    self.assertEqual(
                        sorted(tuple(round(v, 3) for v in stl_size_mm(path)) for path in Path(folder).glob("*.stl")),
                        sorted(product(x_sizes, y_sizes)),
                    )

    def test_dovetails_interlock_inside_the_outline_with_adjustable_clearance(self):
        for clearance in (0.10, 0.35):
            with self.subTest(clearance=clearance):
                self.setUp()
                self.props.x = self.props.y = 2
                self.set_bed(45, 45)
                self.props.baseplate_dovetails = True
                self.props.dovetail_clearance = clearance
                self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
                parts = {
                    tuple(map(int, obj.name.rsplit("_", 2)[-2:])): obj
                    for obj in generated_objects("Gridfinity_Baseplate")
                }
                self.assertEqual(set(parts), set(product((1, 2), repeat=2)))
                trees = {key: world_bvh(obj) for key, obj in parts.items()}
                for obj in parts.values():
                    self.assert_printable(obj, 45, 45)
                for axis in (0, 1):
                    pairs = [((1, i), (2, i)) if axis == 0 else ((i, 1), (i, 2)) for i in (1, 2)]
                    for lower, upper in pairs:
                        donor = parts[lower]
                        tip = [donor.matrix_world @ v.co for v in donor.data.vertices]
                        tip = [v for v in tip if v[axis] > 0.002]
                        center = (min(v[1 - axis] for v in tip) + max(v[1 - axis] for v in tip)) / 2
                        for reach in (0.00015, 0.00185):
                            point = [0, 0, 0.0045]
                            point[axis], point[1 - axis] = reach, center
                            widths = []
                            for side in (-1, 1):
                                direction = [0, 0, 0]
                                direction[1 - axis] = side
                                male = trees[lower].ray_cast(point, direction)[0]
                                female = trees[upper].ray_cast(point, direction)[0]
                                self.assertIsNotNone(male)
                                self.assertIsNotNone(female)
                                gap = (female[1 - axis] - male[1 - axis]) * side * 1000
                                self.assertGreaterEqual(gap, clearance - 0.003)
                                self.assertLess(gap, clearance * 1.2)
                                widths.append(abs(male[1 - axis] - center))
                            if reach < 0.001:
                                neck = sum(widths)
                            else:
                                self.assertGreater(sum(widths), neck + 0.001)
                for axis in (0, 1):
                    for edge, side in ((-42, -1), (42, 1)):
                        for offset in (-21, 21):
                            point = [0, 0, 0.0045]
                            point[axis], point[1 - axis] = side * 0.05, offset / 1000
                            direction = [0, 0, 0]
                            direction[axis] = -side
                            hits = [tree.ray_cast(point, direction)[0] for tree in trees.values()]
                            self.assertTrue(
                                any(hit is not None and abs(hit[axis] * 1000 - edge) < 0.001 for hit in hits)
                            )
                with tempfile.TemporaryDirectory() as folder:
                    self.props.export_path = folder
                    self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
                    stls = list(Path(folder).glob("*.stl"))
                    self.assertEqual(len(stls), 4)
                    for stl in stls:
                        self.assertTrue(all(length < 45.001 for length in stl_size_mm(stl)))

    def test_dovetails_repeat_every_two_units_and_cover_the_last_cell(self):
        cases = ((4, False), (5, False), (6, False), (6, True))
        for axis, (length, magnets) in product((0, 1), cases):
            with self.subTest(split_axis=axis, edge_units=length, magnets=magnets):
                self.setUp()
                self.props.baseplate_dovetails = True
                self.props.use_magnets = magnets
                self.props.x, self.props.y = (2, length) if axis == 0 else (length, 2)
                bed = (45, 42 * length) if axis == 0 else (42 * length, 45)
                self.set_bed(*bed)
                self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
                parts = generated_objects("Gridfinity_Baseplate")
                self.assertEqual(len(parts), 2)
                tab, slot = sorted(parts, key=lambda obj: obj.location[axis])
                for obj in parts:
                    self.assert_printable(obj, *bed)
                points = [tab.matrix_world @ vertex.co for vertex in tab.data.vertices]
                tips = sorted(point[1 - axis] * 1000 for point in points if point[axis] > 0.0009)
                groups = [[tips[0]]]
                for point in tips[1:]:
                    if point - groups[-1][-1] > 15:
                        groups.append([])
                    groups[-1].append(point)
                self.assertEqual(len(groups), (length + 1) // 2)
                edge_start = -21 * length
                socket = world_bvh(slot)
                for index, group in enumerate(groups):
                    self.assertGreater(group[0], edge_start + index * 84)
                    self.assertLess(group[-1], min(edge_start + (index + 1) * 84, -edge_start))
                    center = (group[0] + group[-1]) / 2
                    self.assertAlmostEqual(center, edge_start + 21 + index * 84, places=2)
                    origin = [0, 0, 0.0045]
                    origin[axis] = 0.001
                    origin[1 - axis] = center / 1000
                    direction = [0, 0, 0]
                    direction[axis] = 1
                    hit = socket.ray_cast(origin, direction)[0]
                    self.assertIsNotNone(hit)
                    self.assertAlmostEqual(hit[axis] * 1000, 2.4, places=2)

    def test_dovetails_use_smaller_profiles_when_needed_to_preserve_the_cut_plan(self):
        self.props.baseplate_dovetails = True
        self.props.x, self.props.y = 4, 1
        self.set_bed(85.6, 42)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(len(parts), 2)
        for part in parts:
            self.assert_printable(part, 85.6, 42)
        self.assertAlmostEqual(max(bounds_mm(part)[0][1] for part in parts), 84, places=3)

    def test_dovetail_slides_in_vertically_and_catches_when_pulled_sideways(self):
        self.props.baseplate_dovetails = True
        self.props.x, self.props.y = 2, 1
        self.set_bed(45, 42)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        tab, slot = sorted(generated_objects("Gridfinity_Baseplate"), key=lambda obj: obj.location.x)

        z = slot.location.z
        for offset in (0.005, 0.004, 0.003, 0.002, 0.001, 0.0005, 0):
            slot.location.z = z + offset
            self.assertLess(overlap_mm3(tab, slot), 0.001)
        slot.location.x += 0.0013
        self.assertGreater(overlap_mm3(tab, slot), 0.1)

    def test_dovetails_on_crossing_drawer_cuts_keep_printable_connected_parts(self):
        self.props.baseplate_dovetails = True
        cases = (
            ((83, 121), (46, 87), True, True),
            ((92, 84), (85, 45), False, True),
            ((94, 84), (85, 45), False, False),
        )
        for drawer, bed, magnets, filled in cases:
            with self.subTest(drawer=drawer, magnets=magnets, filled=filled):
                self.props.drawer_x, self.props.drawer_y = drawer
                self.props.use_magnets = magnets
                self.props.use_infill = filled
                self.set_bed(*bed)
                self.assertEqual(bpy.ops.gridfinity.create_drawer_fitted_grid(), {"FINISHED"})
                parts = generated_objects("Gridfinity_Drawer_Grid")
                self.assertEqual(len(parts), 4)
                for part in parts:
                    self.assert_printable(part, *bed)
                    self.assertEqual(addon.dovetail_cut._component_count(part.data), 1)
                for axis, expected in enumerate(drawer):
                    intervals = [bounds_mm(part)[axis] for part in parts]
                    self.assertAlmostEqual(
                        max(upper for _, upper in intervals) - min(lower for lower, _ in intervals), expected, places=3
                    )
                for part in parts:
                    bpy.data.objects.remove(part, do_unlink=True)

    def test_dovetails_leave_a_fitting_plate_unsplit_and_clean_up_if_there_is_no_space(self):
        self.props.baseplate_dovetails = True
        self.set_bed(126, 84)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        (plate,) = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(
            tuple(tuple(round(v, 3) for v in interval) for interval in bounds_mm(plate)), ((-63, 63), (-42, 42))
        )
        mesh_count = len(bpy.data.meshes)
        self.set_bed(42, 42)
        with self.assertRaisesRegex(RuntimeError, r"(?i)dovetail"):
            bpy.ops.gridfinity.create_baseplate()
        self.assertEqual(list(bpy.context.scene.objects), [plate])
        self.assertEqual(len(bpy.data.meshes), mesh_count)

    def test_stacking_and_drawer_variants_fit_and_remain_manifold(self):
        for mode, prefix in (
            ("create_stacking_lip_array", "Gridfinity_Lip_Array"),
            ("create_drawer_fitted_grid", "Gridfinity_Drawer_Grid"),
        ):
            for magnets, filled, stackable in product((False, True), repeat=3):
                with self.subTest(mode=mode, magnets=magnets, filled=filled, stackable=stackable):
                    self.setUp()
                    self.set_bed(90, 60)
                    self.props.drawer_x, self.props.drawer_y = 120.5, 65.5
                    self.props.use_magnets = magnets
                    self.props.use_infill = filled
                    self.props.stackable_baseplate = stackable
                    self.assertEqual(getattr(bpy.ops.gridfinity, mode)(), {"FINISHED"})
                    parts = generated_objects(prefix)
                    self.assertEqual(len(parts), 4)
                    for part in parts:
                        self.assert_printable(part, 90, 60)
                    if mode == "create_drawer_fitted_grid":
                        for axis, expected in enumerate((120.5, 65.5)):
                            intervals = [bounds_mm(part)[axis] for part in parts]
                            self.assertAlmostEqual(
                                max(b for _, b in intervals) - min(a for a, _ in intervals), expected, places=3
                            )
                    with tempfile.TemporaryDirectory() as folder:
                        self.props.export_path = folder
                        self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
                        stls = list(Path(folder).glob("*.stl"))
                        self.assertEqual(len(stls), len(parts))
                        for stl in stls:
                            width, depth = stl_size_mm(stl)
                            self.assertLessEqual(width, 90.001)
                            self.assertLessEqual(depth, 60.001)

    def test_oversized_boxes_split_and_export_as_individual_millimeter_parts(self):
        # A complete box writes each box part and the baseplate part under it as one file.
        for name, prefix in (
            ("create_bin", "Gridfinity_Box"),
            ("create_solid_bin", "Gridfinity_Complete_SolidBox"),
            ("create_baseplate_with_bin", "Gridfinity_Complete_Box"),
            ("create_baseplate_with_solid_bin", "Gridfinity_Complete_SolidBox"),
        ):
            with self.subTest(operator=name):
                self.setUp()
                self.set_bed(85, 84)
                self.assertEqual(getattr(bpy.ops.gridfinity, name)(), {"FINISHED"})
                parts = generated_objects(prefix)
                self.assertEqual(len(parts), 2)
                for part in parts:
                    self.assert_printable(part, 85, 84)
                for axis, size in enumerate((125.5, 83.5)):
                    intervals = [bounds_mm(part)[axis] for part in parts]
                    self.assertAlmostEqual(max(b for _, b in intervals) - min(a for a, _ in intervals), size, places=3)
                with tempfile.TemporaryDirectory() as folder:
                    self.props.export_path = folder
                    self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
                    files = list(Path(folder).glob("*.stl"))
                    self.assertEqual(len(files), 2)
                    for path in files:
                        width, depth = stl_size_mm(path)
                        self.assertGreater(width, 40)
                        self.assertGreater(depth, 80)
                        self.assertLessEqual(width, 85.001)
                        self.assertLessEqual(depth, 84.001)

    def test_split_hollow_box_keeps_its_floor_wall_and_matching_joints(self):
        self.props.x = self.props.y = 2
        self.props.bin_wall_thickness = 1.2
        self.set_bed(45, 84)
        self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
        left, right = sorted(generated_objects("Gridfinity_Box"), key=lambda obj: obj.location.x)
        self.assertGreater(bounds_mm(left)[0][1], 1)
        trees = [world_bvh(part) for part in (left, right)]
        for x, tree in ((-0.02, trees[0]), (0.02, trees[1])):
            floor = tree.ray_cast((x, 0, 0.1), (0, 0, -1))[0]
            wall = tree.ray_cast((x, 0, 0.02), (0, 1, 0))[0]
            self.assertAlmostEqual(floor.z * 1000, 5.95, places=3)
            self.assertAlmostEqual(wall.y * 1000, 40.55, places=3)
        tips = [left.matrix_world @ v.co for v in left.data.vertices]
        tip = max(tips, key=lambda v: v.x)
        nearby = [v.y for v in tips if v.x > 0.001 and abs(v.y - tip.y) < 0.010]
        center = (min(nearby) + max(nearby)) / 2
        point = (0.001, center, 0.0053)
        tab = trees[0].ray_cast(point, (0, 1, 0))[0]
        slot = trees[1].ray_cast(point, (0, 1, 0))[0]
        self.assertIsNotNone(tab)
        self.assertIsNotNone(slot)
        self.assertAlmostEqual((slot.y - tab.y) * 1000, 0.22, delta=0.01)
        z = right.location.z
        for lift in (0.05, 0.025, 0.01, 0.003, 0.001, 0):
            right.location.z = z + lift
            self.assertLess(overlap_mm3(left, right), 0.001)
        right.location.x += 0.0013
        self.assertGreater(overlap_mm3(left, right), 0.1)

    def test_box_keeps_the_compartments_and_scoop_across_both_cut_axes(self):
        self.props.x = self.props.y = 3
        self.props.divisions_x = self.props.divisions_y = 2
        self.props.bin_add_profile = self.props.bin_add_label_tab = self.props.use_scoop = True
        self.props.label_text = "A"
        self.set_bed(130, 130)
        self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
        (original,) = generated_objects("Gridfinity_Box")
        baseline = world_bvh(original)
        bpy.data.objects.remove(original, do_unlink=True)

        self.set_bed(90, 90)
        self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Box")
        self.assertEqual(len(parts), 4)
        for part in parts:
            self.assert_printable(part, 90, 90)
        trees = [world_bvh(part) for part in parts]
        for x, y in product((-0.05, -0.031, 0, 0.01, 0.04, 0.06), repeat=2):
            origin, direction = (x, y, 0.08), (0, 0, -1)
            expected = baseline.ray_cast(origin, direction)[0]
            hits = [tree.ray_cast(origin, direction)[0] for tree in trees]
            self.assertIsNotNone(expected)
            self.assertAlmostEqual(max(hit.z for hit in hits if hit is not None), expected.z, delta=0.000001)

    def test_box_can_split_on_a_bed_smaller_than_one_grid_unit(self):
        self.props.x = self.props.y = 1
        self.set_bed(25, 30)
        self.assertEqual(bpy.ops.gridfinity.create_bin(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Box")
        self.assertEqual(len(parts), 4)
        for part in parts:
            self.assert_printable(part, 25, 30)

    def test_box_rejects_a_bed_too_small_for_joinable_segments(self):
        self.props.x = self.props.y = 1
        self.set_bed(1.01, 1.01)
        mesh_count = len(bpy.data.meshes)
        with self.assertRaisesRegex(RuntimeError, r"(?i)print bed.*joints"):
            bpy.ops.gridfinity.create_bin()
        self.assertFalse(bpy.context.scene.objects)
        self.assertEqual(len(bpy.data.meshes), mesh_count)

    def test_combined_creation_rolls_back_if_a_part_cannot_be_published(self):
        for component in ("Gridfinity_Complete_Box", "Gridfinity_Baseplate"):
            with self.subTest(component=component):
                self.setUp()
                self.set_bed(85, 84)
                mesh_count = len(bpy.data.meshes)
                center = addon.print_parts.center_origin_to_bounds

                def center_or_fail(obj, *args, component=component, center=center):
                    if obj.name.startswith(component) and "_Part_2_1" in obj.name:
                        raise RuntimeError("Part publication failed.")
                    return center(obj, *args)

                with patch.object(addon.print_parts, "center_origin_to_bounds", center_or_fail):
                    with self.assertRaisesRegex(RuntimeError, "Part publication failed"):
                        bpy.ops.gridfinity.create_baseplate_with_bin()
                self.assertFalse(bpy.context.scene.objects)
                self.assertEqual(len(bpy.data.meshes), mesh_count)

    def test_large_magnet_baseplate_on_one_cell_bed(self):
        self.set_bed(42, 42)
        self.props.x = self.props.y = 8
        self.props.use_magnets = True
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(len(parts), 64)
        for part in parts:
            self.assert_printable(part, 42, 42)

    def test_large_magnet_baseplate_with_dovetails_remains_printable(self):
        if "MANIFOLD" not in bpy.types.BooleanModifier.bl_rna.properties["solver"].enum_items:
            self.skipTest("Blender has no Manifold Boolean solver")
        self.set_bed(90, 90)
        self.props.x = self.props.y = 8
        self.props.use_magnets = self.props.baseplate_dovetails = True
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(len(parts), 16)
        for part in parts:
            self.assert_printable(part, 90, 90)
        for axis in (0, 1):
            intervals = [bounds_mm(part)[axis] for part in parts]
            self.assertAlmostEqual(max(b for _, b in intervals) - min(a for a, _ in intervals), 336, places=3)

    def test_fast_grid_split_matches_exact_volume_and_bounds(self):
        self.set_bed(90, 60)
        self.props.use_magnets = self.props.use_infill = self.props.stackable_baseplate = True
        results = []
        for solver in ("EXACT", "MANIFOLD"):
            if solver not in bpy.types.BooleanModifier.bl_rna.properties["solver"].enum_items:
                self.skipTest(f"Blender has no {solver} Boolean solver")
            with patch.object(addon.print_bed, "boolean_solvers", return_value=(solver,)):
                self.assertEqual(bpy.ops.gridfinity.create_stacking_lip_array(), {"FINISHED"})
            parts = generated_objects("Gridfinity_Lip_Array")
            results.append(
                {
                    tuple(part.name.rsplit("_", 2)[-2:]): (
                        bounds_mm(part),
                        self.assert_printable(part, 90, 60),
                    )
                    for part in parts
                }
            )
            for part in parts:
                addon.print_parts.remove_mesh_object(part)
        exact, fast = results
        self.assertEqual(len(fast), 4)
        self.assertEqual(fast.keys(), exact.keys())
        for position, (bounds, volume) in fast.items():
            exact_bounds, exact_volume = exact[position]
            self.assertAlmostEqual(volume, exact_volume, delta=0.01)
            for interval, exact_interval in zip(bounds, exact_bounds, strict=True):
                for value, reference in zip(interval, exact_interval, strict=True):
                    self.assertAlmostEqual(value, reference, places=3)

    def test_invalid_fast_cut_retries_with_exact_and_cleans_up(self):
        self.set_bed(90, 84)
        print_bed = addon.print_bed
        clip = print_bed.clip_to_box
        attempts = []
        mesh_count = len(bpy.data.meshes)

        def drop_fast_pieces(*args, solver):
            attempts.append(solver)
            if solver == "MANIFOLD":
                return bpy.data.meshes.new("Empty test cut")
            return clip(*args, solver=solver)

        with patch.object(print_bed, "boolean_solvers", return_value=("MANIFOLD", "EXACT")):
            with patch.object(print_bed, "clip_to_box", drop_fast_pieces):
                self.assertEqual(bpy.ops.gridfinity.create_stacking_lip_array(), {"FINISHED"})
        self.assertEqual(attempts, ["MANIFOLD", "MANIFOLD", "EXACT", "EXACT"])
        self.assertEqual(len(generated_objects("Gridfinity_Lip_Array")), 2)
        self.assertEqual(len(bpy.context.scene.objects), 2)
        self.assertEqual(len(bpy.data.meshes), mesh_count + 2)

    def test_an_unchanged_boolean_result_cannot_drop_a_dovetail(self):
        self.props.x, self.props.y = 2, 1
        self.props.baseplate_dovetails = True
        self.set_bed(45, 42)
        dovetails = addon.dovetail_cut
        boolean = dovetails.boolean_mesh
        union_solvers = []

        def leave_first_union_unchanged(context, obj, cutter, operation, *, solver):
            if operation == "UNION":
                union_solvers.append(solver)
                if len(union_solvers) == 1:
                    return obj.data.copy()
            return boolean(context, obj, cutter, operation, solver=solver)

        with patch.object(dovetails, "boolean_mesh", leave_first_union_unchanged):
            self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        first, _ = sorted(generated_objects("Gridfinity_Baseplate"), key=lambda obj: obj.location.x)
        self.assertGreater(bounds_mm(first)[0][1], 1)
        self.assertGreater(len(union_solvers), 1)

    def test_boolean_evaluates_changes_to_the_reused_cutter(self):
        context = bpy.context
        bpy.ops.mesh.primitive_cube_add(size=0.084)
        obj = context.object
        bpy.ops.mesh.primitive_cube_add(size=0.042)
        cutter = context.object
        eval_context = SimpleNamespace(evaluated_depsgraph_get=context.evaluated_depsgraph_get)
        print_bed = addon.print_bed
        for offset, width in ((0, 0.042), (0.0315, 0.0315)):
            with self.subTest(offset=offset):
                cutter.location.x = offset
                mesh = print_bed.boolean_mesh(eval_context, obj, cutter, "INTERSECT")
                try:
                    self.assertAlmostEqual(print_bed.validate_printable(mesh), width * 0.042**2, delta=1e-10)
                finally:
                    bpy.data.meshes.remove(mesh)

    def test_split_retries_collection_link_failures_without_leaking_datablocks(self):
        print_bed = addon.print_bed
        bpy.ops.mesh.primitive_cube_add(size=0.084)
        obj = bpy.context.object
        bounds = print_bed.mesh_bounds(obj.data)
        spans = tuple(((lower, 0), (0, upper)) for lower, upper in bounds[:2])
        collection = bpy.context.collection
        for prefix in ("Print Bed Cutter", "Print Bed Section"):
            with self.subTest(prefix=prefix):
                attempts = []
                original_objects = set(bpy.data.objects)
                original_meshes = set(bpy.data.meshes)

                def link(part, attempts=attempts, prefix=prefix):
                    if not attempts and part.name.startswith(prefix):
                        attempts.append(part.name)
                        raise RuntimeError("Simulated collection link failure")
                    collection.objects.link(part)

                context = SimpleNamespace(
                    collection=SimpleNamespace(objects=SimpleNamespace(link=link)),
                    evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get,
                    view_layer=bpy.context.view_layer,
                )
                with patch.object(print_bed, "boolean_solvers", return_value=("EXACT", "EXACT")):
                    parts = print_bed.split_mesh(context, obj, bounds, (0.045, 0.045), spans)
                self.assertEqual(len(attempts), 1)
                self.assertEqual(len(parts), 4)
                self.assertEqual(set(bpy.data.objects), original_objects)
                self.assertEqual(set(bpy.data.meshes) - original_meshes, {mesh for _, _, mesh in parts})
                for _, _, mesh in parts:
                    bpy.data.meshes.remove(mesh)

    def test_unfilled_drawer_skips_empty_corner_of_cut_plan(self):
        self.props.drawer_x = self.props.drawer_y = 85
        self.set_bed(85, 85)
        self.assertEqual(bpy.ops.gridfinity.create_drawer_fitted_grid(), {"FINISHED"})
        whole = generated_objects("Gridfinity_Drawer_Grid")[0]
        whole_volume = self.assert_printable(whole, 85, 85)
        bpy.data.objects.remove(whole, do_unlink=True)

        self.set_bed(42, 42)
        self.assertEqual(bpy.ops.gridfinity.create_drawer_fitted_grid(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Drawer_Grid")
        self.assertEqual(len(parts), 8)
        self.assertAlmostEqual(sum(self.assert_printable(part, 42, 42) for part in parts), whole_volume, places=2)
        for axis in (0, 1):
            intervals = [bounds_mm(part)[axis] for part in parts]
            self.assertAlmostEqual(max(b for _, b in intervals) - min(a for a, _ in intervals), 85, places=3)

    def test_stl_export_merges_fitting_baseplate_and_bin(self):
        self.set_bed(126, 84)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate_with_bin(), {"FINISHED"})
        with tempfile.TemporaryDirectory() as folder:
            self.props.export_path = folder
            self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
            stls = list(Path(folder).glob("*.stl"))
            self.assertEqual(len(stls), 1)
            self.assertTrue(stls[0].name.startswith("Gridfinity_Complete_Box_"))
            self.assertEqual(tuple(round(v, 3) for v in stl_size_mm(stls[0])[:2]), (126, 84))

    def test_stl_export_does_not_write_empty_files_for_hidden_segments(self):
        self.set_bed(84, 84)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        hidden = generated_objects("Gridfinity_Baseplate")[0]
        hidden.hide_set(True)
        with tempfile.TemporaryDirectory() as folder:
            self.props.export_path = folder
            self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
            stls = list(Path(folder).glob("*.stl"))
            self.assertEqual(len(stls), 1)
            self.assertTrue(all(v > 0 for v in stl_size_mm(stls[0])))
            self.assertTrue(hidden.hide_get())

    def test_impossible_bed_creates_no_objects(self):
        self.set_bed(41.5, 84)
        self.props.use_magnets = True
        existing = bpy.data.objects.new("Existing Scene Object", None)
        bpy.context.collection.objects.link(existing)
        mesh_count = len(bpy.data.meshes)
        with self.assertRaisesRegex(RuntimeError, r"(?i)print bed"):
            bpy.ops.gridfinity.create_baseplate_with_bin()
        self.assertEqual(list(bpy.context.scene.objects), [existing])
        self.assertEqual(len(bpy.data.meshes), mesh_count)

    def test_fractional_drawer_dimension_is_checked_at_exact_fit(self):
        self.props.drawer_x, self.props.drawer_y = 120.5, 65.5
        for width, count in ((120.5, 1), (120.49, 2)):
            self.set_bed(width, 65.5)
            self.assertEqual(bpy.ops.gridfinity.create_drawer_fitted_grid(), {"FINISHED"})
            parts = generated_objects("Gridfinity_Drawer_Grid")
            self.assertEqual(len(parts), count)
            for part in parts:
                self.assert_printable(part, width, 65.5)
                bpy.data.objects.remove(part, do_unlink=True)


if __name__ == "__main__":
    if "--python" in sys.argv:
        args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
        if not unittest.main(argv=[__file__, *args], exit=False).result.wasSuccessful():
            raise RuntimeError("Gridfinity print bed tests failed")
    else:
        unittest.main()
