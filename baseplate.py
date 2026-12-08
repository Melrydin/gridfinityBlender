"""Baseplate cell, grid tiling and the stackable underside and solid infill options."""

import math

import bmesh
import bpy

from .constants import (
    BASEPLATE_INSET_THICKNESS_1,
    BASEPLATE_INSET_THICKNESS_2,
    BASEPLATE_INSET_THICKNESS_3,
    BASEPLATE_JOIN_HEIGHT,
    BEVEL_OFFSET,
    BEVEL_PROFILE,
    BEVEL_SEGMENTS,
    GRIDFINITY_CLEARANCE,
    GRIDFINITY_PITCH,
    MAGNET_DEPTH,
    MAGNET_OFFSET_X,
    MAGNET_OFFSET_Y,
    MAGNET_RADIUS,
)

# Mesh property that makes the tiling fill the grooves between neighbouring cells.
BASEPLATE_INFILL_KEY = "gridfinity_baseplate_infill"

HALF_PITCH = GRIDFINITY_PITCH / 2
# (inset, drop) of the foot profile steps; the middle step is a 0.01 mm inset that remove_doubles collapses into a wall.
FOOT_STEPS = (
    (BASEPLATE_INSET_THICKNESS_1, BASEPLATE_INSET_THICKNESS_1 - BASEPLATE_JOIN_HEIGHT),
    (0.00001, BASEPLATE_INSET_THICKNESS_2),
    (BASEPLATE_INSET_THICKNESS_3, BASEPLATE_INSET_THICKNESS_3),
)
FOOT_INSET = sum(inset for inset, _ in FOOT_STEPS)
# Only the rings of the foot profile lie this close to the cell outline; magnet pockets stay further inside.
RING_REACH_LIMIT = FOOT_INSET + 0.0005
SIDES = ((0, -1), (0, 1), (1, -1), (1, 1))
# Must stay below the shortest edge of a tiled stackable + infill mesh (0.17 mm; the unit mesh's is 0.4 mm), or the
# weld would collapse real geometry. test_infill_weld_distance_stays_below_the_shortest_edge pins it.
WELD_DISTANCE = 0.00005
WALL_TOLERANCE = 0.000001
CORNER_MARGIN = 0.0001


def create_foot_cell(clearance: float = 0.0) -> bmesh.types.BMesh:
    """One closed cell: flat top, rounded corners and a stepped foot profile, pulled in by clearance per side."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    vertical_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.5]
    # Give adjacent cells a shared side wall instead of a zero-thickness edge.
    bmesh.ops.scale(bm, vec=(GRIDFINITY_PITCH, GRIDFINITY_PITCH, BASEPLATE_JOIN_HEIGHT), verts=bm.verts)
    bmesh.ops.bevel(
        bm, geom=vertical_edges, offset=BEVEL_OFFSET, segments=BEVEL_SEGMENTS, profile=BEVEL_PROFILE, affect="EDGES"
    )
    bm.faces.ensure_lookup_table()
    bottom_face = min(bm.faces, key=lambda f: f.calc_center_median().z)
    for step, (thickness, drop) in enumerate(FOOT_STEPS):
        bmesh.ops.inset_region(bm, faces=[bottom_face], thickness=thickness + (clearance if step == 0 else 0.0))
        for vert in bottom_face.verts:
            vert.co.z -= drop
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=WELD_DISTANCE)
    return bm


def copy_cell(bm: bmesh.types.BMesh, cell: bmesh.types.BMesh, drop: float) -> None:
    vertices = {vert: bm.verts.new((vert.co.x, vert.co.y, vert.co.z - drop)) for vert in cell.verts}
    for face in cell.faces:
        bm.faces.new([vertices[vert] for vert in face.verts])


def find_flat_face(bm: bmesh.types.BMesh, height: float, direction: int) -> bmesh.types.BMFace:
    return next(
        face
        for face in bm.faces
        if face.normal.z * direction > 0.99 and abs(face.calc_center_median().z - height) < WALL_TOLERANCE
    )


def attach_underside(bm: bmesh.types.BMesh) -> None:
    """
    Hang a second foot cell below, joined through a ledge. Like a bin foot it is 0.25 mm smaller per side than
    the socket, while its rim keeps the full pitch so split parts still meet along their whole height.
    """
    lower = create_foot_cell(GRIDFINITY_CLEARANCE / 2)
    floor = min(vert.co.z for vert in bm.verts)
    height = max(vert.co.z for vert in bm.verts) - floor
    bm.normal_update()
    foot_bottom = find_flat_face(bm, floor, -1)
    copy_cell(bm, lower, height)
    lower.free()
    bm.normal_update()
    ledge_top = find_flat_face(bm, floor, 1)
    bmesh.ops.inset_region(bm, faces=[ledge_top], thickness=FOOT_INSET + GRIDFINITY_CLEARANCE / 2)
    # The smaller foot insets further, so its ring is only close to the foot above; snap it before welding.
    for vert in ledge_top.verts:
        vert.co = min(foot_bottom.verts, key=lambda other: (other.co - vert.co).length).co.copy()
    seam = list(foot_bottom.verts) + list(ledge_top.verts)
    bmesh.ops.delete(bm, geom=[foot_bottom, ledge_top], context="FACES_ONLY")
    bmesh.ops.remove_doubles(bm, verts=seam, dist=WELD_DISTANCE)


def create_baseplate_unit_mesh(stackable: bool = False) -> bmesh.types.BMesh:
    """
    Create a single Gridfinity baseplate unit bmesh restricted to 4.75mm height.
    A stackable unit keeps that profile on top and adds the underside below z = 0.
    """
    bm = create_foot_cell()
    floor = min(vert.co.z for vert in bm.verts)
    if stackable:
        attach_underside(bm)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, -floor), verts=bm.verts)
    return bm


def ring_inset(x: float, y: float, z: float) -> float | None:
    """
    Distance from the rounded cell outline for points on the rings of the upper foot tier, None for anything else.
    Magnet pockets lie further inside, and the underside tier keeps its separate feet so that it still seats.
    """
    corner = HALF_PITCH - BEVEL_OFFSET
    reach_x, reach_y = max(abs(x) - corner, 0.0), max(abs(y) - corner, 0.0)
    if reach_x == 0.0 and reach_y == 0.0:
        return None
    inset = BEVEL_OFFSET - math.hypot(reach_x, reach_y)
    underside = z < -WALL_TOLERANCE or (abs(z) < WALL_TOLERANCE and inset < WALL_TOLERANCE)
    return None if inset >= RING_REACH_LIMIT or underside else inset


def find_wall_side(points: list[tuple[float, float, float]]) -> int | None:
    """Index of the cell side (-x, +x, -y, +y) a face lies on, if any."""
    for side, (axis, sign) in enumerate(SIDES):
        if all(abs(point[axis] * sign - HALF_PITCH) < WALL_TOLERANCE for point in points):
            return side
    return None


def square_corner(point: tuple[float, float, float], inset: float, wall_x: bool, wall_y: bool) -> tuple:
    """
    Replace the rounded corner by a square one, so cells that meet leave no hole at the junction.
    Every ring runs along the two walls (or the foot edge where there is no neighbour) and the corner point.
    """
    x, y, z = point
    corner = HALF_PITCH - BEVEL_OFFSET
    end_x = HALF_PITCH if wall_x else HALF_PITCH - inset
    end_y = HALF_PITCH if wall_y else HALF_PITCH - inset
    start_x, start_y = corner + (inset if wall_x else 0.0), corner + (inset if wall_y else 0.0)
    angle = math.atan2(max(abs(y) - corner, 0.0), max(abs(x) - corner, 0.0))
    first, second = end_y - start_y, end_x - start_x
    travel = angle / (math.pi / 2) * (first + second)
    along = (end_x, start_y + travel) if travel <= first else (end_x - (travel - first), end_y)
    return math.copysign(along[0], x), math.copysign(along[1], y), z


def push_to_walls(point: tuple[float, float, float], inset: float | None, neighbors: tuple[bool, ...]) -> tuple:
    """Move a ring point out to the cell wall on every side that has a neighbour, which fills the groove."""
    x, y, z = point
    if inset is None:
        return point
    wall_x, wall_y = neighbors[1 if x > 0 else 0], neighbors[3 if y > 0 else 2]
    corner = HALF_PITCH - BEVEL_OFFSET
    if (wall_x or wall_y) and abs(x) >= corner - CORNER_MARGIN and abs(y) >= corner - CORNER_MARGIN:
        return square_corner(point, inset, wall_x, wall_y)
    if wall_x:
        x += math.copysign(inset, x)
    if wall_y:
        y += math.copysign(inset, y)
    return x, y, z


def is_wall_face(points: list[tuple[float, float, float]], neighbors: tuple[bool, ...]) -> bool:
    return any(
        neighbors[side] and all(abs(point[axis] * sign - HALF_PITCH) < WALL_TOLERANCE for point in points)
        for side, (axis, sign) in enumerate(SIDES)
    )


def build_tile(unit: bpy.types.Mesh, columns: range, rows: range, filled: bool) -> bmesh.types.BMesh:
    vertices = [tuple(vertex.co) for vertex in unit.vertices]
    insets = [ring_inset(*vertex) if filled else None for vertex in vertices]
    faces = [tuple(polygon.vertices) for polygon in unit.polygons]
    sides = [find_wall_side([vertices[i] for i in face]) for face in faces]
    bm = bmesh.new()
    for x in columns:
        for y in rows:
            neighbors = (x > columns.start, x + 1 < columns.stop, y > rows.start, y + 1 < rows.stop)
            placed = [push_to_walls(vertex, inset, neighbors) for vertex, inset in zip(vertices, insets, strict=True)]
            tile = [bm.verts.new((px + x * GRIDFINITY_PITCH, py + y * GRIDFINITY_PITCH, pz)) for px, py, pz in placed]
            for indices, side in zip(faces, sides, strict=True):
                dropped = (
                    is_wall_face([placed[i] for i in indices], neighbors)
                    if filled
                    else (side is not None and neighbors[side])
                )
                if not dropped:
                    bm.faces.new([tile[i] for i in indices])
    return bm


def tile_baseplate_mesh(unit: bpy.types.Mesh, columns: range, rows: range) -> bmesh.types.BMesh:
    """Tile a closed cell by dropping its shared walls before welding."""
    filled = bool(unit.get(BASEPLATE_INFILL_KEY))
    bm = build_tile(unit, columns, rows, filled)
    if filled:
        # Collapsed corner rings leave points that no face uses any more.
        bmesh.ops.delete(bm, geom=[vert for vert in bm.verts if not vert.link_faces], context="VERTS")
    # The inset rings are not mirror symmetric to the micrometre, so filled walls need the unit's own weld distance.
    seam_distance = WELD_DISTANCE if filled else WALL_TOLERANCE
    bmesh.ops.remove_doubles(bm, verts=[vert for vert in bm.verts if vert.is_boundary], dist=seam_distance)
    return bm


def create_magnet_cutter() -> bmesh.types.BMesh:
    """The cutter for the four magnet pockets of one cell."""
    bm = bmesh.new()
    for sign_x, sign_y in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        cone = bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=64,
            radius1=MAGNET_RADIUS,
            radius2=MAGNET_RADIUS,
            depth=MAGNET_DEPTH,
        )
        bmesh.ops.translate(bm, vec=(sign_x * MAGNET_OFFSET_X, sign_y * MAGNET_OFFSET_Y, 0.0007), verts=cone["verts"])
    return bm


def new_mesh_object(context: bpy.types.Context, name: str, bm: bmesh.types.BMesh) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    context.collection.objects.link(obj)
    return obj


def remove_object_and_mesh(obj: bpy.types.Object) -> None:
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def cut_magnet_pockets(context: bpy.types.Context, obj: bpy.types.Object, stackable: bool) -> None:
    cutter = create_magnet_cutter()
    if stackable:
        # The pockets belong in the bottom of the underside, not in the joint with the plate above it.
        floor = min(vertex.co.z for vertex in obj.data.vertices)
        bmesh.ops.translate(cutter, vec=(0.0, 0.0, floor), verts=cutter.verts)
    cutter_obj = new_mesh_object(context, "Magnet_Cutter", cutter)
    modifier = obj.modifiers.new(name="Gridfinity_Holes", type="BOOLEAN")
    modifier.operation, modifier.object, modifier.solver = "DIFFERENCE", cutter_obj, "EXACT"
    try:
        context.view_layer.update()
        evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
        mesh = bpy.data.meshes.new_from_object(evaluated)
        old_mesh, obj.data = obj.data, mesh
        obj.modifiers.clear()
        bpy.data.meshes.remove(old_mesh)
    except Exception:
        remove_object_and_mesh(obj)
        raise
    finally:
        remove_object_and_mesh(cutter_obj)


def create_baseplate_unit_object(
    context: bpy.types.Context, stackable: bool, filled: bool, use_magnets: bool
) -> bpy.types.Object:
    """The single cell object that print_bed tiles into the final baseplate or its parts."""
    obj = new_mesh_object(context, "Gridfinity_Baseplate", create_baseplate_unit_mesh(stackable))
    if use_magnets:
        cut_magnet_pockets(context, obj, stackable)
    # Set last: the Boolean modifier replaces the mesh and drops its custom properties.
    obj.data[BASEPLATE_INFILL_KEY] = filled
    return obj
