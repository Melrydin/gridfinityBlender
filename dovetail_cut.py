"""Cut one dovetail joint into two neighboring segments, locally where possible."""

from array import array
from dataclasses import dataclass, field
from math import hypot

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

from .dovetail_patch import Region, Surface, as_value_error, build_mesh, close_window, open_window, tidy_mesh
from .print_bed import BOUNDS_TOLERANCE, boolean_mesh, mesh_bounds, validate_printable

SEAM_OVERLAP = 0.00005
STATION_SPACING = 0.001
# Extra room around the prism so the window walls stay clear of the Boolean cut.
REGION_MARGIN = 0.001
# Below this triangle count over all segments, whole-segment Booleans are as fast as windows (measured).
WINDOW_MIN_TRIANGLES = 30000
# A window that cannot be sewn costs a failed attempt plus the full cut, so give up on windows after a few.
MAX_WINDOW_FAILURES = 2


@dataclass
class Segment:
    mesh: bpy.types.Mesh
    bounds: list
    occupied: list
    tree: BVHTree
    surface: Surface | None
    current: bpy.types.Mesh
    volume: float
    components: int
    joint_areas: list = field(default_factory=list)
    modified: bool = False


@dataclass
class Tools:
    context: bpy.types.Context
    solver: str
    cutter: bpy.types.Object
    piece: bpy.types.Object
    profile: bpy.types.Mesh
    scratch: bpy.types.Mesh
    window_failures: int = 0


@dataclass(frozen=True)
class Joint:
    axis: int
    direction: int
    plane: float
    center: float
    reach: float
    neck: float
    head: float


def write_prism(mesh: bpy.types.Mesh, joint: Joint, z_bounds: tuple, clearance: float) -> None:
    slope = (joint.head - joint.neck) / joint.reach
    start, end = -SEAM_OVERLAP, joint.reach + clearance
    side_gap = clearance * hypot(1, slope)
    narrow = joint.neck + slope * start + side_gap
    wide = joint.neck + slope * end + side_gap
    profile = ((start, -narrow), (end, -wide), (end, wide), (start, narrow))
    vertices = []
    for z in z_bounds:
        for normal, along in profile:
            x, y = joint.plane + joint.direction * normal, joint.center + along
            vertices.append((x, y, z) if joint.axis == 0 else (y, x, z))
    faces = [(3, 2, 1, 0), (4, 5, 6, 7)]
    faces.extend((i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4))
    if (joint.axis == 1) == (joint.direction == 1):
        faces = [face[::-1] for face in faces]
    mesh.clear_geometry()
    mesh.from_pydata(vertices, [], faces)


def _find_root(parents: list, vertex: int) -> int:
    while parents[vertex] != vertex:
        parents[vertex] = parents[parents[vertex]]
        vertex = parents[vertex]
    return vertex


def _component_count(mesh: bpy.types.Mesh) -> int:
    vertex_count = len(mesh.vertices)
    parents = list(range(vertex_count))
    sizes = [1] * vertex_count
    edge_vertices = array("i", [0]) * (2 * len(mesh.edges))
    mesh.edges.foreach_get("vertices", edge_vertices)
    endpoints = iter(edge_vertices)

    # Each edge joins two groups or stays within an existing one.
    count = vertex_count
    for first, second in zip(endpoints, endpoints, strict=True):
        start, end = _find_root(parents, first), _find_root(parents, second)
        if start != end:
            if sizes[start] < sizes[end]:
                start, end = end, start
            parents[end] = start
            sizes[start] += sizes[end]
            count -= 1
    return count


def _root_faces(bm: bmesh.types.BMesh, joint: Joint) -> list:
    roots = [
        face
        for face in bm.faces
        if all(abs(vertex.co[joint.axis] - joint.plane) <= BOUNDS_TOLERANCE for vertex in face.verts)
    ]
    if not roots:
        raise ValueError("The dovetail tab could not be connected to its segment.")
    return roots


def _extrude_roots(bm: bmesh.types.BMesh, roots: list, joint: Joint) -> None:
    heights = [vertex.co.z for face in roots for vertex in face.verts]
    low, high = min(heights), max(heights)
    midpoint = (low + high) / 2
    # A slight taper on the buried extension avoids coplanar overlaps
    # against flat reference faces on the next Boolean operation.
    taper = min(0.1, SEAM_OVERLAP / (2 * max(high - low, BOUNDS_TOLERANCE)))
    result = bmesh.ops.extrude_face_region(bm, geom=roots)
    for elem in result["geom"]:
        if isinstance(elem, bmesh.types.BMVert):
            elem.co[joint.axis] = joint.plane - joint.direction * SEAM_OVERLAP
            elem.co.z += (midpoint - elem.co.z) * taper
    bmesh.ops.delete(bm, geom=[face for face in roots if face.is_valid], context="FACES")
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))


@as_value_error
def _extend_tab_root(mesh: bpy.types.Mesh, joint: Joint) -> float:
    """Overlap the donor while keeping every mating face in its original position."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        tab_volume = bm.calc_volume()
        _extrude_roots(bm, _root_faces(bm, joint), joint)
        bm.to_mesh(mesh)
        return tab_volume
    finally:
        bm.free()


def _boolean(tools: Tools, mesh: bpy.types.Mesh, operation: str, region: Region | None) -> bpy.types.Mesh:
    tools.piece.data = mesh
    result = boolean_mesh(tools.context, tools.piece, tools.cutter, operation, solver=tools.solver)
    if region is not None:
        tidy_mesh(result, region)
    return result


def _boolean_cut(tools: Tools, targets: list, joint: Joint, clearance: float, z_bounds: tuple, meshes: list) -> float:
    """Run the three Booleans of one joint on (mesh, region) targets and return the tab volume."""
    (donor, donor_region), (receiver, receiver_region) = targets
    write_prism(tools.profile, joint, z_bounds, 0)
    tab = _boolean(tools, receiver, "INTERSECT", receiver_region)
    meshes.append(tab)
    tab_volume = _extend_tab_root(tab, joint)
    tools.cutter.data = tab
    meshes.append(_boolean(tools, donor, "UNION", donor_region))
    tools.cutter.data = tools.profile
    write_prism(tools.profile, joint, z_bounds, clearance)
    meshes.append(_boolean(tools, receiver, "DIFFERENCE", receiver_region))
    return tab_volume


def _check_extent(part: Segment, mesh: bpy.types.Mesh, limits: tuple) -> None:
    bounds = mesh_bounds(mesh)
    for axis, limit in enumerate(limits):
        lower, upper = part.occupied[axis]
        if max(upper, bounds[axis][1]) - min(lower, bounds[axis][0]) > limit + BOUNDS_TOLERANCE:
            raise ValueError("A segment exceeds the print bed dimensions.")


def _verify_joint(donor: Segment, before: list, results: list, tab_volume: float, limits: tuple) -> tuple:
    """Compare each result with its (volume, component count) before the cut and return the new volumes."""
    union_volume, slot_volume = (validate_printable(mesh) for mesh in results)
    added = union_volume - before[0][0]
    removed = before[1][0] - slot_volume
    # A closed result alone does not prove that the Boolean cut took effect.
    if tab_volume <= 0 or min(added, removed) < tab_volume * 0.9:
        raise ValueError("The Boolean operation did not form a complete dovetail.")
    _check_extent(donor, results[0], limits)
    for (_, components), mesh in zip(before, results, strict=True):
        if _component_count(mesh) > components:
            raise ValueError("The dovetail cut detached material from a segment.")
    return union_volume, slot_volume


def joint_region(joint: Joint, clearance: float) -> Region:
    slope = (joint.head - joint.neck) / joint.reach
    half_width = joint.neck + slope * (joint.reach + clearance) + clearance * hypot(1, slope) + REGION_MARGIN
    normals = sorted(
        (
            joint.plane - joint.direction * (SEAM_OVERLAP + REGION_MARGIN),
            joint.plane + joint.direction * (joint.reach + clearance + REGION_MARGIN),
        )
    )
    tangents = (joint.center - half_width, joint.center + half_width)
    return (tuple(normals), tangents) if joint.axis == 0 else (tangents, tuple(normals))


def _z_bounds(receiver: Segment) -> tuple[float, float]:
    z_low, z_high = receiver.bounds[2]
    return z_low - STATION_SPACING, z_high + STATION_SPACING


def _release(tools: Tools, meshes: list, windows: list) -> None:
    tools.cutter.data = tools.profile
    tools.piece.data = tools.scratch
    for mesh in meshes:
        bpy.data.meshes.remove(mesh)
    for window in windows:
        window.release()


def _commit(parts: tuple, surfaces: list) -> None:
    for part, surface in zip(parts, surfaces, strict=True):
        part.surface, part.modified = surface, True


def _cut_in_windows(tools: Tools, parts: tuple, joint: Joint, clearance: float, limits: tuple) -> None:
    region = joint_region(joint, clearance)
    windows, meshes = [], []
    try:
        for part in parts:
            windows.append(open_window(part.surface, region, tools.scratch))
        targets = [(window.mesh, window.region) for window in windows]
        tab_volume = _boolean_cut(tools, targets, joint, clearance, _z_bounds(parts[1]), meshes)
        before = [(window.volume, _component_count(window.mesh)) for window in windows]
        _verify_joint(parts[0], before, meshes[1:], tab_volume, limits)
        revised = [
            close_window(window, mesh, part.surface)
            for window, mesh, part in zip(windows, meshes[1:], parts, strict=True)
        ]
    finally:
        _release(tools, meshes, windows)
    _commit(parts, revised)


def _to_mesh_mode(part: Segment) -> None:
    """Switch a segment from its triangle soup to a mesh that full-segment Booleans can use directly."""
    if part.surface is None:
        return
    mesh = build_mesh(part.surface) if part.modified else part.mesh
    try:
        volume, components = validate_printable(mesh), _component_count(mesh)
    except ValueError:
        if mesh is not part.mesh:
            bpy.data.meshes.remove(mesh)
        raise
    part.current, part.volume, part.components, part.surface = mesh, volume, components, None


def _cut_meshes(tools: Tools, parts: tuple, joint: Joint, clearance: float, limits: tuple) -> None:
    """Cut the current segment meshes directly, as small segments do not repay the window bookkeeping."""
    meshes = []
    try:
        targets = [(part.current, None) for part in parts]
        tab_volume = _boolean_cut(tools, targets, joint, clearance, _z_bounds(parts[1]), meshes)
        before = [(part.volume, part.components) for part in parts]
        volumes = _verify_joint(parts[0], before, meshes[1:], tab_volume, limits)
        results = meshes[1:]
        del meshes[1:]
    finally:
        _release(tools, meshes, [])
    for part, mesh, volume in zip(parts, results, volumes, strict=True):
        if part.current is not part.mesh:
            bpy.data.meshes.remove(part.current)
        part.current, part.volume, part.modified = mesh, volume, True


def cut_joint(tools: Tools, donor: Segment, receiver: Segment, joint: Joint, clearance: float, limits: tuple) -> None:
    parts = (donor, receiver)
    if tools.window_failures < MAX_WINDOW_FAILURES and all(part.surface is not None for part in parts):
        try:
            _cut_in_windows(tools, parts, joint, clearance, limits)
            return
        except ValueError:
            tools.window_failures += 1
    for part in parts:
        _to_mesh_mode(part)
    _cut_meshes(tools, parts, joint, clearance, limits)
