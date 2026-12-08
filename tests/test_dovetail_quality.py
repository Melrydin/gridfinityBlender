"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_dovetail_quality.py."""

import sys
import unittest
from pathlib import Path
from unittest import mock

import bmesh
import bpy
from mathutils import kdtree

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import GridfinityCase, addon

ZERO_AREA_MM2 = 1e-4
SLIVER_RATIO = 1e-4
DUPLICATE_DISTANCE = 1e-7


def mesh_defects(obj):
    """Count zero-area triangles, slivers (height over longest edge), zero-length edges and duplicate vertices."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        zero = slivers = 0
        for face in bm.faces:
            area_mm2 = face.calc_area() * 1e6
            longest = max(edge.calc_length() for edge in face.edges)
            zero += area_mm2 < ZERO_AREA_MM2
            slivers += longest > 0 and 2 * face.calc_area() / longest / longest < SLIVER_RATIO
        tree = kdtree.KDTree(len(bm.verts))
        for index, vertex in enumerate(bm.verts):
            tree.insert(vertex.co, index)
        tree.balance()
        duplicates = sum(len(tree.find_range(vertex.co, DUPLICATE_DISTANCE)) > 1 for vertex in bm.verts)
        return zero, slivers, sum(edge.calc_length() < DUPLICATE_DISTANCE for edge in bm.edges), duplicates
    finally:
        bm.free()


class DovetailQualityTest(GridfinityCase):
    """Window sewing can leave slivers, zero-area triangles and doubled vertices around the seams."""

    def split_parts(self, operator, x, y, bed, **flags):
        self.clear_scene()
        self.props.x, self.props.y = x, y
        self.props.baseplate_dovetails = True
        self.props.split_to_fit_print_bed = True
        self.props.print_bed_x = self.props.print_bed_y = bed
        for name, value in flags.items():
            setattr(self.props, name, value)
        parts = self.create(operator)
        self.assertGreater(len(parts), 1)
        return parts

    def record_joints(self, create):
        """Run create() and return its result with the (axis, direction, plane, center) of every accepted joint."""
        joints, cut_joint = [], addon.dovetails.cut_joint

        def recording(tools, donor, receiver, joint, *rest):
            cut_joint(tools, donor, receiver, joint, *rest)
            joints.append((joint.axis, joint.direction, round(joint.plane * 1e6), round(joint.center * 1e6)))

        with mock.patch.object(addon.dovetails, "cut_joint", recording):
            return create(), joints

    def test_magnet_baseplate_seams_are_clean(self):
        for part in self.split_parts("create_baseplate", 8, 8, 90.0, use_magnets=True):
            with self.subTest(part=part.name):
                self.assertEqual(mesh_defects(part), (0, 0, 0, 0))
                self.assert_closed_solid(part)

    def test_magnet_lip_array_seams_stay_within_the_reference_counts(self):
        # Reference counts of the full-mesh cut: 7 zero-area triangles and 7 slivers in total.
        parts = self.split_parts("create_stacking_lip_array", 6, 3, 60.0, use_magnets=True)
        totals = [sum(column) for column in zip(*(mesh_defects(part) for part in parts), strict=True)]
        self.assertLessEqual(totals[0], 7)
        self.assertLessEqual(totals[1], 7)
        self.assertEqual(totals[2:], [0, 0])
        for part in parts:
            self.assert_closed_solid(part)

    def test_large_filled_lip_array_has_no_zero_area_triangles(self):
        # The full-mesh cut leaves 111 slivers here.
        parts = self.split_parts(
            "create_stacking_lip_array",
            8,
            8,
            90.0,
            use_magnets=True,
            use_infill=True,
            stackable_baseplate=True,
        )
        totals = [sum(column) for column in zip(*(mesh_defects(part) for part in parts), strict=True)]
        self.assertEqual(totals[0], 0)
        self.assertLessEqual(totals[1], 111)
        self.assertEqual(totals[2:], [0, 0])

    def test_drawer_joints_sit_where_the_full_mesh_cut_put_them(self):
        # Joint probing must ray cast the original polygons; recorded from the full-mesh cut.
        self.clear_scene()
        self.props.print_bed_x = self.props.print_bed_y = 120.0
        self.props.drawer_x, self.props.drawer_y = 400.5, 300.5
        self.props.baseplate_dovetails = True
        self.props.use_infill = True
        _, joints = self.record_joints(lambda: self.create("create_drawer_fitted_grid"))
        self.assertEqual(len(joints), 31)
        self.assertIn((0, 1, 336000, 176698), joints)
        self.assertNotIn((0, 1, 336000, 206082), joints)

    def test_failing_windows_fall_back_to_the_full_mesh_cut_without_moving_joints(self):
        def build():
            return self.split_parts(
                "create_stacking_lip_array",
                8,
                8,
                90.0,
                use_magnets=True,
                use_infill=True,
                stackable_baseplate=True,
            )

        _, expected = self.record_joints(build)
        with mock.patch.object(addon.dovetail_cut, "open_window", side_effect=ValueError("injected")):
            parts, joints = self.record_joints(build)
        self.assertEqual(joints, expected)
        self.assertEqual(set(bpy.data.meshes), {part.data for part in parts})
        for part in parts:
            self.assert_closed_solid(part)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
