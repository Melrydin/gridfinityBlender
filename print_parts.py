"""Splitting a finished box or baseplate into printable parts, joining and publishing them."""

from dataclasses import dataclass, field

import bpy
import mathutils

from . import dovetails, geometry, print_bed
from .constants import EXPORT_PARTNER_KEY

BoxParts = dict[tuple[int, int], bpy.types.Object]


@dataclass
class PartsState:
    """What finalizing has created so far, so a failure can remove exactly that."""

    bounds: list[tuple[float, float]] = field(default_factory=list)
    segments: list = field(default_factory=list)
    # None until the box is published; discard_box then removes the published parts instead of the source.
    published: list[bpy.types.Object] | None = None
    box_parts: BoxParts = field(default_factory=dict)


def remove_mesh_object(obj: bpy.types.Object) -> None:
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def center_origin_to_bounds(obj: bpy.types.Object, assembly_center: tuple[float, float] | None = None) -> None:
    mesh = obj.data
    if not mesh.vertices:
        return

    (min_x, max_x), (min_y, max_y), (min_z, _) = print_bed.mesh_bounds(mesh)

    center_x = (min_x + max_x) / 2.0
    center_y = (min_y + max_y) / 2.0
    center = mathutils.Vector((center_x, center_y, min_z))

    mesh.transform(mathutils.Matrix.Translation(-center))
    mesh.update()
    if assembly_center is None:
        obj.location = (0.0, 0.0, min_z)
    else:
        obj.location = (center_x - assembly_center[0], center_y - assembly_center[1], min_z)


def finalize_single(context: bpy.types.Context, obj: bpy.types.Object, name: str) -> None:
    if obj.name not in context.collection.objects:
        context.collection.objects.link(obj)
    obj.name = name
    center_origin_to_bounds(obj)


def plan_box_spans(params: dict, bounds: list, limits: tuple, with_baseplate: bool) -> tuple | None:
    """Row and column spans for a box that exceeds the print bed, or None when it needs no split."""
    if not limits:
        return None
    clearance = bpy.context.scene.gridfinity.dovetail_clearance / print_bed.METERS_TO_MM
    joint_space = dovetails.minimum_joint_space(clearance)
    if with_baseplate:
        grid_size = (params["nx"], params["ny"])
        return print_bed.plan_complete_box(bounds, grid_size, limits, dovetails.MIN_REACH, joint_space)
    if not any(
        upper - lower > limit + print_bed.BOUNDS_TOLERANCE
        for (lower, upper), limit in zip(bounds, limits, strict=False)
    ):
        return None
    grid_origin = tuple(-params[key] * geometry.GRIDFINITY_PITCH / 2 for key in ("nx", "ny"))
    return print_bed.plan_box(bounds, grid_origin, limits, dovetails.MIN_REACH, joint_space)


def box_joint_limits(params: dict, bounds: list, limits: tuple, with_baseplate: bool) -> tuple:
    """Limits for the box dovetails: the box is inset from its baseplate, which must still fit beside a tab."""
    if not with_baseplate:
        return limits
    plate_sizes = (params[key] * geometry.GRIDFINITY_PITCH for key in ("nx", "ny"))
    return tuple(
        limit - (plate_size - (upper - lower)) / 2
        for limit, plate_size, (lower, upper) in zip(limits, plate_sizes, bounds, strict=False)
    )


def pair_for_export(box: bpy.types.Object, baseplate: bpy.types.Object) -> None:
    """Link both objects to each other; the batch export writes a mutually linked pair as one STL."""
    box[EXPORT_PARTNER_KEY] = baseplate
    baseplate[EXPORT_PARTNER_KEY] = box


def publish_segments(
    context: bpy.types.Context, obj: bpy.types.Object, name: str, bounds: list, segments: list, export_key: str
) -> list:
    center = tuple((lower + upper) / 2 for lower, upper in bounds[:2])
    parts = []
    try:
        for column, row, mesh in segments:
            part = bpy.data.objects.new(f"{name}_Part_{column}_{row}", mesh)
            parts.append(part)
            context.collection.objects.link(part)
            part[export_key] = True
            center_origin_to_bounds(part, center)
    except Exception:
        for part in parts:
            bpy.data.objects.remove(part, do_unlink=True)
        raise
    remove_mesh_object(obj)
    return parts


def discard_segment_meshes(segments: list) -> None:
    for _, _, mesh in segments:
        bpy.data.meshes.remove(mesh)


def bed_limits(context: bpy.types.Context) -> tuple:
    props = context.scene.gridfinity
    return print_bed.print_bed_limits(context) if props.split_to_fit_print_bed else ()


def split_box(
    context: bpy.types.Context,
    obj: bpy.types.Object,
    name: str,
    params: dict,
    plan: tuple,
    state: PartsState,
    with_baseplate: bool,
) -> None:
    limits, spans = plan
    clearance = context.scene.gridfinity.dovetail_clearance / print_bed.METERS_TO_MM
    state.segments = print_bed.split_mesh(context, obj, state.bounds, limits, spans)
    joint_limits = box_joint_limits(params, state.bounds, limits, with_baseplate)
    state.segments = dovetails.add_joints(
        context, state.segments, joint_limits, clearance, spacing=geometry.GRIDFINITY_PITCH
    )
    state.published = publish_segments(context, obj, name, state.bounds, state.segments, print_bed.BOX_PART_MM_EXPORT)
    state.box_parts = {
        (column, row): part for (column, row, _), part in zip(state.segments, state.published, strict=True)
    }


def build_box(
    context: bpy.types.Context, obj: bpy.types.Object, name: str, params: dict, state: PartsState, with_baseplate: bool
) -> None:
    limits = bed_limits(context)
    state.bounds = print_bed.mesh_bounds(obj.data)
    spans = plan_box_spans(params, state.bounds, limits, with_baseplate)
    if spans:
        split_box(context, obj, name, params, (limits, spans), state, with_baseplate)
        return
    finalize_single(context, obj, name)
    state.published = [obj]
    state.box_parts = {(1, 1): obj}


def discard_box(obj: bpy.types.Object, state: PartsState) -> None:
    if state.published is None:
        remove_mesh_object(obj)
        discard_segment_meshes(state.segments)
        return
    for part in state.published:
        remove_mesh_object(part)


def cut_plate(
    context: bpy.types.Context, obj: bpy.types.Object, grid_size: tuple | None, bounds: list, cut: tuple
) -> list:
    limits, tab_reach = cut
    if grid_size is None:
        return print_bed.split_for_print_bed(context, obj, bounds, limits, tab_reach) if limits else []
    # The unit mesh is already in its final profile, including
    # optional magnet pockets. Tiling translates it by exact pitch.
    for axis, cells in enumerate(grid_size):
        lower, upper = bounds[axis]
        bounds[axis] = (lower, upper + (cells - 1) * geometry.GRIDFINITY_PITCH)
    return print_bed.tile_for_print_bed(obj, grid_size, bounds, limits, tab_reach)


def build_baseplate_segments(
    context: bpy.types.Context, obj: bpy.types.Object, grid_size: tuple | None, with_box: bool, state: PartsState
) -> None:
    props = context.scene.gridfinity
    limits = bed_limits(context)
    state.bounds = print_bed.mesh_bounds(obj.data)
    # A complete box is cut at seams that leave room for its own dovetails, so plan with them either way.
    tab_reach = dovetails.MIN_REACH if limits and (props.baseplate_dovetails or with_box) else 0.0
    state.segments = cut_plate(context, obj, grid_size, state.bounds, (limits, tab_reach))
    if tab_reach and state.segments and props.baseplate_dovetails:
        clearance = props.dovetail_clearance / print_bed.METERS_TO_MM
        state.segments = dovetails.add_joints(context, state.segments, limits, clearance)


def place_single_baseplate(
    context: bpy.types.Context, obj: bpy.types.Object, name: str, box_parts: BoxParts | None
) -> None:
    obj[print_bed.BASEPLATE_MM_EXPORT] = True
    finalize_single(context, obj, name)
    if box_parts:
        pair_for_export(box_parts[1, 1], obj)


def publish_baseplate(context: bpy.types.Context, obj: bpy.types.Object, name: str, state: PartsState) -> None:
    parts = publish_segments(context, obj, name, state.bounds, state.segments, print_bed.BASEPLATE_MM_EXPORT)
    if state.box_parts:
        for (column, row, _), part in zip(state.segments, parts, strict=True):
            pair_for_export(state.box_parts[column, row], part)


def discard_baseplate(obj: bpy.types.Object, state: PartsState) -> None:
    remove_mesh_object(obj)
    discard_segment_meshes(state.segments)
