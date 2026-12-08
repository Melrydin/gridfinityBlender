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
LABEL_TAB_MAX_DEPTH = 0.006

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
    top: float
    depth: float
    compartment: tuple[int, int]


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
        cavities = _apply_top_inset_and_bevel(
            bm, thickness, extrude_depth, add_profile,
            capture_opening=use_scoop or add_label_tab, divisions=divisions,
        )
        if add_label_tab:
            for position, cavity in sorted(cavities.items()):
                label = _apply_label_tab(bm, cavity, position, cavity_depth)
                if label_surfaces is not None:
                    label_surfaces.append(label)
        if use_scoop:
            for cavity in cavities.values():
                _apply_finger_scoop(bm, cavity, cavity_depth)
        if use_scoop or add_label_tab:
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
        raise ValueError("Could not locate the bin floor.")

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
    remaining = compartment.faces or _cavity_faces(bm, floor, rim)
    cavity_verts = set()
    for t in stations[:-1]:
        plane = start + run * t
        # The planes advance toward the rear. Faces already clear of the
        # current plane still need shaping but cannot meet a subsequent cut.
        finished = {face for face in remaining
                    if all(vert.co.y < plane - tolerance for vert in face.verts)}
        cavity_verts.update(vert for face in finished for vert in face.verts)
        remaining = _bisect_faces(bm, remaining - finished, (0, plane, 0), (0, 1, 0))
    cavity_verts.update(vert for face in remaining for vert in face.verts)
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

def _label_boundary_path(edges, start):
    """Walk one of the two open edge chains around the label tab."""
    path = [start]
    current = start
    for _ in range(len(edges)):
        edge = next((edge for edge in current.link_edges if edge in edges), None)
        if edge is None:
            raise ValueError("Could not join the full-width label tab to the compartment walls.")
        edges.remove(edge)
        current = edge.other_vert(current)
        path.append(current)
    return path


def _apply_label_tab(bm, compartment, position, cavity_depth):
    """Replace the front of the cavity with a level ledge and a sloped underside."""
    tolerance = SCOOP_CUT_TOLERANCE
    rim = max(point.z for point in compartment.opening)
    clearance = min(0.001, cavity_depth / 4)
    top = rim - clearance
    bottom = max(top - LABEL_TAB_HEIGHT, rim - cavity_depth + clearance)

    cavity = compartment.faces or _cavity_faces(bm, rim - cavity_depth, rim)
    cavity = _bisect_faces(bm, cavity, (0, 0, top), (0, 0, 1), snap=True)
    below = {face for face in cavity if face.calc_center_median().z < top - tolerance}
    # In a very shallow bin the ledge meets the lower wall fillet.
    # Measure the width and depth at the ledge itself in that case too.
    ys = [vert.co.y for face in below for vert in face.verts if abs(vert.co.z - top) <= tolerance]
    if not ys:
        raise ValueError("The bin is too shallow for a label tab.")
    front, rear = min(ys), max(ys)
    depth = min(LABEL_TAB_MAX_DEPTH, (rear - front) / 3, (top - bottom) / 2)
    slope_origin = mathutils.Vector((0, front, bottom))
    slope_normal = mathutils.Vector((0, 1, -depth / (top - bottom))).normalized()
    below = _bisect_faces(bm, below, slope_origin, slope_normal, snap=True)
    removed = {face for face in below if any(
        slope_normal.dot(vert.co - slope_origin) < -tolerance for vert in face.verts
    )}
    boundary = {edge for face in removed for edge in face.edges
                if any(neighbor not in removed for neighbor in edge.link_faces)}
    top_edges = {edge for edge in boundary if all(abs(vert.co.z - top) <= tolerance for vert in edge.verts)}
    slope_edges = boundary - top_edges
    corners = {vert for edge in top_edges for vert in edge.verts} & {
        vert for edge in slope_edges for vert in edge.verts
    }
    if len(corners) != 2:
        raise ValueError("Could not join the full-width label tab to the compartment walls.")

    start = min(corners, key=lambda vert: vert.co.x)
    top_path = _label_boundary_path(top_edges, start)
    slope_path = _label_boundary_path(slope_edges, start)
    bmesh.ops.delete(bm, geom=list(removed), context='FACES')
    compartment.faces = {face for face in cavity | below if face.is_valid}
    compartment.faces.add(bm.faces.new(top_path))
    compartment.faces.add(bm.faces.new(reversed(slope_path)))

    # Find a rectangle inside the ledge to keep text clear of rounded corners.
    sections = []
    outline = [vert.co for vert in top_path]
    for y in (front + depth / 4, front + depth * 3 / 4):
        xs = [
            a.x + (b.x - a.x) * (y - a.y) / (b.y - a.y)
            for a, b in zip(outline, outline[1:] + outline[:1])
            if min(a.y, b.y) <= y < max(a.y, b.y)
        ]
        sections.append((min(xs), max(xs)))
    left = max(section[0] for section in sections)
    right = min(section[1] for section in sections)
    return LabelSurface(left, right, front, top, depth, position)


def create_tab_text_object(
    params: Dict[str, Union[int, float, str, bool]], text: str, label: LabelSurface,
) -> bpy.types.Object:
    """Create an unlinked text curve centered on the level label tab."""
    curve = bpy.data.curves.new(type="FONT", name="LabelCurve")
    curve.body = text
    curve.align_x = 'CENTER'
    curve.align_y = 'CENTER'
    curve.extrude = min(params['thickness_mm'] * 0.5 * 0.001, label.depth / 2)

    text_obj = bpy.data.objects.new("LabelObj_Temp", curve)
    text_obj.location = ((label.left + label.right) / 2, label.wall + label.depth / 2, label.top)
    text_obj.rotation_euler = (0.0, 0.0, math.pi)
    scale = min(TEXT_SCALE_FACTOR, (label.right - label.left) * 0.4 / max(1, len(text)), label.depth * 0.55)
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

    # extrude_face_region keeps the original face; left inside the solid it shares edges with three faces.
    bmesh.ops.delete(bm, geom=[bottom_face], context='FACES_ONLY')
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
    bmesh.ops.delete(bm, geom=[top_face], context='FACES_ONLY')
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
    bmesh.ops.delete(bm, geom=[current_top_face], context='FACES_ONLY')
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
