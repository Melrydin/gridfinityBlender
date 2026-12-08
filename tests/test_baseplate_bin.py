"""Run: blender -b --factory-startup --python-exit-code 1 --python tests/test_baseplate_bin.py."""

import math
import sys
import unittest
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Blender does not put the script folder on sys.path
from helpers import (
    BASEPLATE_HEIGHT_MM,
    CLEARANCE_MM,
    MAGNET_DEPTH_MM,
    MAGNET_RADIUS_MM,
    PITCH_MM,
    SIZE_TOLERANCE_MM,
    GridfinityCase,
    addon,
    mesh_stats,
)

MAGNET_POCKET_VOLUME_MM3 = math.pi * MAGNET_RADIUS_MM**2 * MAGNET_DEPTH_MM


def topology(obj):
    """Connected shell count and total genus of a closed mesh, from the Euler characteristic."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        seen, shells = set(), 0
        for start in bm.verts:
            if start in seen:
                continue
            shells += 1
            pending = [start]
            seen.add(start)
            while pending:
                for edge in pending.pop().link_edges:
                    for other in edge.verts:
                        if other not in seen:
                            seen.add(other)
                            pending.append(other)
        euler = len(bm.verts) - len(bm.edges) + len(bm.faces)
        return shells, (2 * shells - euler) // 2
    finally:
        bm.free()


def first_hit_z_mm(obj, x_mm, y_mm, from_below):
    """Z in mm of the first surface met by a vertical ray through the object's world-space (x, y)."""
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.transform(obj.matrix_world)
        tree = BVHTree.FromBMesh(bm)
        low, high = min(v.co.z for v in bm.verts), max(v.co.z for v in bm.verts)
        start, direction = (low - 0.001, 1.0) if from_below else (high + 0.001, -1.0)
        hit = tree.ray_cast(Vector((x_mm / 1000, y_mm / 1000, start)), Vector((0.0, 0.0, direction)))[0]
        return None if hit is None else hit.z * 1000
    finally:
        bm.free()


OPTION_COMBINATIONS = [
    {"stackable_baseplate": stackable, "use_infill": infill, "use_magnets": magnets}
    for stackable in (False, True)
    for infill in (False, True)
    for magnets in (False, True)
]


def overlap_volume_mm3(obj, other):
    """Exact Boolean intersection volume of two objects, from a temporary evaluated copy."""
    modifier = obj.modifiers.new("Overlap", "BOOLEAN")
    modifier.operation, modifier.object, modifier.solver = "INTERSECT", other, "EXACT"
    bpy.context.view_layer.update()
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    obj.modifiers.remove(modifier)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return bm.calc_volume(signed=True) * 1e9 if bm.faces else 0.0
    finally:
        bm.free()
        bpy.data.meshes.remove(mesh)


class BaseplateTest(GridfinityCase):
    def make_baseplate(self, nx=2, ny=2, **options):
        self.clear_scene()
        self.reset_props()
        self.props.x, self.props.y = nx, ny
        for key, value in options.items():
            setattr(self.props, key, value)
        return self.create_single("create_baseplate")

    def test_baseplate_is_closed_solid_with_pitch_footprint(self):
        for nx, ny in ((1, 1), (3, 1), (2, 2)):
            with self.subTest(nx=nx, ny=ny):
                plate = self.make_baseplate(nx, ny)
                stats = mesh_stats(plate)
                self.assert_closed_solid(plate)
                self.assertAlmostEqual(stats.size[0], nx * PITCH_MM, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(stats.size[1], ny * PITCH_MM, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(stats.size[2], BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)
                self.assertEqual(plate.name, f"Gridfinity_Baseplate_{nx}x{ny}")

    def test_volume_and_faces_scale_with_cell_count(self):
        # Tiling repeats the unit cell, so volume is linear in the number of cells.
        unit = mesh_stats(self.make_baseplate(1, 1))
        for nx, ny in ((3, 1), (2, 2)):
            with self.subTest(nx=nx, ny=ny):
                stats = mesh_stats(self.make_baseplate(nx, ny))
                self.assertAlmostEqual(stats.volume / (unit.volume * nx * ny), 1.0, delta=0.001)
                self.assertGreater(stats.faces, unit.faces * nx * ny * 0.9)

    def test_baseplate_is_marked_for_millimeter_export(self):
        self.assertTrue(self.make_baseplate(1, 1).get(addon.print_bed.BASEPLATE_MM_EXPORT))

    def test_magnet_pockets_remove_bounded_volume(self):
        # Four pockets per cell: the removed volume cannot exceed the full cylinders, and must be substantial.
        plain = mesh_stats(self.make_baseplate(2, 2))
        magnets_plate = self.make_baseplate(2, 2, use_magnets=True)
        magnets = mesh_stats(magnets_plate)
        self.assert_closed_solid(magnets_plate)
        removed = plain.volume - magnets.volume
        self.assertGreater(magnets.faces, plain.faces)
        self.assertGreater(removed, 16 * MAGNET_POCKET_VOLUME_MM3 * 0.4)
        self.assertLessEqual(removed, 16 * MAGNET_POCKET_VOLUME_MM3)
        self.assertAlmostEqual(magnets.size[2], plain.size[2], delta=SIZE_TOLERANCE_MM)

    def test_stackable_option_adds_the_underside_below_the_plate(self):
        # The plate profile stays on top (z 0 to 4.75 mm) and a second foot layer hangs below it.
        plain = mesh_stats(self.make_baseplate(2, 2))
        plate = self.make_baseplate(2, 2, stackable_baseplate=True)
        stackable = mesh_stats(plate)
        self.assert_closed_solid(plate)
        self.assertAlmostEqual(stackable.size[2], plain.size[2] + BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)
        self.assertAlmostEqual(stackable.lower_z, -BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)
        self.assertAlmostEqual(stackable.size[0], plain.size[0], delta=SIZE_TOLERANCE_MM)
        self.assertGreater(stackable.volume, plain.volume * 1.9)

    def test_infill_option_fills_the_grooves_between_cells(self):
        plain = mesh_stats(self.make_baseplate(2, 2))
        filled_plate = self.make_baseplate(2, 2, use_infill=True)
        filled = mesh_stats(filled_plate)
        self.assert_closed_solid(filled_plate)
        self.assertGreater(filled.volume, plain.volume)
        self.assertAlmostEqual(filled.size[0], plain.size[0], delta=SIZE_TOLERANCE_MM)
        self.assertAlmostEqual(filled.size[2], plain.size[2], delta=SIZE_TOLERANCE_MM)

    def test_infill_leaves_a_single_cell_unchanged(self):
        # A lone cell has no neighbour, so there is no groove to fill.
        plain = mesh_stats(self.make_baseplate(1, 1))
        filled = mesh_stats(self.make_baseplate(1, 1, use_infill=True))
        self.assertEqual((filled.faces, round(filled.volume, 3)), (plain.faces, round(plain.volume, 3)))

    def test_every_option_combination_is_one_closed_shell(self):
        # A pocket sealed inside the solid would show up as an extra shell, so count them.
        for options in OPTION_COMBINATIONS:
            for size in (1, 2, 3):
                with self.subTest(size=size, **options):
                    plate = self.make_baseplate(size, size, **options)
                    self.assert_closed_solid(plate)
                    self.assertEqual(topology(plate)[0], 1)

    def test_infill_plugs_the_holes_at_cell_junctions(self):
        # The reference "filled X" and "flat T" pieces are solid at the junctions: no genus left in the plate.
        for size in (2, 3):
            with self.subTest(size=size):
                self.assertGreater(topology(self.make_baseplate(size, size))[1], 0)
                filled = self.make_baseplate(size, size, use_infill=True)
                self.assertEqual(topology(filled), (1, 0))
        plate = self.make_baseplate(2, 2, use_infill=True)
        self.assertAlmostEqual(first_hit_z_mm(plate, 0.0, 0.0, False), BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)
        self.assertIsNotNone(first_hit_z_mm(plate, 0.0, PITCH_MM - 0.1, False))

    def test_magnet_pockets_open_at_the_bottom_face(self):
        # With a stackable underside the pockets must be cut from its bottom, not from the joint above it.
        for stackable in (False, True):
            with self.subTest(stackable=stackable):
                plate = self.make_baseplate(2, 2, use_magnets=True, stackable_baseplate=stackable, use_infill=stackable)
                bottom = mesh_stats(plate).lower_z
                for x, y in ((8.0, 8.0), (34.0, 8.0), (-8.0, -34.0), (-34.0, -34.0)):
                    ceiling = first_hit_z_mm(plate, x, y, True)
                    self.assertAlmostEqual(ceiling, bottom + MAGNET_DEPTH_MM - 1.0, delta=SIZE_TOLERANCE_MM)

    def test_underside_foot_is_a_bin_foot_smaller_than_the_socket(self):
        # The underside has to seat in a socket of the same pitch, so its foot keeps the 0.25 mm per side bin
        # clearance: the bottom face is 0.5 mm narrower than the plate's own foot bottom.
        def bottom_width_mm(plate):
            points = [plate.matrix_world @ vertex.co for vertex in plate.data.vertices]
            lowest = min(point.z for point in points)
            bottom = [point.x for point in points if point.z - lowest < SIZE_TOLERANCE_MM / 1000]
            return (max(bottom) - min(bottom)) * 1000

        plain = bottom_width_mm(self.make_baseplate(1, 1))
        stackable = bottom_width_mm(self.make_baseplate(1, 1, stackable_baseplate=True))
        self.assertAlmostEqual(plain - stackable, CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)

    def test_stackable_baseplate_keeps_its_junction_loops_without_infill(self):
        # Without infill the loops are the open junction shafts (1, 4 and 6 interior junctions for 2x2, 3x3 and
        # 4x3) plus one groove tunnel per shared cell edge (4, 12 and 17), which adds up to the pinned genus.
        for size, genus in (((2, 2), 5), ((3, 3), 16), ((4, 3), 23)):
            with self.subTest(size=size):
                self.assertEqual(topology(self.make_baseplate(*size, stackable_baseplate=True)), (1, genus))

    def test_stackable_infill_underside_still_seats_into_a_lip_array(self):
        # Infill only fills the upper tier: the underside keeps single feet with clearance and fits the socket.
        for size in (2, 3):
            for infill in (False, True):
                with self.subTest(size=size, infill=infill):
                    self.clear_scene()
                    self.reset_props()
                    self.props.x = self.props.y = size
                    lip = self.create_single("create_stacking_lip_array")
                    self.props.stackable_baseplate, self.props.use_infill = True, infill
                    plate = [o for o in self.create("create_baseplate") if o.name.startswith("Gridfinity_Baseplate")][0]
                    plate.location.z = BASEPLATE_HEIGHT_MM / 1000  # feet down in the socket, tier above it
                    self.assertLess(overlap_volume_mm3(plate, lip), 1.0)

    def test_overlap_check_detects_filled_grooves_in_a_lip_array(self):
        # Control for the seating test: a filled plate has material where the lip array's frame is.
        self.props.x = self.props.y = 2
        lip = self.create_single("create_stacking_lip_array")
        self.props.use_infill = True
        plate = [o for o in self.create("create_baseplate") if o.name.startswith("Gridfinity_Baseplate")][0]
        self.assertGreater(overlap_volume_mm3(plate, lip), 50.0)

    def test_infill_weld_distance_stays_below_the_shortest_edge(self):
        plate = self.make_baseplate(3, 3, stackable_baseplate=True, use_infill=True)
        vertices = plate.data.vertices
        shortest = min((vertices[a].co - vertices[b].co).length for a, b in (e.vertices for e in plate.data.edges))
        self.assertGreater(shortest, addon.baseplate.WELD_DISTANCE)

    def test_split_baseplate_with_all_options_gives_closed_joined_parts(self):
        # Every part comes out of the tiling, so the option geometry has to survive splitting and dovetails.
        self.props.x, self.props.y = 4, 3
        for key, value in dict(
            stackable_baseplate=True,
            use_infill=True,
            use_magnets=True,
            split_to_fit_print_bed=True,
            print_bed_x=100.0,
            print_bed_y=100.0,
            baseplate_dovetails=True,
        ).items():
            setattr(self.props, key, value)
        parts = [obj for obj in self.create("create_baseplate") if "_Part_" in obj.name]
        self.assertGreater(len(parts), 1)
        for part in parts:
            with self.subTest(part=part.name):
                self.assert_closed_solid(part)
                self.assertTrue(part.get(addon.print_bed.BASEPLATE_MM_EXPORT))
                self.assertAlmostEqual(mesh_stats(part).size[2], 2 * BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)


class BinTest(GridfinityCase):
    def make_bin(self, operator="create_bin", **options):
        self.clear_scene()
        self.reset_props()
        self.props.x, self.props.y = 2, 1
        for key, value in options.items():
            setattr(self.props, key, value)
        return self.create_single(operator)

    def test_hollow_and_solid_bins_are_closed_with_outer_size(self):
        # Bin outline is n * 42 mm minus the 0.5 mm clearance; height is gridfinity_z * 7 mm (official units).
        for operator in ("create_bin", "create_solid_bin"):
            with self.subTest(operator=operator):
                obj = self.make_bin(operator, gridfinity_z=3)
                stats = mesh_stats(obj)
                self.assert_closed_solid(obj)
                self.assertAlmostEqual(stats.size[0], 2 * PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(stats.size[1], PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)
                self.assertAlmostEqual(stats.size[2], 21.0, delta=SIZE_TOLERANCE_MM)

    def test_absolute_height_replaces_official_units(self):
        stats = mesh_stats(self.make_bin(use_official_height=False, bin_height=30.0, gridfinity_z=6))
        self.assertAlmostEqual(stats.size[2], 30.0, delta=SIZE_TOLERANCE_MM)

    def test_bin_sits_on_top_of_baseplate(self):
        # The bin origin is lifted by the baseplate height so a complete box stacks on its baseplate.
        obj = self.make_bin()
        self.assertAlmostEqual(mesh_stats(obj).lower_z, BASEPLATE_HEIGHT_MM, delta=SIZE_TOLERANCE_MM)

    def test_solid_bin_holds_far_more_material_than_hollow(self):
        hollow = mesh_stats(self.make_bin())
        solid = mesh_stats(self.make_bin("create_solid_bin"))
        self.assertGreater(solid.volume, hollow.volume * 3)

    def test_thicker_walls_add_material(self):
        thin = mesh_stats(self.make_bin(bin_wall_thickness=1.2))
        thick = mesh_stats(self.make_bin(bin_wall_thickness=2.0))
        self.assertGreater(thick.volume, thin.volume)

    def test_stacking_profile_keeps_height_and_changes_shape(self):
        # The profile is cut into the rim, so the bin does not get taller but gains faces and material.
        for operator in ("create_bin", "create_solid_bin"):
            with self.subTest(operator=operator):
                plain = mesh_stats(self.make_bin(operator))
                profiled_obj = self.make_bin(operator, bin_add_profile=True)
                profiled = mesh_stats(profiled_obj)
                self.assert_closed_solid(profiled_obj)
                self.assertAlmostEqual(profiled.size[2], plain.size[2], delta=SIZE_TOLERANCE_MM)
                self.assertGreater(profiled.faces, plain.faces)
                self.assertNotAlmostEqual(profiled.volume, plain.volume, delta=1.0)

    def test_complete_box_creates_matching_baseplate_and_box(self):
        self.props.x, self.props.y = 2, 1
        objects = self.create("create_baseplate_with_bin")
        plates = [o for o in objects if o.name.startswith("Gridfinity_Baseplate")]
        boxes = [o for o in objects if o.name.startswith("Gridfinity_Complete_Box")]
        self.assertEqual((len(plates), len(boxes)), (1, 1))
        plate, box = plates[0], boxes[0]
        self.assertAlmostEqual(mesh_stats(plate).size[0], 2 * PITCH_MM, delta=SIZE_TOLERANCE_MM)
        self.assertAlmostEqual(mesh_stats(box).size[0], 2 * PITCH_MM - CLEARANCE_MM, delta=SIZE_TOLERANCE_MM)
        self.assert_closed_solid(plate)
        self.assert_closed_solid(box)

    def test_complete_solid_box_creates_baseplate_and_solid_box(self):
        objects = self.create("create_baseplate_with_solid_bin")
        self.assertEqual(sorted(o.name.split("_")[1] for o in objects), ["Baseplate", "Complete"])
        for obj in objects:
            self.assert_closed_solid(obj)


class LeakTest(GridfinityCase):
    # CLAUDE.md: meshes, objects and curves made during generation must not leak.
    OPERATORS = (
        "create_lid",
        "create_baseplate",
        "create_bin",
        "create_solid_bin",
        "create_baseplate_with_bin",
        "create_stacking_lip_array",
        "create_drawer_fitted_grid",
    )

    def stray_datablocks(self, collection, owned):
        return sorted(item.name for item in collection if item.name not in owned)

    def assert_no_leftovers(self, objects):
        self.assertEqual(self.stray_datablocks(bpy.data.objects, {obj.name for obj in objects}), [])
        self.assertEqual(self.stray_datablocks(bpy.data.meshes, {obj.data.name for obj in objects}), [])
        self.assertEqual(self.stray_datablocks(bpy.data.curves, set()), [])

    def test_operators_leave_only_their_result_datablocks(self):
        self.props.drawer_x = self.props.drawer_y = 100.0
        self.props.use_magnets = True
        for operator in self.OPERATORS:
            with self.subTest(operator=operator):
                self.clear_scene()
                objects = self.create(operator)
                self.assert_no_leftovers(objects)

    def test_labelled_bin_leaves_no_curve_or_helper_objects(self):
        self.props.bin_add_label_tab = True
        self.props.label_text = "Screws"
        objects = self.create("create_bin")
        self.assert_no_leftovers(objects)

    def test_clearing_returns_datablock_counts_to_baseline(self):
        baseline = [len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.curves)]
        self.props.bin_add_label_tab = True
        self.props.label_text = "Screws"
        self.create("create_bin")
        self.create("create_baseplate")
        self.clear_scene()
        self.assertEqual([len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.curves)], baseline)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
