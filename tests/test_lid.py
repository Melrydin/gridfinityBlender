"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_lid.py."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import (
    CLEARANCE_MM,
    LID_PLUG_HEIGHT_MM,
    LID_PROFILE_HEIGHT_MM,
    PITCH_MM,
    SIZE_TOLERANCE_MM,
    GridfinityCase,
    mesh_stats,
)

DEFAULT_THICKNESS_MM = 2.0
DEFAULT_WALL_MM = 1.2
DEFAULT_TOLERANCE_MM = 0.15


class LidTest(GridfinityCase):
    def setUp(self):
        super().setUp()
        self.props.x, self.props.y = 2, 1
        self.props.lid_thickness = DEFAULT_THICKNESS_MM
        self.props.lid_tolerance = DEFAULT_TOLERANCE_MM
        self.props.bin_wall_thickness = DEFAULT_WALL_MM

    def make_lid(self, **options):
        for key, value in options.items():
            setattr(self.props, key, value)
        return self.create_single("create_lid")

    def plug_width_mm(self, lid):
        """X extent of the vertices below the plate, i.e. the alignment plug."""
        points = [lid.matrix_world @ vertex.co for vertex in lid.data.vertices]
        plug = [point.x * 1000 for point in points if point.z * 1000 < LID_PLUG_HEIGHT_MM * 0.5]
        return max(plug) - min(plug)

    def test_plate_size_matches_bin_outline_minus_clearance(self):
        # A lid must match the bin footprint (n * 42 mm minus the 0.5 mm clearance), not the grid pitch.
        lid = self.make_lid()
        size = mesh_stats(lid).size
        self.assertAlmostEqual(size[0], 2 * PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)
        self.assertAlmostEqual(size[1], 1 * PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)

    def test_height_is_plug_plus_thickness(self):
        for thickness in (1.0, 2.0, 3.0):
            with self.subTest(thickness=thickness):
                self.clear_scene()
                lid = self.make_lid(lid_thickness=thickness)
                stats = mesh_stats(lid)
                self.assertAlmostEqual(stats.size[2], LID_PLUG_HEIGHT_MM + thickness, delta=SIZE_TOLERANCE_MM)
                self.assertEqual(lid.name, f"Gridfinity_Lid_2x1_T{int(thickness)}")

    def test_plug_is_inset_by_wall_plus_half_tolerance(self):
        # The plug has to slide into the bin opening: wall thickness plus half the fit tolerance per side.
        for wall, tolerance in ((1.2, 0.15), (2.0, 0.4)):
            with self.subTest(wall=wall, tolerance=tolerance):
                self.clear_scene()
                lid = self.make_lid(bin_wall_thickness=wall, lid_tolerance=tolerance)
                expected = 2 * PITCH_MM - CLEARANCE_MM - 2 * (wall + tolerance / 2)
                self.assertAlmostEqual(self.plug_width_mm(lid), expected, delta=SIZE_TOLERANCE_MM)

    def test_lid_is_centered_on_origin_and_sits_on_floor(self):
        lid = self.make_lid()
        corners = [lid.matrix_world @ vertex.co for vertex in lid.data.vertices]
        self.assertAlmostEqual((max(c.x for c in corners) + min(c.x for c in corners)) / 2, 0, places=6)
        self.assertAlmostEqual((max(c.y for c in corners) + min(c.y for c in corners)) / 2, 0, places=6)
        self.assertAlmostEqual(mesh_stats(lid).lower_z, 0, delta=SIZE_TOLERANCE_MM)

    def test_stacking_profile_adds_height_and_faces(self):
        plain = mesh_stats(self.make_lid())
        self.clear_scene()
        profiled = mesh_stats(self.make_lid(lid_add_profile=True))
        self.assertAlmostEqual(profiled.size[2] - plain.size[2], LID_PROFILE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)
        self.assertGreater(profiled.faces, plain.faces)
        self.assertAlmostEqual(profiled.size[0], plain.size[0], delta=SIZE_TOLERANCE_MM)

    def test_volume_matches_slab_plus_plug(self):
        # A leftover inner face once double counted the plug (about +18 percent). Slab plus plug, rounded
        # corners ignored, must be within 5 percent.
        lid = self.make_lid()
        width, depth = 2 * PITCH_MM - CLEARANCE_MM, PITCH_MM - CLEARANCE_MM
        plug_inset = 2 * (DEFAULT_WALL_MM + DEFAULT_TOLERANCE_MM / 2)
        plate = width * depth * DEFAULT_THICKNESS_MM
        plug = (width - plug_inset) * (depth - plug_inset) * LID_PLUG_HEIGHT_MM
        estimate = plate + plug
        self.assertAlmostEqual(mesh_stats(lid).volume / estimate, 1.0, delta=0.05)

    def test_plain_lid_is_closed_manifold(self):
        # create_lid_mesh once kept the original bottom face inside the solid: 68 edges shared by three faces.
        self.assert_closed_solid(self.make_lid())

    def test_profiled_lid_is_closed_manifold(self):
        # The stacking profile builds on the plain lid, so it must stay closed too.
        self.assert_closed_solid(self.make_lid(lid_add_profile=True))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
