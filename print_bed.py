"""Plan and cut Gridfinity meshes in their original coordinates."""

from array import array
from itertools import product
from math import ceil, floor, isclose, isfinite

import bmesh
import bpy

from .geometry import GRIDFINITY_PITCH, tile_baseplate_mesh

METERS_TO_MM = 1000.0
# Blender stores mesh coordinates as float32. Allow up to one micrometer
# when comparing dimensions and deciding if a coordinate is on a grid line.
BOUNDS_TOLERANCE = 0.000001
BASEPLATE_MM_EXPORT = "gridfinity_baseplate_mm_export"
BOX_PART_MM_EXPORT = "gridfinity_box_part_mm_export"


def mesh_bounds(mesh):
    vertices = mesh.vertices
    if not vertices:
        raise ValueError("The model contains no mesh geometry.")
    coordinates = array("f", [0.0]) * (3 * len(vertices))
    vertices.foreach_get("co", coordinates)
    bounds = []
    for axis in range(3):
        values = coordinates[axis::3]
        bounds.append((min(values), max(values)))
    return bounds


def plan_axis(lower, upper, grid_origin, limit, tab_reach=0.0):
    start = lower
    spans = []
    while upper - lower > limit + BOUNDS_TOLERANCE:
        index = floor((lower + limit - tab_reach + BOUNDS_TOLERANCE - grid_origin) / GRIDFINITY_PITCH)
        cut = grid_origin + index * GRIDFINITY_PITCH
        if cut <= lower + BOUNDS_TOLERANCE:
            if tab_reach:
                # The neighboring part may have space for a tab in the other direction.
                return plan_axis(start, upper, grid_origin, limit)
            raise ValueError("The print bed is too small to split this model along the 42 mm grid.")
        if (
            tab_reach
            and upper - cut < GRIDFINITY_PITCH / 3
            and cut - GRIDFINITY_PITCH > lower + BOUNDS_TOLERANCE
            and upper - (cut - GRIDFINITY_PITCH) <= limit + BOUNDS_TOLERANCE
        ):
            # Balance the last two pieces when the greedy cut would leave
            # a thin drawer-edge strip with little room for a cross seam.
            cut -= GRIDFINITY_PITCH
        spans.append((lower, cut))
        lower = cut
    spans.append((lower, upper))
    return spans


def print_bed_limits(context):
    props = context.scene.gridfinity
    limits = (props.print_bed_x / METERS_TO_MM, props.print_bed_y / METERS_TO_MM)
    if any(not isfinite(limit) or limit <= 0 for limit in limits):
        raise ValueError("Enter positive print bed dimensions.")
    return limits


def validate_printable(mesh: bpy.types.Mesh, limits: tuple = ()) -> float:
    if limits and any(
        upper - lower > limit + BOUNDS_TOLERANCE
        for (lower, upper), limit in zip(mesh_bounds(mesh), limits, strict=False)
    ):
        raise ValueError("A segment exceeds the print bed dimensions.")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        volume = bm.calc_volume(signed=True)
        if (
            not bm.faces
            or any(not edge.is_manifold or not edge.is_contiguous for edge in bm.edges)
            or any(not vertex.is_manifold for vertex in bm.verts)
            or volume <= 0
        ):
            raise ValueError("The mesh is not a closed printable solid.")
        return volume
    finally:
        bm.free()


def boolean_solvers():
    available = bpy.types.BooleanModifier.bl_rna.properties["solver"].enum_items
    return ("MANIFOLD", "EXACT") if "MANIFOLD" in available else ("EXACT",)


def solve_with_fallback(build):
    solvers = boolean_solvers()
    for solver in solvers[:-1]:
        try:
            return build(solver)
        except (RuntimeError, ValueError):
            # Each build owns and removes its failed meshes before retrying.
            continue
    return build(solvers[-1])


def boolean_mesh(context, obj, cutter, operation, *, solver="EXACT"):  # noqa: PLR0915
    modifier = obj.modifiers.new(name="Print Bed Boolean", type="BOOLEAN")
    try:
        modifier.operation = operation
        modifier.solver = solver
        modifier.object = cutter
        depsgraph = context.evaluated_depsgraph_get()
        mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
    finally:
        obj.modifiers.remove(modifier)

    # Exact cuts through float32 reference vertices can create microscopic
    # edges that collapse when centered or converted to STL coordinates.
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=0.0000001)
        if operation in {"UNION", "DIFFERENCE"}:
            # Keep tessellation stable between successive joints on the
            # same segment, including the faces around magnet pockets.
            bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 3])
        bm.to_mesh(mesh)
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()
    return mesh


def clip_to_box(context, obj, cutter, bounds, *, solver="EXACT"):
    # Write explicit corner coordinates so neighboring cut faces use identical
    # floating-point coordinates on their common plane.
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=1.0)
        for vertex in bm.verts:
            for axis, (lower, upper) in enumerate(bounds):
                vertex.co[axis] = lower if vertex.co[axis] < 0 else upper
        bm.to_mesh(cutter.data)
    finally:
        bm.free()
    return boolean_mesh(context, obj, cutter, "INTERSECT", solver=solver)


def tile_for_print_bed(obj, grid_size, bounds, limits, tab_reach=0.0):  # noqa: PLR0915
    """Build the same closed rectangular cell blocks that a grid-line cut would yield."""
    if limits:
        origin = -GRIDFINITY_PITCH / 2
        axes = [
            [
                range(round((start - origin) / GRIDFINITY_PITCH), round((end - origin) / GRIDFINITY_PITCH))
                for start, end in plan_axis(lower, upper, origin, limit, tab_reach)
            ]
            for (lower, upper), limit in zip(bounds, limits, strict=False)
        ]
    else:
        axes = [[range(cells)] for cells in grid_size]
    unit = obj.data
    if grid_size == (1, 1):
        validate_printable(unit, limits)
        return []

    segments = []
    try:
        for (col, columns), (row, rows) in product(enumerate(axes[0], 1), enumerate(axes[1], 1)):
            mesh = bpy.data.meshes.new("Gridfinity Baseplate")
            segments.append((col, row, mesh))
            bm = tile_baseplate_mesh(unit, columns, rows)
            try:
                bm.to_mesh(mesh)
            finally:
                bm.free()
            validate_printable(mesh, limits)
    except Exception:
        for _, _, mesh in segments:
            bpy.data.meshes.remove(mesh)
        raise

    if len(segments) == 1:
        obj.data = segments[0][2]
        bpy.data.meshes.remove(unit)
        return []
    return segments


def split_for_print_bed(context, obj, bounds, limits, tab_reach=0.0):
    """Return row/column meshes for an oversized plate, or no meshes if it fits."""
    axis_spans = tuple(
        plan_axis(lower, upper, 0.0, limit, tab_reach) for (lower, upper), limit in zip(bounds, limits, strict=False)
    )
    if all(len(spans) == 1 for spans in axis_spans):
        validate_printable(obj.data, limits)
        return []
    return split_mesh(context, obj, bounds, limits, axis_spans)


def plan_box_axis(lower, upper, grid_origin, limit, tab_reach):
    """Prefer cell boundaries and distribute fine cuts when the grid cannot fit."""
    if upper - lower <= limit + BOUNDS_TOLERANCE:
        return [(lower, upper)]
    if limit <= tab_reach + BOUNDS_TOLERANCE:
        raise ValueError("The print bed is too small to fit a box segment with its joints.")
    try:
        spans = plan_axis(lower, upper, grid_origin, limit, tab_reach)
    except ValueError:
        spans = []
    usable = limit - tab_reach
    if spans and all(end - start <= usable + BOUNDS_TOLERANCE for start, end in spans[:-1]):
        return spans
    # Each nonfinal piece must leave room for its outgoing tab.
    count = ceil((upper - lower - tab_reach - BOUNDS_TOLERANCE) / usable)
    step = min(usable, (upper - lower) / count)
    edges = [lower + step * index for index in range(count)] + [upper]
    return list(zip(edges, edges[1:], strict=False))


def plan_box(
    bounds: list, grid_origin: tuple, limits: tuple, tab_reach: float, joint_space: tuple, spans: tuple | None = None
) -> tuple:
    """Reject partitions without space for a joint before creating any meshes; planned spans may be given."""
    normal_depth, tangent_length = joint_space
    for axis, (lower, upper) in enumerate(bounds[:2]):
        if upper - lower > limits[axis] + BOUNDS_TOLERANCE and (
            limits[axis] + BOUNDS_TOLERANCE < normal_depth or limits[1 - axis] + BOUNDS_TOLERANCE < tangent_length
        ):
            raise ValueError("The print bed is too small to fit a box segment with its joints.")
    if spans is None:
        spans = tuple(
            plan_box_axis(lower, upper, origin, limit, tab_reach)
            for (lower, upper), origin, limit in zip(bounds, grid_origin, limits, strict=False)
        )
    widths = tuple([upper - lower for lower, upper in axis] for axis in spans)
    for axis, sizes in enumerate(widths):
        if len(sizes) == 1:
            continue
        if min(widths[1 - axis]) + BOUNDS_TOLERANCE < tangent_length or any(
            max(a, b) + BOUNDS_TOLERANCE < normal_depth for a, b in zip(sizes, sizes[1:], strict=False)
        ):
            raise ValueError("The print bed is too small to fit a box segment with its joints.")
    return spans


def plan_complete_box(
    bounds: list, grid_size: tuple, limits: tuple, tab_reach: float, joint_space: tuple
) -> tuple | None:
    """Cut a complete box at its baseplate's seams so every box part sits on exactly one baseplate part."""
    plate_axes = [
        plan_axis(
            -GRIDFINITY_PITCH / 2,
            cells * GRIDFINITY_PITCH - GRIDFINITY_PITCH / 2,
            -GRIDFINITY_PITCH / 2,
            limit,
            tab_reach,
        )
        for cells, limit in zip(grid_size, limits, strict=True)
    ]
    if all(len(axis) == 1 for axis in plate_axes):
        return None
    spans = []
    for (lower, upper), axis, cells in zip(bounds, plate_axes, grid_size, strict=False):
        # The baseplate frame starts at the first cell center; the box frame is centered on the grid.
        shift = (cells - 1) * GRIDFINITY_PITCH / 2
        edges = [lower] + [start - shift for start, _ in axis[1:]] + [upper]
        spans.append(list(zip(edges, edges[1:], strict=False)))
    return plan_box(bounds, (0.0, 0.0), limits, tab_reach, joint_space, tuple(spans))


def split_mesh(context, obj, bounds, limits, axis_spans):
    """Intersect the source solid with the planned row and column spans."""
    source_volume = validate_printable(obj.data)
    return solve_with_fallback(
        lambda solver: _split_mesh(context, obj, bounds, limits, axis_spans, source_volume, solver),
    )


def _split_mesh(context, obj, bounds, limits, axis_spans, source_volume, solver):  # noqa: PLR0915
    cutter_mesh = bpy.data.meshes.new("Print Bed Cutter")
    cutter = None
    segments = []
    segment_volumes = []
    outer_box = [(lower - GRIDFINITY_PITCH, upper + GRIDFINITY_PITCH) for lower, upper in bounds]

    def cut_region(source, indices):  # noqa: PLR0915
        # Bisect the list of segments and recurse on smaller meshes rather
        # than running an intersection against the entire plate for each part.
        axis = max((0, 1), key=lambda index: len(indices[index]))
        index_range = indices[axis]
        middle = index_range.start + len(index_range) // 2
        plane = axis_spans[axis][middle][0]
        for half, keep_lower in ((range(index_range.start, middle), True), (range(middle, index_range.stop), False)):
            clip_bounds = outer_box[:]
            lower, upper = clip_bounds[axis]
            clip_bounds[axis] = (lower, plane) if keep_lower else (plane, upper)
            mesh = clip_to_box(context, source, cutter, clip_bounds, solver=solver)
            if not mesh.vertices:
                # The last tile in a fitted drawer can contain only empty space.
                bpy.data.meshes.remove(mesh)
                continue

            sub_indices = list(indices)
            sub_indices[axis] = half
            columns, rows = sub_indices
            if len(columns) == len(rows) == 1:
                segments.append((columns.start + 1, rows.start + 1, mesh))
                segment_volumes.append(validate_printable(mesh, limits))
            else:
                intermediate = None
                try:
                    intermediate = bpy.data.objects.new("Print Bed Section", mesh)
                    context.collection.objects.link(intermediate)
                    cut_region(intermediate, sub_indices)
                finally:
                    if intermediate is not None:
                        bpy.data.objects.remove(intermediate, do_unlink=True)
                    bpy.data.meshes.remove(mesh)

    try:
        cutter = bpy.data.objects.new("Print Bed Cutter", cutter_mesh)
        context.collection.objects.link(cutter)
        cut_region(obj, tuple(range(len(spans)) for spans in axis_spans))
        if not segments or not isclose(sum(segment_volumes), source_volume, rel_tol=0.00001, abs_tol=1e-12):
            raise ValueError("The print bed cuts did not preserve the complete model.")
    except Exception:
        for _, _, mesh in segments:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        if cutter is not None:
            bpy.data.objects.remove(cutter, do_unlink=True)
        bpy.data.meshes.remove(cutter_mesh)
    return segments
