"""Plan and cut a baseplate in its original grid coordinates."""

from itertools import product
from math import floor, isclose, isfinite

import bpy
import bmesh

from .geometry import GRIDFINITY_PITCH, tile_baseplate_mesh


METERS_TO_MM = 1000.0
# Blender stores mesh coordinates as float32. Allow up to one micrometer
# when comparing dimensions and deciding if a coordinate is on a grid line.
BOUNDS_TOLERANCE = 0.000001
BASEPLATE_MM_EXPORT = "gridfinity_baseplate_mm_export"


def mesh_bounds(mesh):
    if not mesh.vertices:
        raise ValueError("The baseplate contains no mesh geometry.")
    return [
        (min(vertex.co[axis] for vertex in mesh.vertices),
         max(vertex.co[axis] for vertex in mesh.vertices))
        for axis in range(3)
    ]


def plan_axis(lower, upper, grid_origin, limit):
    spans = []
    while upper - lower > limit + BOUNDS_TOLERANCE:
        index = floor((lower + limit + BOUNDS_TOLERANCE - grid_origin) / GRIDFINITY_PITCH)
        cut = grid_origin + index * GRIDFINITY_PITCH
        if cut <= lower + BOUNDS_TOLERANCE:
            raise ValueError("The print bed is too small to split this baseplate along the 42 mm grid.")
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


def validate_printable(mesh, limits=()):
    for (lower, upper), limit in zip(mesh_bounds(mesh), limits):
        if upper - lower > limit + BOUNDS_TOLERANCE:
            raise ValueError("A baseplate segment exceeds the print bed dimensions.")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        volume = bm.calc_volume(signed=True)
        if (not bm.faces
                or any(not edge.is_manifold or not edge.is_contiguous for edge in bm.edges)
                or any(not vertex.is_manifold for vertex in bm.verts)
                or volume <= 0):
            raise ValueError("The baseplate mesh is not a closed printable solid.")
        return volume
    finally:
        bm.free()


def clip_to_box(context, obj, cutter, bounds):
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

    modifier = obj.modifiers.new(name="Print Bed Cut", type="BOOLEAN")
    modifier.operation = 'INTERSECT'
    modifier.solver = 'EXACT'
    modifier.object = cutter
    try:
        context.view_layer.update()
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
        bm.to_mesh(mesh)
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()
    return mesh


def tile_for_print_bed(obj, grid_size, bounds, limits):
    """Build the same closed rectangular cell blocks that a grid-line cut would yield."""
    origin = -GRIDFINITY_PITCH / 2
    axes = [
        [range(round((start - origin) / GRIDFINITY_PITCH), round((end - origin) / GRIDFINITY_PITCH))
         for start, end in plan_axis(lower, upper, origin, limit)]
        for (lower, upper), limit in zip(bounds, limits)
    ]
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


def split_for_print_bed(context, obj, bounds, limits):
    """Return row/column meshes for an oversized plate, or no meshes if it fits."""
    x_spans, y_spans = (
        plan_axis(lower, upper, 0.0, limit)
        for (lower, upper), limit in zip(bounds, limits)
    )
    if len(x_spans) == len(y_spans) == 1:
        validate_printable(obj.data, limits)
        return []

    source_volume = validate_printable(obj.data)
    cutter_mesh = bpy.data.meshes.new("Print Bed Cutter")
    cutter = bpy.data.objects.new("Print Bed Cutter", cutter_mesh)
    context.collection.objects.link(cutter)
    segments = []
    segment_volumes = []
    axis_spans = (x_spans, y_spans)
    outer_box = [(lower - GRIDFINITY_PITCH, upper + GRIDFINITY_PITCH) for lower, upper in bounds]

    def cut_region(source, indices):
        # Bisect the list of segments and recurse on smaller meshes rather
        # than running an intersection against the entire plate for each part.
        axis = max((0, 1), key=lambda index: len(indices[index]))
        index_range = indices[axis]
        middle = index_range.start + len(index_range) // 2
        plane = axis_spans[axis][middle][0]
        for half, keep_lower in ((range(index_range.start, middle), True),
                                 (range(middle, index_range.stop), False)):
            clip_bounds = outer_box[:]
            lower, upper = clip_bounds[axis]
            clip_bounds[axis] = (lower, plane) if keep_lower else (plane, upper)
            mesh = clip_to_box(context, source, cutter, clip_bounds)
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
                intermediate = bpy.data.objects.new("Print Bed Section", mesh)
                context.collection.objects.link(intermediate)
                try:
                    cut_region(intermediate, sub_indices)
                finally:
                    bpy.data.objects.remove(intermediate, do_unlink=True)
                    bpy.data.meshes.remove(mesh)

    try:
        cut_region(obj, (range(len(x_spans)), range(len(y_spans))))
        if not segments or not isclose(sum(segment_volumes), source_volume, rel_tol=0.00001, abs_tol=1e-12):
            raise ValueError("The print bed cuts did not preserve the complete baseplate.")
    except Exception:
        for _, _, mesh in segments:
            bpy.data.meshes.remove(mesh)
        raise
    finally:
        bpy.data.objects.remove(cutter, do_unlink=True)
        bpy.data.meshes.remove(cutter_mesh)
    return segments
