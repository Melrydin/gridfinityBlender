import bpy
import os
import re
import logging
from typing import List, Set, Tuple
from .constants import EXPORT_PARTNER_KEY
from .print_bed import METERS_TO_MM


# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# Constants
EXPORT_FILE_EXTENSION = ".stl"
INVALID_FILENAME_CHARS = '<>:"/\\|?*'


class GRIDFINITY_OT_batch_export(bpy.types.Operator):
    bl_idname = "gridfinity.batch_export"
    bl_label = "Batch Export Gridfinity"
    bl_options = {'REGISTER'}

    def execute(self, context: bpy.types.Context) -> Set[str]:
        try:
            export_path = self.validate_export_path(context)
            if export_path is None:
                return {'CANCELLED'}

            objects, hidden_count = collect_exportable_objects(context)
            if not objects:
                self.report({'WARNING'}, "No visible Gridfinity mesh objects found")
                return {'CANCELLED'}
            if hidden_count:
                self.report({'WARNING'}, f"Skipped {hidden_count} hidden Gridfinity objects")

            units = group_export_units(objects)
            exported_count = self.export_units(context, units, export_path)
            if exported_count != len(units):
                return {'CANCELLED'}

            self.report({'INFO'}, f"Successfully exported {exported_count} STL files")
            logger.info(f"Successfully exported {exported_count} STL files")
            return {'FINISHED'}

        except Exception as e:
            logger.error(f"Error during batch export: {str(e)}")
            self.report({'ERROR'}, f"Export failed: {str(e)}")
            return {'CANCELLED'}


    def validate_export_path(self, context: bpy.types.Context) -> str | None:
        try:
            props = context.scene.gridfinity
            export_path = bpy.path.abspath(props.export_path)

            if not os.path.isdir(export_path):
                self.report({'ERROR'}, "Target directory does not exist")
                logger.warning("Target directory does not exist")
                return None

            return export_path

        except Exception as e:
            logger.error(f"Error validating export path: {str(e)}")
            self.report({'ERROR'}, f"Invalid export path: {str(e)}")
            return None


    def export_units(
        self, context: bpy.types.Context, units: List[Tuple[str, List[bpy.types.Object]]], export_path: str
    ) -> int:
        """Write one STL per unit: a bin and a lid are separate printable parts even at the same position."""
        exported_count = 0
        view_layer = context.view_layer
        original_active = view_layer.objects.active
        original_selected = context.selected_objects[:]
        used_filenames: Set[str] = set()
        current_name = ""

        try:
            for current_name, members in units:
                filename = prepare_filename(safe_filename(clean_blender_name(current_name)), used_filenames)
                used_filenames.add(filename.lower())
                export_objects(context, members, os.path.join(export_path, filename))
                exported_count += 1
        except Exception as e:
            logger.error(f"Error exporting {current_name}: {str(e)}")
            self.report({'ERROR'}, f"Failed to export {current_name}: {str(e)}")
        finally:
            restore_selection(context, original_selected, original_active)

        return exported_count


def group_export_units(objects: List[bpy.types.Object]) -> List[Tuple[str, List[bpy.types.Object]]]:
    """Pair each file name with its objects: a mutually linked box and baseplate share a file named after the box."""
    units: List[Tuple[str, List[bpy.types.Object]]] = []
    consumed: Set[str] = set()
    for obj in objects:
        if obj.name in consumed:
            continue
        partner = obj.get(EXPORT_PARTNER_KEY)
        if partner is not None and partner in objects and partner.get(EXPORT_PARTNER_KEY) is obj:
            box, plate = (partner, obj) if "baseplate" in obj.name.lower() else (obj, partner)
            consumed.update((obj.name, partner.name))
            units.append((box.name, [box, plate]))
        else:
            units.append((obj.name, [obj]))
    return units


def export_objects(context: bpy.types.Context, objects: List[bpy.types.Object], filepath: str) -> None:
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    context.view_layer.objects.active = objects[0]

    # Geometry is in meters; slicers expect millimeters.
    result = bpy.ops.wm.stl_export(filepath=filepath, export_selected_objects=True, global_scale=METERS_TO_MM)
    if 'FINISHED' not in result:
        raise RuntimeError(f"STL export was cancelled for {objects[0].name}")


def restore_selection(
    context: bpy.types.Context, selected: List[bpy.types.Object], active: bpy.types.Object | None
) -> None:
    bpy.ops.object.select_all(action='DESELECT')
    for obj in selected:
        try:
            obj.select_set(True)
        except ReferenceError:
            pass
    try:
        context.view_layer.objects.active = active
    except ReferenceError:
        context.view_layer.objects.active = None


def collect_exportable_objects(context: bpy.types.Context) -> Tuple[List[bpy.types.Object], int]:
    """Visible Gridfinity meshes sorted by name, plus the number of hidden ones that were skipped."""
    objects = [obj for obj in context.view_layer.objects if is_gridfinity_object(obj)]
    visible = [obj for obj in objects if obj.visible_get(view_layer=context.view_layer)]
    return sorted(visible, key=lambda obj: obj.name), len(objects) - len(visible)


def prepare_filename(export_name: str, used_filenames: Set[str]) -> str:
    """Pick a file name whose lowercase form is unused, so case-insensitive filesystems do not overwrite."""
    filename = f"{export_name}{EXPORT_FILE_EXTENSION}"
    counter = 2
    while filename.lower() in used_filenames:
        filename = f"{export_name}_{counter}{EXPORT_FILE_EXTENSION}"
        counter += 1
    return filename


def clean_blender_name(name: str) -> str:
    try:
        return re.sub(r"\.\d{3}$", "", name)
    except Exception as e:
        logger.error(f"Error cleaning blender name '{name}': {str(e)}")
        return name


def safe_filename(name: str) -> str:
    try:
        for char in INVALID_FILENAME_CHARS:
            name = name.replace(char, "_")
        return name.strip()
    except Exception as e:
        logger.error(f"Error sanitizing filename '{name}': {str(e)}")
        return "invalid_filename"


def is_gridfinity_object(obj: bpy.types.Object) -> bool:
    try:
        return obj.type == 'MESH' and obj.name.lower().startswith("gridfinity")
    except Exception:
        return False
