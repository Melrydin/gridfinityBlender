import bmesh
import os
import mathutils
import math
import bpy
from bisect import bisect_right
from dataclasses import dataclass
from typing import List, Tuple, Dict, Optional, Union

# Gridfinity-Constants
GRIDFINITY_PITCH = 0.042
GRIDFINITY_CLEARANCE = 0.0005
GRIDFINITY_BASE_HEIGHT = 0.00475
BASEPLATE_JOIN_HEIGHT = 0.0004

# Geometry-Constants
BEVEL_OFFSET = 0.0075
BEVEL_SEGMENTS = 16
BEVEL_PROFILE = 0.5

# Baseplate-Constants
BASEPLATE_INSET_THICKNESS_1 = 0.00215
BASEPLATE_INSET_THICKNESS_2 = 0.0018
BASEPLATE_INSET_THICKNESS_3 = 0.0008

# Magnet-Constants
MAGNET_RADIUS = 0.00325
MAGNET_DEPTH = 0.0034
MAGNET_OFFSET_X = 0.013
MAGNET_OFFSET_Y = 0.013

# Bin-Constants
BIN_INSET_THICKNESS = 0.0019
BIN_INSET_DEPTH_1 = 0.0019
BIN_INSET_DEPTH_2 = 0.0018
BIN_INSET_DEPTH_3 = 0.0007
BIN_DROP_HEIGHT = 0.00045
BIN_PROFILE_DEPTH = 0.0044
BIN_INNER_BEVEL = 0.001
SCOOP_SEGMENTS = 32
SCOOP_CUT_TOLERANCE = 0.0000005

# Label-Tab-Constants
LABEL_TAB_HEIGHT = 0.01
LABEL_TAB_ANGLE_DEPTH = 0.006
LABEL_TAB_SIDE_MARGIN = 0.004

# Lid-Constants
LID_PLUG_HEIGHT = 0.003
LID_WALL_INSET = 0.0019
LID_WALL_DEPTH_1 = 0.0019
LID_WALL_DEPTH_2 = 0.0018
LID_WALL_DEPTH_3 = 0.0007
LID_DROP_HEIGHT = 0.00045
LID_LIP_TOTAL_HEIGHT = 0.0044

# Text Object Constants
TEXT_SCALE_FACTOR = 0.005


@dataclass(frozen=True)
class LabelSurface:
    left: float
    right: float
    wall: float
    bottom: float
    top: float
    depth: float
    compartment: tuple[int, int]
    axis: int
    direction: int


@dataclass
class BinCavity:
    opening: List[mathutils.Vector]
    faces: set[bmesh.types.BMFace]

    @property
    def bounds(self):
        return tuple((min(point[i] for point in self.opening), max(point[i] for point in self.opening))
                     for i in (0, 1))

# Cache
_GEOMETRY_CACHE = {}


def create_baseplate_unit_mesh() -> bmesh.types.BMesh:
    """
    Create a single Gridfinity baseplate unit bmesh restricted to 4.75mm height.
    """
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)

    vertical_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.5]

    # Give adjacent cells a shared side wall instead of a zero-thickness edge.
    bmesh.ops.scale(bm, vec=(GRIDFINITY_PITCH, GRIDFINITY_PITCH, BASEPLATE_JOIN_HEIGHT), verts=bm.verts)

    bmesh.ops.bevel(
        bm,
        geom=vertical_edges,
        offset=BEVEL_OFFSET,
        segments=BEVEL_SEGMENTS,
        profile=BEVEL_PROFILE,
        affect='EDGES'
    )

    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    bottom_face = min(bm.faces, key=lambda f: f.calc_center_median().z)

    if bottom_face:
        bmesh.ops.inset_region(bm, faces=[bottom_face], thickness=BASEPLATE_INSET_THICKNESS_1)
        for vert in bottom_face.verts:
            vert.co.z -= BASEPLATE_INSET_THICKNESS_1 - BASEPLATE_JOIN_HEIGHT

        bmesh.ops.inset_region(bm, faces=[bottom_face], thickness=0.00001)
        for vert in bottom_face.verts:
            vert.co.z -= BASEPLATE_INSET_THICKNESS_2

        bmesh.ops.inset_region(bm, faces=[bottom_face], thickness=BASEPLATE_INSET_THICKNESS_3)
        for vert in bottom_face.verts:
            vert.co.z -= BASEPLATE_INSET_THICKNESS_3

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.00005)

    min_z = min(v.co.z for v in bm.verts)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, -min_z), verts=bm.verts)

    return bm


def tile_baseplate_mesh(unit: bpy.types.Mesh, columns: range, rows: range) -> bmesh.types.BMesh:
    """Tile a closed cell by dropping its shared walls before welding."""
    vertices = [tuple(vertex.co) for vertex in unit.vertices]
    half_pitch = GRIDFINITY_PITCH / 2
    sides = ((0, -half_pitch), (0, half_pitch), (1, -half_pitch), (1, half_pitch))
    faces = []
    for polygon in unit.polygons:
        indices = tuple(polygon.vertices)
        side = next(
            (i for i, (axis, limit) in enumerate(sides)
             if all(abs(vertices[index][axis] - limit) < 0.000001 for index in indices)),
            None,
        )
        faces.append((indices, side))

    bm = bmesh.new()
    for x in columns:
        for y in rows:
            neighbors = (x > columns.start, x + 1 < columns.stop,
                         y > rows.start, y + 1 < rows.stop)
            tile = [bm.verts.new((vx + x * GRIDFINITY_PITCH, vy + y * GRIDFINITY_PITCH, vz))
                    for vx, vy, vz in vertices]
            for indices, side in faces:
                if side is None or not neighbors[side]:
                    bm.faces.new([tile[i] for i in indices])

    bmesh.ops.remove_doubles(bm, verts=[vert for vert in bm.verts if vert.is_boundary], dist=0.000001)
    return bm


def stitch_lip_array(bm: bmesh.types.BMesh) -> None:
    # Only join the reference pieces at their open edges. Nearby profile
    # vertices belong to different surfaces and must keep their positions.
    bmesh.ops.remove_doubles(bm, verts=[vert for vert in bm.verts if vert.is_boundary], dist=0.0001)

    # Some magnet reference pieces have a midpoint on one side of a seam.
    # Split the opposite edge and weld the T-junction within the seam tolerance.
    remaining = [edge for edge in bm.edges if edge.is_boundary]
    lengths = sorted(remaining, key=lambda edge: edge.calc_length(), reverse=True)
    for edge in lengths:
        if not edge.is_valid or not edge.is_boundary:
            continue
        start, end = edge.verts
        for adjacent in start.link_edges:
            if adjacent == edge or not adjacent.is_boundary:
                continue
            midpoint = adjacent.other_vert(start)
            if not any(other.is_boundary and other.other_vert(midpoint) == end
                       for other in midpoint.link_edges):
                continue
            position, factor = mathutils.geometry.intersect_point_line(midpoint.co, start.co, end.co)
            if 0 < factor < 1 and (position - midpoint.co).length <= 0.0001:
                _, split = bmesh.utils.edge_split(edge, start, factor)
                bmesh.ops.weld_verts(bm, targetmap={midpoint: split})
                break


def create_magnet_cutter() -> bmesh.types.BMesh:
    """
    Creates the cutter bmesh for the magnet holes.
    """
    c_bm = bmesh.new()
    offsets = [(MAGNET_OFFSET_X, MAGNET_OFFSET_Y), (MAGNET_OFFSET_X, -MAGNET_OFFSET_Y), (-MAGNET_OFFSET_X, MAGNET_OFFSET_Y), (-MAGNET_OFFSET_X, -MAGNET_OFFSET_Y)]

    for ox, oy in offsets:
        mag = bmesh.ops.create_cone(c_bm, cap_ends=True, cap_tris=False, segments=64, radius1=MAGNET_RADIUS, radius2=MAGNET_RADIUS, depth=MAGNET_DEPTH)
        bmesh.ops.translate(c_bm, vec=(ox, oy, 0.0007), verts=mag['verts'])

    return c_bm


def create_bin_mesh(
    nx: int, ny: int, height_mm: float, thickness_mm: float,
    add_profile: bool = False, add_label_tab: bool = False, *, use_scoop: bool = False,
    divisions_x: int = 1, divisions_y: int = 1,
    label_surfaces: Optional[List[LabelSurface]] = None,
) -> bmesh.types.BMesh:
    """
    Create a hollow Gridfinity bin bmesh.
    """
    thickness = thickness_mm * 0.001
    extrude_depth = height_mm * 0.001 - thickness
    cavity_depth = extrude_depth - (BIN_PROFILE_DEPTH if add_profile else 0)
    divisions = (divisions_x, divisions_y)
    if divisions != (1, 1) and cavity_depth <= BIN_INNER_BEVEL + SCOOP_CUT_TOLERANCE:
        raise ValueError("The compartments need more than 1 mm of interior height below the rim.")
    if use_scoop and cavity_depth <= BIN_INNER_BEVEL + SCOOP_CUT_TOLERANCE:
        raise ValueError("The finger scoop needs more than 1 mm of interior height below the rim.")

    bm, _ = _create_base_bin_geometry(nx, ny, height_mm)
    try:
        divided_label = add_label_tab and divisions != (1, 1)
        cavities = _apply_top_inset_and_bevel(
            bm, thickness, extrude_depth, add_profile,
            capture_opening=use_scoop, divisions=divisions,
        )
        if divided_label:
            for position, cavity in sorted(cavities.items()):
                label = _apply_label_tab(bm, cavity, position)
                if label is not None and label_surfaces is not None:
                    label_surfaces.append(label)
        elif add_label_tab:
            _apply_label_tab(bm)
        if use_scoop:
            for cavity in cavities.values():
                _apply_finger_scoop(bm, cavity, cavity_depth)
        if use_scoop or divided_label:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return bm
    except Exception:
        bm.free()
        raise


def create_solid_bin_mesh(nx: int, ny: int, height_mm: float, thickness_mm: float, add_profile: bool = False) -> bmesh.types.BMesh:
    """
    Create a solid Gridfinity bin bmesh.
    """
    bm, _ = _create_base_bin_geometry(nx, ny, height_mm)
    thickness = thickness_mm * 0.001
    rim_depth = 0.002
    if add_profile:
        rim_depth += 0.0044


    _apply_top_inset_and_bevel(bm, thickness, rim_depth, add_profile)
    return bm


def _create_base_bin_geometry(nx: int, ny: int, height_mm: float) -> Tuple[bmesh.types.BMesh, float]:
    width = (nx * GRIDFINITY_PITCH) - GRIDFINITY_CLEARANCE
    depth = (ny * GRIDFINITY_PITCH) - GRIDFINITY_CLEARANCE
    height = height_mm * 0.001

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)

    bmesh.ops.scale(bm, vec=(width, depth, height), verts=bm.verts)

    center_z = GRIDFINITY_BASE_HEIGHT + (height / 2.0)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, center_z), verts=bm.verts)

    vertical_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.001]

    bmesh.ops.bevel(
        bm,
        geom=vertical_edges,
        offset=BEVEL_OFFSET,
        segments=BEVEL_SEGMENTS,
        profile=BEVEL_PROFILE,
        affect='EDGES'
    )

    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    return bm, height


def _compartment_spans(lower: float, upper: float, thickness: float, count: int) -> List[Tuple[float, float]]:
    if count < 1:
        raise ValueError("Set at least one compartment per axis.")
    clear = (upper - lower - (count - 1) * thickness) / count
    if clear <= 2 * BIN_INNER_BEVEL + SCOOP_CUT_TOLERANCE:
        raise ValueError("The compartments are too narrow for the floor rounding. Reduce the compartment count.")
    pitch = clear + thickness
    return [(lower + i * pitch, lower + i * pitch + clear) for i in range(count)]


def _bisect_faces(bm, faces, point, normal, *, snap=False):
    edges = {edge for face in faces for edge in face.edges}
    verts = {vert for edge in edges for vert in edge.verts}
    result = bmesh.ops.bisect_plane(
        bm, geom=list(faces) + list(edges) + list(verts),
        plane_co=point, plane_no=normal, dist=SCOOP_CUT_TOLERANCE, use_snap_center=snap,
    )
    return {face for face in faces if face.is_valid} | {
        elem for elem in result['geom'] if isinstance(elem, bmesh.types.BMFace)
    }


def _divide_bin_opening(
    bm: bmesh.types.BMesh, opening: bmesh.types.BMFace, thickness: float, divisions: Tuple[int, int],
) -> dict[tuple[int, int], bmesh.types.BMFace]:
    """Split the opening into cavity faces and the wall strips between them."""
    partitions = []
    faces = {opening}
    for axis, count in enumerate(divisions):
        bounds = [vert.co[axis] for face in faces for vert in face.verts]
        spans = _compartment_spans(min(bounds), max(bounds), thickness, count)
        cuts = [position for span in spans for position in span][1:-1]
        partitions.append(cuts)
        normal = [0.0, 0.0, 0.0]
        normal[axis] = 1.0
        for cut in cuts:
            point = [0.0, 0.0, 0.0]
            point[axis] = cut
            faces = _bisect_faces(bm, faces, point, normal, snap=True)

    cavities = {}
    for face in faces:
        center = face.calc_center_median()
        x_band, y_band = (bisect_right(cuts, center[axis]) for axis, cuts in enumerate(partitions))
        if x_band % 2 == y_band % 2 == 0:
            cavities[(x_band // 2 + 1, y_band // 2 + 1)] = face
    if len(cavities) != divisions[0] * divisions[1]:
        raise ValueError("Some compartments do not fit within the rounded bin corners.")
    return cavities


def _inset_compartment(polygon, walls, offset):
    """Clip the opening to the inward supporting plane of each wall."""
    for anchor, inward in walls:
        if not polygon:
            break
        clipped = []
        start = polygon[-1]
        start_distance = inward.dot(start - anchor) - offset
        for end in polygon:
            end_distance = inward.dot(end - anchor) - offset
            if (start_distance < 0) != (end_distance < 0):
                fraction = start_distance / (start_distance - end_distance)
                clipped.append(start.lerp(end, fraction))
            if end_distance >= 0:
                clipped.append(end)
            start, start_distance = end, end_distance
        polygon = clipped
    return polygon


def _add_rounded_compartment(bm, opening, depth):
    """Build the rounded cavity from convex cross-sections below its opening."""
    rim = {tuple(vert.co): vert for vert in opening.verts}
    polygon = [vert.co.copy() for vert in opening.verts]
    center = opening.calc_center_median()
    rim_z = polygon[0].z
    floor_z = rim_z - depth
    walls = []
    for start, end in zip(polygon, polygon[1:] + polygon[:1]):
        edge = end - start
        inward = mathutils.Vector((-edge.y, edge.x, 0))
        if inward.dot(center - start) < 0:
            inward.negate()
        walls.append((start, inward.normalized()))

    radius = BIN_INNER_BEVEL
    floor = _inset_compartment(polygon, walls, radius)
    if len(floor) < 3 or not any(
        mathutils.geometry.area_tri(floor[0], a, b) > 0 for a, b in zip(floor[1:], floor[2:])
    ):
        raise ValueError("A compartment is too narrow near a rounded corner to fit the 1 mm floor rounding.")

    hull = bmesh.new()
    try:
        for step in range(9):
            angle = math.pi * step / 16
            offset = radius * (1 - math.sin(angle))
            height = floor_z + radius * (1 - math.cos(angle))
            for point in (floor if step == 0 else _inset_compartment(polygon, walls, offset)):
                hull.verts.new((point.x, point.y, height))
        for point in polygon:
            hull.verts.new(point)
        bmesh.ops.convex_hull(hull, input=list(hull.verts), use_existing_faces=False)
        bmesh.ops.dissolve_limit(
            hull, angle_limit=0.00001,
            verts=[vert for vert in hull.verts if vert.link_edges], edges=list(hull.edges),
        )

        # A hull can omit collinear rim points that the surrounding mesh
        # still needs. Restore those points on its boundary before stitching.
        used_rim = {tuple(vert.co) for vert in hull.verts if vert.link_edges and vert.co.z == rim_z}
        rim_edges = [
            edge for edge in hull.edges if all(vert.co.z == rim_z for vert in edge.verts)
            and any(any(vert.co.z != rim_z for vert in face.verts) for face in edge.link_faces)
        ]
        for position in rim.keys() - used_rim:
            point = mathutils.Vector(position)
            for edge in rim_edges:
                start, end = edge.verts
                projection, factor = mathutils.geometry.intersect_point_line(point, start.co, end.co)
                if 0 < factor < 1 and (projection - point).length <= SCOOP_CUT_TOLERANCE:
                    new_edge, vertex = bmesh.utils.edge_split(edge, start, factor)
                    vertex.co = point
                    rim_edges.append(new_edge)
                    break
            else:
                raise ValueError("Could not join a compartment to the bin rim.")

        bm.faces.remove(opening)
        vertex_map = {}
        faces = set()
        for face in hull.faces:
            if all(vert.co.z == rim_z for vert in face.verts):
                continue
            loop = []
            for vert in face.verts:
                if vert not in vertex_map:
                    vertex_map[vert] = rim[tuple(vert.co)] if vert.co.z == rim_z else bm.verts.new(vert.co)
                loop.append(vertex_map[vert])
            faces.add(bm.faces.new(reversed(loop)))
        return BinCavity(polygon, faces)
    finally:
        hull.free()


def _apply_top_inset_and_bevel(
    bm: bmesh.types.BMesh, thickness: float, extrude_depth: float, add_profile: bool,
    capture_opening: bool = False, divisions: Tuple[int, int] = (1, 1),
) -> dict[tuple[int, int], BinCavity]:
    top_face = max(bm.faces, key=lambda f: f.calc_center_median().z)
    divided = divisions != (1, 1)

    if add_profile:
        top_face.normal_flip()
        bm.normal_update()
        top_face, profile_depth = _apply_bin_top_profile(bm, top_face, include_drop=not divided)
        extrude_depth -= profile_depth
    else:
        bmesh.ops.inset_region(bm, faces=[top_face], thickness=thickness)

    if divided:
        cavities = {position: _add_rounded_compartment(bm, face, extrude_depth)
                    for position, face in _divide_bin_opening(bm, top_face, thickness, divisions).items()}
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return cavities

    opening = [vertex.co.copy() for vertex in top_face.verts] if capture_opening else None
    geom_to_extrude = [top_face] + list(top_face.edges)
    extrude_result = bmesh.ops.extrude_face_region(bm, geom=geom_to_extrude)
    extruded_verts = [elem for elem in extrude_result['geom'] if isinstance(elem, bmesh.types.BMVert)]

    bmesh.ops.translate(bm, vec=(0.0, 0.0, -extrude_depth), verts=extruded_verts)

    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    inner_bottom_edges = [e for e in bm.edges if e.verts[0] in extruded_verts and e.verts[1] in extruded_verts]

    if inner_bottom_edges:
        bmesh.ops.bevel(
            bm,
            geom=inner_bottom_edges,
            offset=BIN_INNER_BEVEL,
            segments=8,
            profile=BEVEL_PROFILE,
            affect='EDGES'
        )

    if add_profile:
        bm.normal_update()
        bm.faces.ensure_lookup_table()

        flat_faces = [f for f in bm.faces if abs(f.normal.z) > 0.9]

        if flat_faces:
            flat_faces.sort(key=lambda f: f.calc_area(), reverse=True)
            largest_candidates = flat_faces[:2]
            target_face = max(largest_candidates, key=lambda f: f.calc_center_median().z)

            verts_to_delete = list(target_face.verts)
            bmesh.ops.delete(bm, geom=verts_to_delete, context='VERTS')

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return {(1, 1): BinCavity(opening, set())} if opening is not None else {}


def _cavity_faces(bm: bmesh.types.BMesh, floor: float, rim: float) -> set[bmesh.types.BMFace]:
    """Find the continuous inner surface without crossing the rim into the shell."""
    tolerance = SCOOP_CUT_TOLERANCE
    cavity = {face for face in bm.faces if all(abs(vert.co.z - floor) <= tolerance for vert in face.verts)}
    if not cavity:
        raise ValueError("Could not locate the bin floor for the finger scoop.")

    pending = list(cavity)
    while pending:
        for edge in pending.pop().edges:
            if all(vert.co.z >= rim - tolerance for vert in edge.verts):
                continue
            for neighbor in edge.link_faces:
                if neighbor not in cavity:
                    cavity.add(neighbor)
                    pending.append(neighbor)
    return cavity


def _apply_finger_scoop(bm: bmesh.types.BMesh, compartment: BinCavity, rise: float) -> None:
    """Raise the rear half of a cavity floor and its side fillets into a scoop."""
    tolerance = SCOOP_CUT_TOLERANCE
    rim = max(point.z for point in compartment.opening)
    floor = rim - rise
    _, (front, rear) = compartment.bounds
    start = (front + rear) / 2
    run = rear - start

    # Cut the mesh across the width so all floor and wall surfaces use the
    # same ramp stations, including the rounded side and rear corners.
    # A quarter ellipse leaves more room above the floor and rises steeply
    # at the rear. Equal angle steps sample that steep end more densely.
    segments = min(SCOOP_SEGMENTS, max(8, int(math.sqrt(run / (2 * tolerance)))))
    angles = [math.pi * step / (2 * segments) for step in range(segments + 1)]
    stations = [math.sin(angle) for angle in angles]
    heights = [1 - math.cos(angle) for angle in angles]
    cavity = compartment.faces or _cavity_faces(bm, floor, rim)
    for t in stations[:-1]:
        cavity = _bisect_faces(bm, cavity, (0, start + run * t, 0), (0, 1, 0))
    cavity_verts = {vert for face in cavity for vert in face.verts}
    rear_verts = []
    for vert in cavity_verts:
        position = vert.co
        if position.y >= rear - tolerance:
            position.z = rim
            rear_verts.append(vert)
        elif position.y > start and position.z < rim - tolerance:
            station = (position.y - start) / run
            lower = bisect_right(stations, station) - 1
            fraction = (station - stations[lower]) / (stations[lower + 1] - stations[lower])
            # Interpolate within the same pair of slices across the width,
            # including any extra vertices in the rounded corners.
            ramp = heights[lower] + fraction * (heights[lower + 1] - heights[lower])
            # Compress the interior above the rising floor towards the rim.
            # Side fillets move with the floor, so no low strip can remain.
            position.z += (rim - position.z) * ramp

    # The rear wall ends at the rim after compression. Weld its collapsed
    # edges without touching the rest of the cavity or the stacking profile.
    bmesh.ops.remove_doubles(bm, verts=rear_verts, dist=tolerance)
    bmesh.ops.dissolve_degenerate(
        bm, edges=list({edge for vert in cavity_verts if vert.is_valid for edge in vert.link_edges
                        if all(endpoint in cavity_verts for endpoint in edge.verts)}),
        dist=tolerance,
    )


def _apply_bin_top_profile(
    bm: bmesh.types.BMesh, top_face: bmesh.types.BMFace, *, include_drop: bool = True,
) -> Tuple[bmesh.types.BMFace, float]:
    """
    Creates the stacking lip profile on the top face of the bin.
    Returns the inner face and the Z depth of the profile.
    """

    bmesh.ops.inset_region(bm, faces=[top_face], thickness=BIN_INSET_THICKNESS, depth=BIN_INSET_DEPTH_1)

    bmesh.ops.inset_region(bm, faces=[top_face], thickness=0.0, depth=BIN_INSET_DEPTH_2)

    bmesh.ops.inset_region(bm, faces=[top_face], thickness=BIN_INSET_DEPTH_3, depth=BIN_INSET_DEPTH_3)

    if include_drop:
        extrude_drop = bmesh.ops.extrude_face_region(bm, geom=[top_face])
        drop_verts = [elem for elem in extrude_drop['geom'] if isinstance(elem, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, vec=(0.0, 0.0, -BIN_DROP_HEIGHT), verts=drop_verts)

    profile_depth = BIN_PROFILE_DEPTH
    return top_face, profile_depth

def _label_tab_heights(cavity_top, cavity_bottom):
    top = cavity_top - 0.001
    bottom = top - LABEL_TAB_HEIGHT
    if bottom <= cavity_bottom:
        bottom = cavity_bottom + 0.001
    return bottom, top


def _label_wall(bm, compartment):
    (left, right), (front, back) = compartment.bounds
    midpoint = (front + back) / 2
    front_verts = [
        vert for face in compartment.faces if face.normal.y > 0.999
        and abs(face.calc_center_median().y - front) <= SCOOP_CUT_TOLERANCE
        for vert in face.verts
    ]
    if front_verts and max(v.co.x for v in front_verts) - min(v.co.x for v in front_verts) >= 0.002:
        return 1, 1, front, None, back - front

    # A rounded corner bay may have no useful straight front. Put its
    # label on the front half of a side wall, clear of the rear scoop.
    candidates = []
    for wall, direction in ((left, 1), (right, -1)):
        faces = {
            face for face in compartment.faces if face.normal.x * direction > 0.999
            and abs(face.calc_center_median().x - wall) <= SCOOP_CUT_TOLERANCE
        }
        if faces:
            ys = [vert.co.y for face in faces for vert in face.verts]
            length = min(midpoint, max(ys)) - min(ys)
            if length > SCOOP_CUT_TOLERANCE:
                candidates.append((length, faces, wall, direction))
    if candidates:
        _, faces, wall, direction = max(candidates, key=lambda item: item[0])
        compartment.faces |= _bisect_faces(bm, faces, (0, midpoint, 0), (0, 1, 0))
        return 0, direction, wall, midpoint, right - left
    if front_verts:
        return 1, 1, front, None, back - front
    raise ValueError("A compartment has no straight wall available for its label tab.")


def _apply_label_tab(
    bm: bmesh.types.BMesh, compartment: Optional[BinCavity] = None, position=(1, 1),
) -> Optional[LabelSurface]:
    """
    Create a label tab on one interior wall of a bin or compartment.
    """
    bm.faces.ensure_lookup_table()
    axis, direction, wall, y_limit, available_depth = (
        _label_wall(bm, compartment) if compartment is not None else (1, 1, None, None, None)
    )
    across_axis = 1 - axis
    tab_span = None

    def is_front(face):
        center = face.calc_center_median()
        if face.normal[axis] * direction <= 0.999:
            return False
        if compartment is None:
            return center.y < 0
        return (abs(center[axis] - wall) <= SCOOP_CUT_TOLERANCE
                and (y_limit is None or center.y < y_limit)
                and (tab_span is None or tab_span[0] < center[across_axis] < tab_span[1]))

    faces = compartment.faces if compartment is not None else bm.faces
    front_faces = [face for face in faces if is_front(face) and face.calc_center_median().z > 0.005]

    if not front_faces:
        if compartment is not None:
            raise ValueError("A compartment is too small for its label tab.")
        return

    if compartment is None:
        front_faces = [max(front_faces, key=lambda f: f.calc_area())]
    cavity_top_z = max(v.co.z for face in front_faces for v in face.verts)
    cavity_bottom_z = min(v.co.z for face in front_faces for v in face.verts)

    tab_angle_depth = LABEL_TAB_ANGLE_DEPTH
    tab_bottom_z, tab_top_z = _label_tab_heights(cavity_top_z, cavity_bottom_z)
    if compartment is not None:
        tab_angle_depth = min(tab_angle_depth, available_depth / 3)
        if tab_top_z - tab_bottom_z <= 0.001:
            raise ValueError("The front compartment is too shallow for the label tab.")
        tab_mid_z = (tab_bottom_z + tab_top_z) / 2
        tab_angle_depth = min(tab_angle_depth, tab_mid_z - tab_bottom_z)
        across = [vert.co[across_axis] for face in front_faces for vert in face.verts]
        lower, upper = min(across), max(across)
        margin = min(LABEL_TAB_SIDE_MARGIN, (upper - lower) / 4)
        limits = (lower + margin, upper - margin)
        normal = [0, 0, 0]
        normal[across_axis] = 1
        # Isolate a straight strip inside the wall so the extruded ends
        # do not run into the compartment corners or change width with Z.
        for limit in limits:
            point = [0, 0, 0]
            point[across_axis] = limit
            compartment.faces |= _bisect_faces(
                bm, {face for face in compartment.faces if face.is_valid and is_front(face)},
                point, normal, snap=True,
            )
        tab_span = limits

    cuts = (tab_bottom_z, tab_top_z) if compartment is None else (tab_bottom_z, tab_mid_z, tab_top_z)
    for z in cuts:
        if compartment is None:
            cut_geometry = bm.faces[:] + bm.edges[:] + bm.verts[:]
        else:
            compartment.faces |= _bisect_faces(
                bm, {face for face in compartment.faces if face.is_valid and is_front(face)},
                (0, 0, z), (0, 0, 1),
            )
            continue
        bmesh.ops.bisect_plane(bm, geom=cut_geometry, plane_co=(0, 0, z), plane_no=(0, 0, 1))

    target_faces = [
        f for f in faces
        if f.is_valid and is_front(f)
        and f.calc_center_median().z > tab_bottom_z + 0.0001
        and f.calc_center_median().z < tab_top_z - 0.0001
    ]

    if not target_faces:
        if compartment is not None:
            raise ValueError("A compartment is too small for its label tab.")
        return

    tab_seam = {vert for face in target_faces for vert in face.verts}
    extrude_res = bmesh.ops.extrude_face_region(bm, geom=target_faces)
    extruded_verts = [elem for elem in extrude_res['geom'] if isinstance(elem, bmesh.types.BMVert)]
    if compartment is not None:
        compartment.faces.update(elem for elem in extrude_res['geom'] if isinstance(elem, bmesh.types.BMFace))

    bmesh.ops.delete(bm, geom=target_faces, context='FACES_ONLY' if compartment is None else 'FACES')

    min_x = min(v.co[across_axis] for v in extruded_verts)
    max_x = max(v.co[across_axis] for v in extruded_verts)
    if compartment is not None:
        # The lower slope supports the upper, upward-facing label surface.
        for vert in extruded_verts:
            t = (vert.co.z - tab_bottom_z) / (tab_top_z - tab_bottom_z)
            reach = 1 - abs(2 * t - 1)
            vert.co[axis] += direction * reach * tab_angle_depth
    else:
        side_margin = LABEL_TAB_SIDE_MARGIN
        bmesh.ops.translate(bm, vec=(0, tab_angle_depth, 0), verts=extruded_verts)
        bottom_verts = [v for v in extruded_verts if abs(v.co.z - tab_bottom_z) < 0.0005]
        bmesh.ops.translate(bm, vec=(0, -tab_angle_depth, 0), verts=bottom_verts)
        left_top_verts = [v for v in extruded_verts if abs(v.co.x - min_x) < 0.0005 and v not in bottom_verts]
        right_top_verts = [v for v in extruded_verts if abs(v.co.x - max_x) < 0.0005 and v not in bottom_verts]
        bmesh.ops.translate(bm, vec=(side_margin, 0, 0), verts=left_top_verts)
        bmesh.ops.translate(bm, vec=(-side_margin, 0, 0), verts=right_top_verts)

    weld_verts = bm.verts if compartment is None else [
        vert for vert in tab_seam.union(extruded_verts) if vert.is_valid
    ]
    bmesh.ops.remove_doubles(bm, verts=weld_verts, dist=0.00005)
    if compartment is not None:
        compartment.faces = {face for face in compartment.faces if face.is_valid}
        return LabelSurface(min_x, max_x, wall,
                            tab_mid_z, tab_top_z, tab_angle_depth, position, axis, direction)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)


def create_tab_text_object(
    params: Dict[str, Union[int, float, str, bool]], text: str, label: Optional[LabelSurface] = None,
) -> bpy.types.Object:
    """
    Creates a text curve object positioned and rotated for the label tab.
    Does not link to the scene or evaluate modifiers.
    """

    total_height = GRIDFINITY_BASE_HEIGHT + (params['height_mm'] * 0.001)
    tab_top_z = total_height - 0.001
    center_z = tab_top_z

    depth_y = (params['ny'] * GRIDFINITY_PITCH) - GRIDFINITY_CLEARANCE
    inner_front_y = -(depth_y / 2.0) + (params['thickness_mm'] * 0.001)
    # Position the text slightly in front of the inner wall
    text_offset_y = 0.0025
    if params['bin_add_profile']:
        center_z += -GRIDFINITY_BASE_HEIGHT  # Adjust Z for profile
        text_offset_y += 0.0015  # Additional offset for profile
    center_y = inner_front_y + text_offset_y

    curve = bpy.data.curves.new(type="FONT", name="LabelCurve")
    curve.body = text
    curve.align_x = 'CENTER'
    curve.align_y = 'CENTER'

    # Extrude depth is half the wall thickness
    extrude_depth = params['thickness_mm'] * 0.5 * 0.001
    curve.extrude = extrude_depth

    text_obj = bpy.data.objects.new("LabelObj_Temp", curve)
    text_obj.location = (0.0, center_y, center_z)

    text_obj.scale = (TEXT_SCALE_FACTOR, TEXT_SCALE_FACTOR, 1.0)
    text_obj.rotation_euler = (0.0, 0.0, math.radians(180))

    if label is not None:
        tab_height = label.top - label.bottom
        angle = math.atan2(label.depth, tab_height)
        inward = mathutils.Vector((0, 0, 0))
        inward[label.axis] = label.direction
        vertical = mathutils.Vector((0, 0, 1))
        right = vertical.cross(inward)
        up = vertical * math.cos(angle) - inward * math.sin(angle)
        normal = inward * math.cos(angle) + vertical * math.sin(angle)
        text_obj.rotation_euler = mathutils.Matrix((right, up, normal)).transposed().to_euler()
        location = [0, 0, (label.bottom + label.top) / 2]
        location[label.axis] = label.wall + label.direction * label.depth / 2
        location[1 - label.axis] = (label.left + label.right) / 2
        text_obj.location = location
        scale = min(TEXT_SCALE_FACTOR, (label.right - label.left) * 0.4 / max(1, len(curve.body)), tab_height * 0.55)
        text_obj.scale = (scale, scale, 1.0)

    return text_obj

def create_lid_mesh(nx: int, ny: int, thickness_mm: float, wall_thickness_mm: float, tolerance_mm: float) -> bmesh.types.BMesh:
    """
    Create a Gridfinity lid base and extrude the inner alignment plug.
    """
    bm = bmesh.new()

    width = (nx * GRIDFINITY_PITCH) - GRIDFINITY_CLEARANCE
    depth = (ny * GRIDFINITY_PITCH) - GRIDFINITY_CLEARANCE
    thickness = thickness_mm * 0.001
    plug_height = LID_PLUG_HEIGHT

    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(width, depth, thickness), verts=bm.verts)

    center_z = plug_height + (thickness / 2.0)
    bmesh.ops.translate(bm, vec=(0.0, 0.0, center_z), verts=bm.verts)

    vertical_edges = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.0001]

    bmesh.ops.bevel(
        bm,
        geom=vertical_edges,
        offset=BEVEL_OFFSET,
        segments=BEVEL_SEGMENTS,
        profile=BEVEL_PROFILE,
        affect='EDGES'
    )

    bm.faces.ensure_lookup_table()
    bottom_face = min(bm.faces, key=lambda f: f.calc_center_median().z)

    inset_thickness = (wall_thickness_mm + (tolerance_mm / 2.0)) * 0.001
    bmesh.ops.inset_region(bm, faces=[bottom_face], thickness=inset_thickness)

    extrude_result = bmesh.ops.extrude_face_region(bm, geom=[bottom_face])
    extruded_verts = [elem for elem in extrude_result['geom'] if isinstance(elem, bmesh.types.BMVert)]

    bmesh.ops.translate(bm, vec=(0.0, 0.0, -plug_height), verts=extruded_verts)

    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    return bm

def apply_stacking_profile_to_lid(bm: bmesh.types.BMesh) -> bmesh.types.BMesh:
    """
    Extends the top face of the lid upwards and extrudes the
    Gridfinity negative profile cavity into it.
    """
    bm.faces.ensure_lookup_table()

    top_face = max(bm.faces, key=lambda f: f.calc_center_median().z)

    lip_total_height = LID_LIP_TOTAL_HEIGHT
    extrude_up = bmesh.ops.extrude_face_region(bm, geom=[top_face])
    top_verts = [elem for elem in extrude_up['geom'] if isinstance(elem, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, vec=(0.0, 0.0, lip_total_height), verts=top_verts)

    current_top_face = None
    for elem in extrude_up['geom']:
        if isinstance(elem, bmesh.types.BMFace) and elem.normal.z > 0.9:
            current_top_face = elem
            break

    if not current_top_face:
        return bm

    bmesh.ops.inset_region(bm, faces=[current_top_face], thickness=LID_WALL_INSET, depth=-LID_WALL_DEPTH_1)

    bmesh.ops.inset_region(bm, faces=[current_top_face], thickness=0.0, depth=-LID_WALL_DEPTH_2)

    bmesh.ops.inset_region(bm, faces=[current_top_face], thickness=LID_WALL_DEPTH_3, depth=-LID_WALL_DEPTH_3)

    extrude_drop = bmesh.ops.extrude_face_region(bm, geom=[current_top_face])
    drop_verts = [elem for elem in extrude_drop['geom'] if isinstance(elem, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, vec=(0.0, 0.0, -LID_DROP_HEIGHT), verts=drop_verts)

    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    return bm

def generate_lip_array(nx: int, ny: int, use_magnets: bool, use_infill: bool, stackable_baseplate: bool) -> Tuple[List[Tuple[float, float, float]], List[List[int]]]:
    """
    Generates the merged lip array purely via data structures and matrix math.
    Uses highly optimized list comprehensions and a separate cache function.
    """
    precalc_data = get_cached_geometry(use_magnets, use_infill, stackable_baseplate)

    grid = [[True for _ in range(ny)] for _ in range(nx)]

    def cell_exists(cx, cy):
        if 0 <= cx < nx and 0 <= cy < ny:
            return grid[cx][cy]
        return False

    all_verts = []
    all_faces = []
    vert_offset = 0

    pitch = GRIDFINITY_PITCH
    append_verts = all_verts.extend
    append_faces = all_faces.extend

    for x in range(nx + 1):
        tx = x * pitch
        for y in range(ny + 1):
            tr = cell_exists(x, y)
            tl = cell_exists(x - 1, y)
            bl = cell_exists(x - 1, y - 1)
            br = cell_exists(x, y - 1)

            state = (tr, tl, bl, br)

            if state not in precalc_data:
                continue

            base_verts, base_faces = precalc_data[state]
            ty = y * pitch

            append_verts([(vx + tx, vy + ty, vz) for vx, vy, vz in base_verts])
            append_faces([[fv + vert_offset for fv in face] for face in base_faces])

            vert_offset += len(base_verts)

    return all_verts, all_faces

def load_reference_object(object_name: str) -> bpy.types.Object:
    """
    Appends geometry safely from the internal geometry.blend file using bpy.data.libraries.
    Raises exceptions instead of returning None on failure.
    """
    addon_dir = os.path.dirname(__file__)
    filepath = os.path.join(addon_dir, "geometry", "geometry.blend")

    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Blend file missing at: {filepath}")

    with bpy.data.libraries.load(filepath, link=False) as (data_from, data_to):
        if object_name not in data_from.objects:
            raise ValueError(f"Object '{object_name}' not found in geometry.blend")

        data_to.objects = [object_name]

    if not data_to.objects or data_to.objects[0] is None:
        raise RuntimeError(f"Failed to load object '{object_name}'")

    return data_to.objects[0]

def get_cached_geometry(use_magnets: bool, use_infill: bool, stackable_baseplate: bool) -> Dict[Tuple[bool, bool, bool], Tuple[List[Tuple[float, float, float]], List[List[int]]]]:
    """
    Retrieves precalculated geometry from the cache or generates it if missing.
    Handles all Blender API interactions and disk I/O.
    """
    global _GEOMETRY_CACHE

    cache_key = (use_magnets, use_infill, stackable_baseplate)

    if cache_key not in _GEOMETRY_CACHE:
        suffix_stack = "_stackable" if stackable_baseplate else ""
        suffix_mag = "_magnet" if use_magnets else ""
        suffix_fill = "_filled" if use_infill else ""

        obj_l = load_reference_object(f"Gridfinity_baseplate_L{suffix_mag}{suffix_stack}")
        obj_t = load_reference_object(f"Gridfinity_baseplate_T{suffix_mag}{suffix_fill}{suffix_stack}")
        obj_x = load_reference_object(f"Gridfinity_baseplate_X{suffix_mag}{suffix_fill}{suffix_stack}")

        state_lookup = {
            (True, False, False, False): (obj_l, math.radians(180)),
            (False, True, False, False): (obj_l, math.radians(-90)),
            (False, False, True, False): (obj_l, math.radians(0)),
            (False, False, False, True): (obj_l, math.radians(90)),
            (True, True, False, False):  (obj_t, math.radians(180)),
            (False, True, True, False):  (obj_t, math.radians(-90)),
            (False, False, True, True):  (obj_t, math.radians(0)),
            (True, False, False, True):  (obj_t, math.radians(90)),
            (True, True, True, True):    (obj_x, math.radians(0))
        }

        precalc_data = {}
        for state, (obj, rot_z) in state_lookup.items():
            rot_mat = mathutils.Matrix.Rotation(rot_z, 4, 'Z')
            base_verts = [(rot_mat @ v.co)[:] for v in obj.data.vertices]
            base_faces = [list(p.vertices) for p in obj.data.polygons]
            precalc_data[state] = (base_verts, base_faces)

        _GEOMETRY_CACHE[cache_key] = precalc_data

        mesh_l = obj_l.data
        mesh_t = obj_t.data
        mesh_x = obj_x.data

        bpy.data.objects.remove(obj_l, do_unlink=True)
        bpy.data.objects.remove(obj_t, do_unlink=True)
        bpy.data.objects.remove(obj_x, do_unlink=True)

        if mesh_l.users == 0:
            bpy.data.meshes.remove(mesh_l)
        if mesh_t.users == 0:
            bpy.data.meshes.remove(mesh_t)
        if mesh_x.users == 0:
            bpy.data.meshes.remove(mesh_x)

    return _GEOMETRY_CACHE[cache_key]
