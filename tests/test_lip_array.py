"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_lip_array.py."""

import sys
import unittest
from itertools import product
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import PITCH_MM, SIZE_TOLERANCE_MM, GridfinityCase, mesh_stats

FLAGS = ("use_magnets", "use_infill", "stackable_baseplate")


class LipArrayTest(GridfinityCase):
    def make_array(self, nx=2, ny=2, **flags):
        self.clear_scene()
        self.props.x, self.props.y = nx, ny
        for flag in FLAGS:
            setattr(self.props, flag, flags.get(flag, False))
        return self.create_single("create_stacking_lip_array")

    def test_every_flag_combination_is_closed_solid(self):
        for values in product((False, True), repeat=3):
            flags = dict(zip(FLAGS, values, strict=True))
            with self.subTest(**flags):
                self.assert_closed_solid(self.make_array(**flags))

    def test_footprint_is_cell_count_times_pitch(self):
        # Corner/edge/cross pieces are merged by marching squares, so the outline must be exactly n * 42 mm.
        for nx, ny in ((1, 1), (3, 2), (2, 4)):
            with self.subTest(nx=nx, ny=ny):
                obj = self.make_array(nx, ny)
                size = mesh_stats(obj).size
                self.assertAlmostEqual(size[0], nx * PITCH_MM, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(size[1], ny * PITCH_MM, delta=SIZE_TOLERANCE_MM)
                self.assertEqual(obj.name, f"Gridfinity_Lip_Array_{nx}x{ny}")

    def test_larger_array_has_proportionally_more_geometry(self):
        small = mesh_stats(self.make_array(2, 2))
        large = mesh_stats(self.make_array(4, 2))
        self.assertGreater(large.volume, small.volume * 1.5)
        self.assertGreater(large.faces, small.faces)

    def test_stackable_underside_adds_height(self):
        plain = mesh_stats(self.make_array())
        stackable = mesh_stats(self.make_array(stackable_baseplate=True))
        self.assertGreater(stackable.size[2], plain.size[2] + 1.0)
        self.assertGreater(stackable.faces, plain.faces)

    def test_magnets_change_geometry_and_add_pockets(self):
        plain = mesh_stats(self.make_array())
        magnets = mesh_stats(self.make_array(use_magnets=True))
        self.assertGreater(magnets.faces, plain.faces * 2)
        self.assertGreater(magnets.size[2], plain.size[2])

    def test_magnet_pockets_add_faces_to_stackable_array(self):
        # The magnet reference pieces are separate solids, so only the pocket detail (faces) is comparable.
        stackable = mesh_stats(self.make_array(stackable_baseplate=True))
        pockets = mesh_stats(self.make_array(stackable_baseplate=True, use_magnets=True))
        self.assertAlmostEqual(pockets.size[2], stackable.size[2], delta=SIZE_TOLERANCE_MM)
        self.assertGreater(pockets.faces, stackable.faces)

    def test_infill_adds_material(self):
        plain = mesh_stats(self.make_array())
        filled = mesh_stats(self.make_array(use_infill=True))
        self.assertGreater(filled.volume, plain.volume)
        self.assertAlmostEqual(filled.size[2], plain.size[2], delta=SIZE_TOLERANCE_MM)


class DrawerGridTest(GridfinityCase):
    def make_grid(self, drawer_x, drawer_y, **flags):
        self.clear_scene()
        self.props.drawer_x, self.props.drawer_y = drawer_x, drawer_y
        for flag in FLAGS:
            setattr(self.props, flag, flags.get(flag, False))
        return self.create_single("create_drawer_fitted_grid")

    def test_grid_is_clipped_to_drawer_size(self):
        # The grid is built with int(drawer / 42 + 1) cells and must then be cut to exactly the drawer size.
        for drawer_x, drawer_y in ((100.0, 90.0), (126.0, 84.0), (150.5, 61.25)):
            with self.subTest(drawer_x=drawer_x, drawer_y=drawer_y):
                grid = self.make_grid(drawer_x, drawer_y)
                size = mesh_stats(grid).size
                self.assertAlmostEqual(size[0], drawer_x, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(size[1], drawer_y, delta=SIZE_TOLERANCE_MM)
                self.assertEqual(grid.name, f"Gridfinity_Drawer_Grid_{int(drawer_x)}x{int(drawer_y)}")
                self.assert_closed_solid(grid)

    def test_clipped_grid_is_smaller_than_full_cell_grid(self):
        grid = mesh_stats(self.make_grid(100.0, 90.0))
        self.clear_scene()
        self.props.x, self.props.y = 3, 3
        full = mesh_stats(self.create_single("create_stacking_lip_array"))
        self.assertLess(grid.volume, full.volume)
        self.assertAlmostEqual(grid.size[2], full.size[2], delta=SIZE_TOLERANCE_MM)

    def test_magnets_and_stackable_underside_keep_clipped_grid_closed(self):
        plain = mesh_stats(self.make_grid(100.0, 90.0))
        for flag in ("use_magnets", "stackable_baseplate"):
            with self.subTest(flag=flag):
                grid = self.make_grid(100.0, 90.0, **{flag: True})
                self.assert_closed_solid(grid)
                stats = mesh_stats(grid)
                self.assertGreater(stats.faces, plain.faces)
                self.assertAlmostEqual(stats.size[0], 100.0, delta=SIZE_TOLERANCE_MM)
                self.assertGreater(stats.size[2], plain.size[2])

    def test_oversized_drawer_is_split_into_printable_parts(self):
        # Drawer grids go through the same print bed splitting as baseplates: every part must fit the bed.
        self.clear_scene()
        self.props.print_bed_x = self.props.print_bed_y = 100.0
        self.props.drawer_x, self.props.drawer_y = 180.0, 90.0
        self.assertEqual(bpy.ops.gridfinity.create_drawer_fitted_grid(), {"FINISHED"})
        prefix = "Gridfinity_Drawer_Grid_180x90_Part"
        parts = [obj for obj in bpy.context.scene.objects if obj.name.startswith(prefix)]
        self.assertGreater(len(parts), 1)
        for part in parts:
            stats = mesh_stats(part)
            self.assertLessEqual(max(stats.size[0], stats.size[1]), 100.0 + SIZE_TOLERANCE_MM)
            self.assert_closed_solid(part)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
