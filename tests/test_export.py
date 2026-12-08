"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_export.py."""

import struct
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import bpy
import mathutils

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import CLEARANCE_MM, PITCH_MM, SIZE_TOLERANCE_MM, GridfinityCase, addon, mesh_stats

EXPORT_PARTNER_KEY = addon.constants.EXPORT_PARTNER_KEY
STL_HEADER_BYTES = 80
STL_TRIANGLE_BYTES = 50
MAX_TAB_REACH_MM = 2.2  # Largest dovetail tab; box and baseplate tabs may differ by this much.


def read_stl(path):
    """Parse a binary STL: returns triangles as tuples of three vertex tuples, after checking the byte layout."""
    data = path.read_bytes()
    count = struct.unpack("<I", data[STL_HEADER_BYTES : STL_HEADER_BYTES + 4])[0]
    assert len(data) == STL_HEADER_BYTES + 4 + count * STL_TRIANGLE_BYTES, f"{path.name}: size does not match header"
    triangles = []
    for record in struct.iter_unpack("<12fH", data[STL_HEADER_BYTES + 4 :]):
        triangles.append(tuple(tuple(round(c, 4) for c in record[i : i + 3]) for i in (3, 6, 9)))
    return triangles


def stl_size_mm(triangles):
    points = [point for triangle in triangles for point in triangle]
    return tuple(max(p[a] for p in points) - min(p[a] for p in points) for a in range(3))


def count_open_edges(triangles):
    edges = Counter()
    for triangle in triangles:
        for side in range(3):
            edges[frozenset((triangle[side], triangle[(side + 1) % 3]))] += 1
    return sum(1 for count in edges.values() if count != 2)


class BatchExportTest(GridfinityCase):
    def setUp(self):
        super().setUp()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.props.export_path = str(self.folder)

    def stl_files(self):
        return sorted(self.folder.glob("*.stl"))

    def export(self):
        return bpy.ops.gridfinity.batch_export()

    def make_split_baseplate(self):
        # 3x2 cells on an 84 x 84 mm bed: the 126 mm side must be cut into several printable parts.
        self.props.x, self.props.y = 3, 2
        self.props.print_bed_x = self.props.print_bed_y = 84.0
        return self.create("create_baseplate")

    def test_one_stl_per_visible_part(self):
        parts = self.make_split_baseplate()
        self.assertGreater(len(parts), 1)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual({path.name for path in self.stl_files()}, {f"{part.name}.stl" for part in parts})

    def test_hidden_parts_are_skipped(self):
        parts = self.make_split_baseplate()
        parts[0].hide_set(True)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual({path.name for path in self.stl_files()}, {f"{part.name}.stl" for part in parts[1:]})

    def test_nothing_is_exported_when_everything_is_hidden(self):
        for part in self.make_split_baseplate():
            part.hide_set(True)
        self.assertEqual(self.export(), {"CANCELLED"})
        self.assertEqual(self.stl_files(), [])

    def test_scene_without_gridfinity_objects_is_cancelled(self):
        bpy.ops.mesh.primitive_cube_add()
        self.assertEqual(self.export(), {"CANCELLED"})
        self.assertEqual(self.stl_files(), [])

    def test_other_objects_are_not_exported(self):
        self.props.x, self.props.y = 1, 1
        self.create("create_baseplate")
        bpy.ops.mesh.primitive_cube_add()
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual([path.name for path in self.stl_files()], ["Gridfinity_Baseplate_1x1.stl"])

    def test_missing_target_directory_is_reported(self):
        self.props.x, self.props.y = 1, 1
        self.create("create_baseplate")
        self.props.export_path = str(self.folder / "does_not_exist")
        with self.assertRaisesRegex(RuntimeError, "does not exist"):
            self.export()

    def test_baseplate_stl_is_valid_binary_in_millimeters(self):
        # The file must hold millimeter coordinates, not meters.
        parts = self.make_split_baseplate()
        self.export()
        for part in parts:
            with self.subTest(part=part.name):
                triangles = read_stl(self.folder / f"{part.name}.stl")
                part.data.calc_loop_triangles()
                self.assertEqual(len(triangles), len(part.data.loop_triangles))
                self.assertEqual(count_open_edges(triangles), 0)
                expected = mesh_stats(part).size
                for measured, wanted in zip(stl_size_mm(triangles), expected, strict=True):
                    self.assertAlmostEqual(measured, wanted, delta=SIZE_TOLERANCE_MM)
                self.assertLessEqual(max(stl_size_mm(triangles)[:2]), 84.0 + SIZE_TOLERANCE_MM)

    def test_duplicate_names_do_not_overwrite_each_other(self):
        self.props.x, self.props.y = 1, 1
        for _ in range(2):
            self.create("create_baseplate")
        self.assertEqual(len([o for o in bpy.context.scene.objects if o.name.startswith("Gridfinity_Baseplate")]), 2)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len(self.stl_files()), 2)

    def assert_single_combined_stl(self, operator, box_name):
        self.props.x, self.props.y = 2, 1
        objects = self.create(operator)
        self.assertEqual(len(objects), 2)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual([path.name for path in self.stl_files()], [f"{box_name}.stl"])
        triangles = read_stl(self.folder / f"{box_name}.stl")
        expected_count = 0
        for obj in objects:
            obj.data.calc_loop_triangles()
            expected_count += len(obj.data.loop_triangles)
        self.assertEqual(len(triangles), expected_count)
        stats = [mesh_stats(obj) for obj in objects]
        low = min(item.lower_z for item in stats)
        high = max(item.lower_z + item.size[2] for item in stats)
        self.assertAlmostEqual(stl_size_mm(triangles)[2], high - low, delta=SIZE_TOLERANCE_MM)

    def test_baseplate_with_hollow_bin_exports_as_one_stl(self):
        self.assert_single_combined_stl("create_baseplate_with_bin", "Gridfinity_Complete_Box_2x1_H42")

    def test_baseplate_with_solid_bin_exports_as_one_stl(self):
        self.assert_single_combined_stl("create_baseplate_with_solid_bin", "Gridfinity_Complete_SolidBox_2x1_H42")

    def test_hidden_group_member_exports_only_the_visible_one(self):
        self.props.x, self.props.y = 2, 1
        plate = [obj for obj in self.create("create_baseplate_with_bin") if "Baseplate" in obj.name][0]
        plate.hide_set(True)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual([path.name for path in self.stl_files()], ["Gridfinity_Complete_Box_2x1_H42.stl"])

    def duplicate(self, objects):
        bpy.ops.object.select_all(action="DESELECT")
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.duplicate()

    def pair_triangle_count(self):
        total = 0
        for obj in bpy.data.objects[:2]:
            obj.data.calc_loop_triangles()
            total += len(obj.data.loop_triangles)
        return total

    def assert_duplicate_export(self, duplicate_box, duplicate_plate, expected_files):
        # Shift+D copies custom properties: the copy must not join the original pair.
        self.props.x, self.props.y = 2, 1
        box, plate = sorted(self.create("create_baseplate_with_bin"), key=lambda obj: "Baseplate" in obj.name)
        pair_triangles = self.pair_triangle_count()
        self.duplicate([obj for obj, wanted in ((box, duplicate_box), (plate, duplicate_plate)) if wanted])
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len(self.stl_files()), expected_files)
        for path in self.stl_files():
            self.assertLessEqual(len(read_stl(path)), pair_triangles)

    def test_duplicated_box_does_not_join_the_original_pair(self):
        self.assert_duplicate_export(True, False, 2)

    def test_duplicated_baseplate_does_not_join_the_original_pair(self):
        self.assert_duplicate_export(False, True, 2)

    def test_duplicated_pair_exports_two_pair_files(self):
        self.assert_duplicate_export(True, True, 2)
        self.assertEqual({len(read_stl(path)) for path in self.stl_files()}, {len(read_stl(self.stl_files()[0]))})

    def test_pairing_survives_save_and_reload(self):
        self.props.x, self.props.y = 2, 1
        self.create("create_baseplate_with_bin")
        blend = self.folder / "pair.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend))
        bpy.ops.wm.open_mainfile(filepath=str(blend))
        self.props = bpy.context.scene.gridfinity
        self.props.export_path = str(self.folder)
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual([path.name for path in self.stl_files()], ["Gridfinity_Complete_Box_2x1_H42.stl"])

    def world_footprint(self, obj):
        corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
        return [(min(c[axis] for c in corners) * 1000, max(c[axis] for c in corners) * 1000) for axis in (0, 1)]

    def assert_paired_pieces(self, operator, prefix, bed_mm, dovetails, cells=(4, 3)):
        # Box and baseplate are cut at the same seams, so each piece is one box part fused with its baseplate part.
        bed_x, bed_y = bed_mm if isinstance(bed_mm, tuple) else (bed_mm, bed_mm)
        self.props.x, self.props.y = cells
        self.props.print_bed_x, self.props.print_bed_y = bed_x, bed_y
        self.props.baseplate_dovetails = dovetails
        objects = self.create(operator)
        box_parts = [obj for obj in objects if obj.name.startswith(prefix)]
        self.assertGreater(len(box_parts), 1)
        self.assertEqual(len(objects), 2 * len(box_parts))
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual({path.name for path in self.stl_files()}, {f"{part.name}.stl" for part in box_parts})
        for part in box_parts:
            plate = part[EXPORT_PARTNER_KEY]
            self.assertEqual(part.name.rsplit("_Part_", 1)[1], plate.name.rsplit("_Part_", 1)[1])
            triangles = read_stl(self.folder / f"{part.name}.stl")
            for obj in (part, plate):
                obj.data.calc_loop_triangles()
            self.assertEqual(len(triangles), len(part.data.loop_triangles) + len(plate.data.loop_triangles))
            for measured, limit in zip(stl_size_mm(triangles)[:2], (bed_x, bed_y), strict=True):
                self.assertLessEqual(measured, limit + SIZE_TOLERANCE_MM)
            for box_range, plate_range in zip(self.world_footprint(part), self.world_footprint(plate), strict=True):
                for box_edge, plate_edge in zip(box_range, plate_range, strict=True):
                    self.assertAlmostEqual(box_edge, plate_edge, delta=MAX_TAB_REACH_MM + CLEARANCE_MM)

    def test_split_hollow_complete_box_exports_one_file_per_piece(self):
        for dovetails in (True, False):
            with self.subTest(dovetails=dovetails):
                self.setUp()
                self.assert_paired_pieces("create_baseplate_with_bin", "Gridfinity_Complete_Box", 100.0, dovetails)

    def test_split_solid_complete_box_exports_one_file_per_piece(self):
        for dovetails in (True, False):
            with self.subTest(dovetails=dovetails):
                self.setUp()
                self.assert_paired_pieces(
                    "create_baseplate_with_solid_bin", "Gridfinity_Complete_SolidBox", 100.0, dovetails
                )

    def test_complete_box_pieces_fit_beds_just_above_a_cell_multiple(self):
        # The box is inset from its baseplate; a longest tab on the box alone used to push the piece 0.2 mm over.
        for operator, prefix in (
            ("create_baseplate_with_bin", "Gridfinity_Complete_Box"),
            ("create_baseplate_with_solid_bin", "Gridfinity_Complete_SolidBox"),
        ):
            for dovetails in (True, False):
                for cells, bed in (((5, 3), (170.0, 170.0)), ((4, 3), (128.0, 90.0))):
                    with self.subTest(operator=operator, dovetails=dovetails, bed=bed):
                        self.setUp()
                        self.assert_paired_pieces(operator, prefix, bed, dovetails, cells)

    def test_standalone_bin_and_baseplate_export_separately(self):
        self.props.x, self.props.y = 2, 1
        self.create("create_bin")
        self.create("create_baseplate")
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len(self.stl_files()), 2)

    def test_lid_next_to_complete_box_exports_separately(self):
        self.props.x, self.props.y = 2, 1
        self.create("create_baseplate_with_bin")
        self.create("create_lid")
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len(self.stl_files()), 2)
        self.assertIn("Gridfinity_Complete_Box_2x1_H42.stl", [path.name for path in self.stl_files()])

    def test_names_differing_only_in_case_get_distinct_files(self):
        # Case-insensitive filesystems (Windows, macOS) would otherwise overwrite one file with the other.
        self.props.x, self.props.y = 1, 1
        for name in ("Gridfinity_Case", "gridfinity_case"):
            (fresh,) = [obj for obj in self.create("create_baseplate") if obj.name.startswith("Gridfinity_Baseplate")]
            fresh.name = name
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len({path.name.lower() for path in self.stl_files()}), 2)

    def test_selection_and_active_object_are_restored(self):
        self.props.x, self.props.y = 1, 1
        plate = self.create_single("create_baseplate")
        bpy.ops.object.select_all(action="DESELECT")
        plate.select_set(True)
        bpy.context.view_layer.objects.active = plate
        self.export()
        self.assertEqual(bpy.context.view_layer.objects.active, plate)
        self.assertEqual(bpy.context.selected_objects, [plate])

    def test_box_stl_is_in_millimeters(self):
        # Every export is scaled by 1000: an unflagged 83.5 mm bin must not be written as 0.0835.
        self.props.x, self.props.y = 2, 1
        self.create("create_bin")
        self.assertEqual(self.export(), {"FINISHED"})
        (path,) = self.stl_files()
        width = stl_size_mm(read_stl(path))[0]
        self.assertAlmostEqual(width, 2 * PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)

    def test_box_and_lid_at_same_position_export_separately(self):
        # Bin and lid are always separate printable files, even when they sit at the same position.
        self.props.x, self.props.y = 2, 1
        self.create("create_bin")
        self.create("create_lid")
        self.assertEqual(self.export(), {"FINISHED"})
        self.assertEqual(len(self.stl_files()), 2)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
