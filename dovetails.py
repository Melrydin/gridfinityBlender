"""Connect neighboring print-bed segments in assembled grid coordinates."""

from array import array
from dataclasses import dataclass, field
from math import ceil, hypot

import bmesh
import bpy
from mathutils.bvhtree import BVHTree

from .geometry import GRIDFINITY_PITCH
from .print_bed import BOUNDS_TOLERANCE, boolean_mesh, mesh_bounds, solve_with_fallback, validate_printable


MAX_REACH = 0.0022
# Reach, neck half-width, head half-width in meters. The smaller profiles
# fit tapered rails and partial cells along a drawer edge.
PROFILES = ((MAX_REACH, 0.003, 0.004), (0.0015, 0.0021, 0.003), (0.001, 0.0014, 0.0021))
MIN_REACH = PROFILES[-1][0]
SEAM_OVERLAP = 0.00005
PROBE_OFFSET = 0.00012
SLOT_WEB = 0.00035
MIN_RAIL_THICKNESS = 0.0002
STATION_SPACING = 0.001
JOINT_SPACING = 2 * GRIDFINITY_PITCH


@dataclass
class Segment:
    obj: bpy.types.Object
    bounds: list
    occupied: list
    tree: BVHTree
    component_count: int
    volume: float
    joint_areas: list = field(default_factory=list)


@dataclass(frozen=True)
class Joint:
    axis: int
    direction: int
    plane: float
    center: float
    reach: float
    neck: float
    head: float


def _stations(lower, upper, preferred=None):
    """Sample from the preferred location out to both ends of a seam span."""
    if lower > upper:
        return []
    steps = max(1, ceil((upper - lower) / (2 * STATION_SPACING)))
    midpoint = (lower + upper) / 2
    step = (upper - lower) / (2 * steps)
    stations = [midpoint] + [midpoint + direction * step * i
                             for i in range(1, steps + 1) for direction in (-1, 1)]
    if preferred is None:
        return stations
    preferred = min(max(lower, preferred), upper)
    alternatives = (station for station in stations if abs(station - preferred) > BOUNDS_TOLERANCE)
    return [preferred, *sorted(alternatives, key=lambda station: abs(station - preferred))]


def _vertical_interval(segment, axis, normal, along):
    origin = [normal, along, segment.bounds[2][1] + STATION_SPACING]
    if axis == 1:
        origin[0], origin[1] = along, normal
    top = segment.tree.ray_cast(origin, (0, 0, -1))[0]
    if top is None:
        return None
    origin[2] = segment.bounds[2][0] - STATION_SPACING
    bottom = segment.tree.ray_cast(origin, (0, 0, 1))[0]
    return (bottom.z, top.z) if bottom is not None else None


def _shared_thickness(samples, axis):
    intervals = [_vertical_interval(segment, axis, normal, along)
                 for segment, normal, along in samples]
    if any(interval is None for interval in intervals):
        return 0
    return min(top for _, top in intervals) - max(bottom for bottom, _ in intervals)


def _socket_widths(profile, clearance):
    reach, neck, head = profile
    slope = (head - neck) / reach
    side_gap = clearance * hypot(1, slope)
    return neck + side_gap + SLOT_WEB, head + side_gap + clearance * slope + SLOT_WEB


def minimum_joint_space(clearance):
    """Return the normal depth and tangential length needed by the smallest joint."""
    profile = PROFILES[-1]
    _, head_with_web = _socket_widths(profile, clearance)
    return profile[0] + clearance + SLOT_WEB, 2 * (head_with_web + PROBE_OFFSET)


def _joint_centers(donor, receiver, axis, direction, plane, span, profile, clearance):
    reach, _, _ = profile
    # Keep the socket and its supporting web inside the common edge.
    neck_with_web, head_with_web = _socket_widths(profile, clearance)
    margin = head_with_web + PROBE_OFFSET
    normal_span = tuple(sorted((plane - direction * (SEAM_OVERLAP + SLOT_WEB),
                                plane + direction * (reach + clearance + SLOT_WEB))))
    # Start at a cell center because the intersection of four rounded
    # cells often has no supporting rail at the two-unit midpoint.
    preferred = span[0] + min(GRIDFINITY_PITCH, span[1] - span[0]) / 2
    for center in _stations(span[0] + margin, span[1] - margin, preferred):
        tangent_span = (center - head_with_web, center + head_with_web)
        area = (normal_span, tangent_span) if axis == 0 else (tangent_span, normal_span)
        if any(all(a < d and c < b for (a, b), (c, d) in zip(area, previous))
               for previous in donor.joint_areas + receiver.joint_areas):
            continue
        samples = []
        for side in (-1, 0, 1):
            root = center + side * neck_with_web
            back = center + side * head_with_web
            samples.extend((
                (donor, plane - direction * PROBE_OFFSET, root),
                (receiver, plane + direction * PROBE_OFFSET, root),
                (receiver, plane + direction * (reach + clearance + SLOT_WEB), back),
            ))
        if _shared_thickness(samples, axis) >= MIN_RAIL_THICKNESS:
            yield center, area


def _join_neighbors(context, lower, upper, axis, limits, clearance, cutter, owned, spacing, solver):
    plane = lower.bounds[axis][1]
    if abs(upper.bounds[axis][0] - plane) > BOUNDS_TOLERANCE:
        return
    along = 1 - axis
    span = (max(lower.bounds[along][0], upper.bounds[along][0]),
            min(lower.bounds[along][1], upper.bounds[along][1]))
    length = span[1] - span[0]
    count = ceil((length - BOUNDS_TOLERANCE) / spacing)
    if count <= 0:
        return
    step = spacing
    if count > 1 and length - (count - 1) * step < GRIDFINITY_PITCH / 2:
        # Share a short drawer-edge remainder so it can accommodate a socket.
        step = length / count
    for index in range(count):
        section = (span[0] + index * step, span[1] if index == count - 1 else span[0] + (index + 1) * step)
        _join_section(context, lower, upper, axis, plane, section, limits, clearance, cutter, owned, solver)


def _join_section(context, lower, upper, axis, plane, span, limits, clearance, cutter, owned, solver):
    cut_error = None
    for profile in PROFILES:
        reach, neck, head = profile
        for direction, donor, receiver in ((1, lower, upper), (-1, upper, lower)):
            extent = list(donor.occupied[axis])
            index = 1 if direction == 1 else 0
            extreme = plane + direction * reach
            extent[index] = max(extent[index], extreme) if direction == 1 else min(extent[index], extreme)
            if extent[1] - extent[0] > limits[axis] + BOUNDS_TOLERANCE:
                continue
            for center, area in _joint_centers(donor, receiver, axis, direction, plane, span, profile, clearance):
                joint = Joint(axis, direction, plane, center, reach, neck, head)
                try:
                    _cut_joint(context, donor, receiver, joint, clearance, cutter, owned, limits, solver)
                except ValueError as error:
                    cut_error = error
                    continue
                donor.occupied[axis] = tuple(extent)
                donor.joint_areas.append(area)
                receiver.joint_areas.append(area)
                return

    if cut_error is not None:
        raise ValueError("Could not cut a closed, printable dovetail at a split seam.") from cut_error
    for center in _stations(*span):
        contact = ((lower, plane - SEAM_OVERLAP, center), (upper, plane + SEAM_OVERLAP, center))
        if _shared_thickness(contact, axis) > BOUNDS_TOLERANCE:
            raise ValueError("A split seam has no room for a dovetail. Increase the print bed size or reduce the clearance.")
    # Neighboring boxes can meet across a hole in a trimmed, unfilled plate.


def _write_prism(mesh, joint, z_bounds, clearance):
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


def _replace_mesh(obj, mesh, owned):
    old = obj.data
    obj.data = mesh
    if old in owned:
        owned.remove(old)
        bpy.data.meshes.remove(old)


def _component_count(mesh):
    vertex_count = len(mesh.vertices)
    parents = list(range(vertex_count))
    sizes = [1] * vertex_count
    edge_vertices = array('i', [0]) * (2 * len(mesh.edges))
    mesh.edges.foreach_get("vertices", edge_vertices)
    endpoints = iter(edge_vertices)

    # Each edge joins two groups or stays within an existing one.
    count = vertex_count
    for start, end in zip(endpoints, endpoints):
        while parents[start] != start:
            parents[start] = parents[parents[start]]
            start = parents[start]
        while parents[end] != end:
            parents[end] = parents[parents[end]]
            end = parents[end]
        if start != end:
            if sizes[start] < sizes[end]:
                start, end = end, start
            parents[end] = start
            sizes[start] += sizes[end]
            count -= 1
    return count


def _extend_tab_root(mesh, joint):
    """Overlap the donor while keeping every mating face in its original position."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        tab_volume = bm.calc_volume()
        roots = [face for face in bm.faces if all(
            abs(vertex.co[joint.axis] - joint.plane) <= BOUNDS_TOLERANCE for vertex in face.verts
        )]
        if not roots:
            raise ValueError("The dovetail tab could not be connected to its segment.")
        heights = [vertex.co.z for face in roots for vertex in face.verts]
        low, high = min(heights), max(heights)
        midpoint = (low + high) / 2
        # A slight taper on the buried extension avoids coplanar overlaps
        # against flat reference faces on the next Boolean operation.
        taper = min(0.1, SEAM_OVERLAP / (2 * max(high - low, BOUNDS_TOLERANCE)))
        result = bmesh.ops.extrude_face_region(bm, geom=roots)
        for elem in result['geom']:
            if isinstance(elem, bmesh.types.BMVert):
                elem.co[joint.axis] = joint.plane - joint.direction * SEAM_OVERLAP
                elem.co.z += (midpoint - elem.co.z) * taper
        bmesh.ops.delete(bm, geom=[face for face in roots if face.is_valid], context='FACES')
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        return tab_volume
    finally:
        bm.free()


def _cut_joint(context, donor, receiver, joint, clearance, cutter, owned, limits, solver):
    z_low, z_high = receiver.bounds[2]
    z_bounds = (z_low - STATION_SPACING, z_high + STATION_SPACING)
    profile_mesh = cutter.data
    candidates = []
    try:
        _write_prism(profile_mesh, joint, z_bounds, 0)
        tab = boolean_mesh(context, receiver.obj, cutter, 'INTERSECT', solver=solver)
        try:
            tab_volume = _extend_tab_root(tab, joint)
            cutter.data = tab
            candidates.append(boolean_mesh(context, donor.obj, cutter, 'UNION', solver=solver))
        finally:
            cutter.data = profile_mesh
            bpy.data.meshes.remove(tab)

        _write_prism(profile_mesh, joint, z_bounds, clearance)
        candidates.append(boolean_mesh(context, receiver.obj, cutter, 'DIFFERENCE', solver=solver))
        volumes = [validate_printable(mesh, limits) for mesh in candidates]
        added = volumes[0] - donor.volume
        removed = receiver.volume - volumes[1]
        # A closed result alone does not prove that the Boolean cut took effect.
        if tab_volume <= 0 or min(added, removed) < tab_volume * 0.9:
            raise ValueError("The Boolean operation did not form a complete dovetail.")
        for mesh, part in zip(candidates, (donor, receiver)):
            if _component_count(mesh) > part.component_count:
                raise ValueError("The dovetail cut detached material from a segment.")
    except Exception:
        for mesh in candidates:
            bpy.data.meshes.remove(mesh)
        raise

    union, slot = candidates
    owned.update(candidates)
    _replace_mesh(donor.obj, union, owned)
    _replace_mesh(receiver.obj, slot, owned)
    donor.volume, receiver.volume = volumes


def add_joints(context, segments, limits, clearance, spacing=JOINT_SPACING):
    """Return joined meshes, keeping the input meshes intact if any operation fails."""
    return solve_with_fallback(lambda solver: _add_joints(context, segments, limits, clearance, spacing, solver))


def _add_joints(context, segments, limits, clearance, spacing, solver):
    parts = {}
    objects = []
    owned = set()
    profile_mesh = bpy.data.meshes.new("Dovetail Cutter")
    try:
        cutter = bpy.data.objects.new("Dovetail Cutter", profile_mesh)
        objects.append(cutter)
        context.collection.objects.link(cutter)
        for column, row, mesh in segments:
            obj = bpy.data.objects.new("Dovetail Segment", mesh)
            objects.append(obj)
            context.collection.objects.link(obj)
            bounds = mesh_bounds(mesh)
            tree = BVHTree.FromPolygons([v.co[:] for v in mesh.vertices],
                                        [list(p.vertices) for p in mesh.polygons])
            parts[column, row] = Segment(
                obj, bounds, bounds[:2], tree, _component_count(mesh), validate_printable(mesh),
            )

        for (column, row), lower in parts.items():
            for axis, key in enumerate(((column + 1, row), (column, row + 1))):
                upper = parts.get(key)
                if upper is None:
                    continue
                _join_neighbors(context, lower, upper, axis, limits, clearance, cutter, owned, spacing, solver)

        result = [(column, row, part.obj.data) for (column, row), part in parts.items()]
    except Exception:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in owned:
            bpy.data.meshes.remove(mesh)
        raise
    else:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for (_, _, original), (_, _, revised) in zip(segments, result):
            if original != revised:
                bpy.data.meshes.remove(original)
        return result
    finally:
        bpy.data.meshes.remove(profile_mesh)
