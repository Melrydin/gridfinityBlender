"""Connect neighboring print-bed segments in assembled grid coordinates."""

from math import ceil, hypot

import bpy

from .dovetail_cut import (
    SEAM_OVERLAP,
    STATION_SPACING,
    WINDOW_MIN_TRIANGLES,
    Joint,
    Segment,
    Tools,
    _component_count,
    cut_joint,
)
from .dovetail_patch import build_mesh, polygon_tree, read_surface
from .geometry import GRIDFINITY_PITCH
from .print_bed import BOUNDS_TOLERANCE, mesh_bounds, solve_with_fallback, validate_printable

MAX_REACH = 0.0022
# Reach, neck half-width, head half-width in meters. The smaller profiles
# fit tapered rails and partial cells along a drawer edge.
PROFILES = ((MAX_REACH, 0.003, 0.004), (0.0015, 0.0021, 0.003), (0.001, 0.0014, 0.0021))
MIN_REACH = PROFILES[-1][0]
PROBE_OFFSET = 0.00012
SLOT_WEB = 0.00035
MIN_RAIL_THICKNESS = 0.0002
JOINT_SPACING = 2 * GRIDFINITY_PITCH


def _stations(lower, upper, preferred=None):
    """Sample from the preferred location out to both ends of a seam span."""
    if lower > upper:
        return []
    steps = max(1, ceil((upper - lower) / (2 * STATION_SPACING)))
    midpoint = (lower + upper) / 2
    step = (upper - lower) / (2 * steps)
    stations = [midpoint] + [midpoint + direction * step * i for i in range(1, steps + 1) for direction in (-1, 1)]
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
    intervals = [_vertical_interval(segment, axis, normal, along) for segment, normal, along in samples]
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
    normal_span = tuple(
        sorted((plane - direction * (SEAM_OVERLAP + SLOT_WEB), plane + direction * (reach + clearance + SLOT_WEB)))
    )
    # Start at a cell center because the intersection of four rounded
    # cells often has no supporting rail at the two-unit midpoint.
    preferred = span[0] + min(GRIDFINITY_PITCH, span[1] - span[0]) / 2
    for center in _stations(span[0] + margin, span[1] - margin, preferred):
        tangent_span = (center - head_with_web, center + head_with_web)
        area = (normal_span, tangent_span) if axis == 0 else (tangent_span, normal_span)
        if any(
            all(a < d and c < b for (a, b), (c, d) in zip(area, previous, strict=True))
            for previous in donor.joint_areas + receiver.joint_areas
        ):
            continue
        samples = []
        for side in (-1, 0, 1):
            root = center + side * neck_with_web
            back = center + side * head_with_web
            samples.extend(
                (
                    (donor, plane - direction * PROBE_OFFSET, root),
                    (receiver, plane + direction * PROBE_OFFSET, root),
                    (receiver, plane + direction * (reach + clearance + SLOT_WEB), back),
                )
            )
        if _shared_thickness(samples, axis) >= MIN_RAIL_THICKNESS:
            yield center, area


def _join_neighbors(
    tools: Tools, lower: Segment, upper: Segment, axis: int, limits: tuple, clearance: float, spacing: float
) -> None:
    plane = lower.bounds[axis][1]
    if abs(upper.bounds[axis][0] - plane) > BOUNDS_TOLERANCE:
        return
    along = 1 - axis
    span = (max(lower.bounds[along][0], upper.bounds[along][0]), min(lower.bounds[along][1], upper.bounds[along][1]))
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
        _join_section(tools, lower, upper, axis, plane, section, limits, clearance)


def _extent_with_tab(donor: Segment, axis: int, direction: int, extreme: float) -> list:
    extent = list(donor.occupied[axis])
    index = 1 if direction == 1 else 0
    extent[index] = max(extent[index], extreme) if direction == 1 else min(extent[index], extreme)
    return extent


def _check_seam_has_no_contact(lower: Segment, upper: Segment, axis: int, plane: float, span: tuple) -> None:
    for center in _stations(*span):
        contact = ((lower, plane - SEAM_OVERLAP, center), (upper, plane + SEAM_OVERLAP, center))
        if _shared_thickness(contact, axis) > BOUNDS_TOLERANCE:
            raise ValueError(
                "A split seam has no room for a dovetail. Increase the print bed size or reduce the clearance."
            )


def _join_section(
    tools: Tools, lower: Segment, upper: Segment, axis: int, plane: float, span: tuple, limits: tuple, clearance: float
) -> None:
    cut_error = None
    for profile in PROFILES:
        reach, neck, head = profile
        for direction, donor, receiver in ((1, lower, upper), (-1, upper, lower)):
            extent = _extent_with_tab(donor, axis, direction, plane + direction * reach)
            if extent[1] - extent[0] > limits[axis] + BOUNDS_TOLERANCE:
                continue
            for center, area in _joint_centers(donor, receiver, axis, direction, plane, span, profile, clearance):
                joint = Joint(axis, direction, plane, center, reach, neck, head)
                try:
                    cut_joint(tools, donor, receiver, joint, clearance, limits)
                except ValueError as error:
                    cut_error = error
                    continue
                donor.occupied[axis] = tuple(extent)
                donor.joint_areas.append(area)
                receiver.joint_areas.append(area)
                return

    if cut_error is not None:
        raise ValueError("Could not cut a closed, printable dovetail at a split seam.") from cut_error
    _check_seam_has_no_contact(lower, upper, axis, plane, span)
    # Neighboring boxes can meet across a hole in a trimmed, unfilled plate.


def add_joints(
    context: bpy.types.Context, segments: list, limits: tuple, clearance: float, spacing: float = JOINT_SPACING
) -> list:
    """Return joined meshes, keeping the input meshes intact if any operation fails."""
    return solve_with_fallback(lambda solver: _add_joints(context, segments, limits, clearance, spacing, solver))


def _triangle_count(mesh: bpy.types.Mesh) -> int:
    return len(mesh.loops) - 2 * len(mesh.polygons)


def _make_parts(segments: list) -> dict:
    windowed = sum(_triangle_count(mesh) for _, _, mesh in segments) >= WINDOW_MIN_TRIANGLES
    parts = {}
    for column, row, mesh in segments:
        bounds = mesh_bounds(mesh)
        if windowed:
            surface = read_surface(mesh)
            parts[column, row] = Segment(mesh, bounds, bounds[:2], polygon_tree(mesh), surface, mesh, 0.0, 0)
        else:
            parts[column, row] = Segment(
                mesh,
                bounds,
                bounds[:2],
                polygon_tree(mesh),
                None,
                mesh,
                validate_printable(mesh),
                _component_count(mesh),
            )
    return parts


def _join_all(tools: Tools, parts: dict, limits: tuple, clearance: float, spacing: float) -> None:
    for (column, row), lower in parts.items():
        for axis, key in enumerate(((column + 1, row), (column, row + 1))):
            upper = parts.get(key)
            if upper is not None:
                _join_neighbors(tools, lower, upper, axis, limits, clearance, spacing)


def _rebuild_parts(parts: dict, limits: tuple, created: list) -> list:
    """Return one mesh per segment, building new meshes only where a joint changed the surface."""
    result = []
    for (column, row), part in parts.items():
        if part.modified and part.surface is not None:
            created.append(build_mesh(part.surface))
            validate_printable(created[-1], limits)
            result.append((column, row, created[-1]))
        else:
            result.append((column, row, part.current))
    return result


def _make_tools(context: bpy.types.Context, solver: str, objects: list) -> Tools:
    profile = bpy.data.meshes.new("Dovetail Cutter")
    scratch = bpy.data.meshes.new("Dovetail Scratch")
    for name, mesh in (("Dovetail Cutter", profile), ("Dovetail Window", scratch)):
        objects.append(bpy.data.objects.new(name, mesh))
        context.collection.objects.link(objects[-1])
    return Tools(context, solver, *objects, profile, scratch)


def _add_joints(
    context: bpy.types.Context, segments: list, limits: tuple, clearance: float, spacing: float, solver: str
) -> list:
    created, objects, parts = [], [], {}
    tools = None
    try:
        tools = _make_tools(context, solver, objects)
        parts = _make_parts(segments)
        _join_all(tools, parts, limits, clearance, spacing)
        result = _rebuild_parts(parts, limits, created)
    except Exception:
        # Current meshes of unmodified segments are the caller's originals, so only owned ones go.
        owned = created + [part.current for part in parts.values() if part.current is not part.mesh]
        for mesh in owned:
            bpy.data.meshes.remove(mesh)
        raise
    else:
        for (_, _, original), (_, _, revised) in zip(segments, result, strict=True):
            if original != revised:
                bpy.data.meshes.remove(original)
        return result
    finally:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        if tools is not None:
            bpy.data.meshes.remove(tools.profile)
            bpy.data.meshes.remove(tools.scratch)
