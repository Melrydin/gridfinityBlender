"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_shading.py."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import GridfinityCase

GENERATORS = (
    "create_baseplate",
    "create_bin",
    "create_solid_bin",
    "create_baseplate_with_bin",
    "create_stacking_lip_array",
    "create_drawer_fitted_grid",
    "create_lid",
)


class ShadingTest(GridfinityCase):
    """Rebuilt dovetail meshes once came out smooth shaded because the sharp_face attribute was missing."""

    def configure(self, split):
        self.props.x = self.props.y = 3
        self.props.drawer_x, self.props.drawer_y = 180.0, 90.0
        self.props.use_magnets = True
        self.props.baseplate_dovetails = True
        self.props.split_to_fit_print_bed = split
        self.props.print_bed_x = self.props.print_bed_y = 100.0

    def test_no_polygon_is_smooth_for_any_generator(self):
        for split in (False, True):
            for operator in GENERATORS:
                with self.subTest(operator=operator, split=split):
                    self.clear_scene()
                    self.configure(split)
                    objects = self.create(operator)
                    self.assertTrue(objects)
                    for obj in objects:
                        self.assertFalse(any(polygon.use_smooth for polygon in obj.data.polygons), obj.name)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
