"""Shared setup for the geometry tests: addon loading, spec constants and a base test case."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import bmesh
import bpy

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "gridfinity_geometry_test_addon", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)

# Gridfinity specification values, hard-coded on purpose so a wrong constant in the addon fails the tests.
PITCH_MM = 42.0
CLEARANCE_MM = 0.5
BASEPLATE_HEIGHT_MM = 4.75
LID_PLUG_HEIGHT_MM = 3.0
LID_PROFILE_HEIGHT_MM = 4.4
MAGNET_RADIUS_MM = 3.25
MAGNET_DEPTH_MM = 3.4
SIZE_TOLERANCE_MM = 0.01  # Mesh coordinates are float32 meters.


def mesh_stats(obj):
    """World-space facts about a mesh object: size and lower z in mm, volume in mm3, open edge count."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.transform(obj.matrix_world)
        bounds = [(min(v.co[a] for v in bm.verts) * 1000, max(v.co[a] for v in bm.verts) * 1000) for a in range(3)]
        return SimpleNamespace(
            faces=len(bm.faces),
            open_edges=sum(1 for e in bm.edges if not (e.is_manifold and e.is_contiguous)),
            volume=bm.calc_volume(signed=True) * 1e9,
            size=tuple(upper - lower for lower, upper in bounds),
            lower_z=bounds[2][0],
        )
    finally:
        bm.free()


class GridfinityCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        addon.register()

    @classmethod
    def tearDownClass(cls):
        addon.unregister()

    def setUp(self):
        self.clear_scene()
        self.props = bpy.context.scene.gridfinity
        self.reset_props()

    def tearDown(self):
        self.clear_scene()

    def reset_props(self):
        for key in list(self.props.keys()):
            del self.props[key]

    def clear_scene(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in list(bpy.data.meshes):
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)

    def create(self, operator):
        self.assertEqual(getattr(bpy.ops.gridfinity, operator)(), {"FINISHED"})
        return [obj for obj in bpy.context.scene.objects if obj.name.startswith("Gridfinity")]

    def create_single(self, operator):
        objects = self.create(operator)
        self.assertEqual(len(objects), 1, [obj.name for obj in objects])
        return objects[0]

    def assert_closed_solid(self, obj):
        stats = mesh_stats(obj)
        self.assertEqual(stats.open_edges, 0)
        self.assertGreater(stats.volume, 0)
