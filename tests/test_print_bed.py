"""Run with Blender 4.5: blender -b --python-exit-code 1 --python tests/test_print_bed.py."""

import importlib.util
from collections import Counter
from itertools import product
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import bpy
import bmesh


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
        (min(point[axis] for point in points) * 1000, max(point[axis] for point in points) * 1000)
        for axis in (0, 1)
    ]


def stl_size_mm(path):
    data = path.read_bytes()
    triangles = list(struct.iter_unpack("<12fH", data[84:]))
    if not triangles:
        raise AssertionError(f"STL contains no triangles: {path}")
    edges = Counter()
    for triangle in triangles:
        points = [triangle[i:i + 3] for i in (3, 6, 9)]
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

    def set_bed(self, x, y):
        self.assertIn("print_bed_x", self.props.bl_rna.properties)
        self.assertIn("print_bed_y", self.props.bl_rna.properties)
        self.props.print_bed_x = x
        self.props.print_bed_y = y

    def assert_printable(self, obj, x, y):
        for (lower, upper), limit in zip(bounds_mm(obj), (x, y)):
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
                        sorted(tuple(round(v, 3) for v in stl_size_mm(path))
                               for path in Path(folder).glob("*.stl")),
                        sorted(product(x_sizes, y_sizes)),
                    )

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
                            self.assertAlmostEqual(max(b for _, b in intervals) - min(a for a, _ in intervals),
                                                   expected, places=3)
                    with tempfile.TemporaryDirectory() as folder:
                        self.props.export_path = folder
                        self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
                        stls = list(Path(folder).glob("*.stl"))
                        self.assertEqual(len(stls), len(parts))
                        for stl in stls:
                            width, depth = stl_size_mm(stl)
                            self.assertLessEqual(width, 90.001)
                            self.assertLessEqual(depth, 60.001)

    def test_combined_operators_split_only_the_baseplate(self):
        for name, prefix in (
            ("create_baseplate_with_bin", "Gridfinity_Complete_Box"),
            ("create_baseplate_with_solid_bin", "Gridfinity_Complete_SolidBox"),
        ):
            with self.subTest(operator=name):
                self.setUp()
                self.set_bed(84, 84)
                self.props.use_magnets = True
                self.assertEqual(getattr(bpy.ops.gridfinity, name)(), {"FINISHED"})
                self.assertEqual(len(generated_objects(prefix)), 1)
                parts = generated_objects("Gridfinity_Baseplate")
                self.assertEqual(len(parts), 2)
                for part in parts:
                    self.assert_printable(part, 84, 84)

    def test_large_magnet_baseplate_on_one_cell_bed(self):
        self.set_bed(42, 42)
        self.props.x = self.props.y = 8
        self.props.use_magnets = True
        self.assertEqual(bpy.ops.gridfinity.create_baseplate(), {"FINISHED"})
        parts = generated_objects("Gridfinity_Baseplate")
        self.assertEqual(len(parts), 64)
        for part in parts:
            self.assert_printable(part, 42, 42)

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
        self.assertAlmostEqual(sum(self.assert_printable(part, 42, 42) for part in parts),
                               whole_volume, places=2)
        for axis in (0, 1):
            intervals = [bounds_mm(part)[axis] for part in parts]
            self.assertAlmostEqual(max(b for _, b in intervals) - min(a for a, _ in intervals),
                                   85, places=3)

    def test_stl_export_keeps_fitting_baseplate_separate_from_bin(self):
        self.set_bed(126, 84)
        self.assertEqual(bpy.ops.gridfinity.create_baseplate_with_bin(), {"FINISHED"})
        with tempfile.TemporaryDirectory() as folder:
            self.props.export_path = folder
            self.assertEqual(bpy.ops.gridfinity.batch_export(), {"FINISHED"})
            stls = list(Path(folder).glob("*.stl"))
            self.assertEqual(len(stls), 2)
            plate = next(path for path in stls if "Baseplate" in path.name)
            self.assertEqual(tuple(round(v, 3) for v in stl_size_mm(plate)), (126, 84))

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
        args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
        if not unittest.main(argv=[__file__, *args], exit=False).result.wasSuccessful():
            raise RuntimeError("Gridfinity print bed tests failed")
    else:
        unittest.main()
