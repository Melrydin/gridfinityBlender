import bpy
import os
import re
import logging
from typing import List, Tuple, Dict, Set


# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# Constants
EXPORT_FILE_EXTENSION = ".stl"
INVALID_FILENAME_CHARS = '<>:"/\\|?*'
DEFAULT_EXPORT_NAME = "Gridfinity_Export"


class GRIDFINITY_OT_batch_export(bpy.types.Operator):
    bl_idname = "gridfinity.batch_export"
    bl_label = "Batch Export Gridfinity"
    bl_options = {'REGISTER'}

    def execute(self, context):
        try:
            # Validate export path
            export_path = self.validate_export_path(context)
            if export_path is None:
                return {'CANCELLED'}

            # Collect and group gridfinity objects
            groups = self.collect_gridfinity_objects(context.view_layer.objects)
            if not groups:
                self.report({'WARNING'}, "No Gridfinity mesh objects found")
                return {'CANCELLED'}

            # Export all groups
            exported_count = self.export_groups(context, groups, export_path)

            self.report({'INFO'}, f"Successfully exported {exported_count} STL files")
            logger.info(f"Successfully exported {exported_count} STL files")
            return {'FINISHED'}

        except Exception as e:
            logger.error(f"Error during batch export: {str(e)}")
            self.report({'ERROR'}, f"Export failed: {str(e)}")
            return {'CANCELLED'}


    def validate_export_path(self, context):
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


    def collect_gridfinity_objects(self, objects):
        try:
            return group_gridfinity_objects(objects)
        except Exception as e:
            logger.error(f"Error collecting gridfinity objects: {str(e)}")
            self.report({'ERROR'}, f"Failed to collect objects: {str(e)}")
            return {}


    def export_groups(self, context, groups, export_path):
        exported_count = 0

        view_layer = context.view_layer
        orig_active = view_layer.objects.active
        orig_selected = context.selected_objects[:]

        used_filenames = set()

        try:
            for key, objs in sorted(groups.items()):
                # Select objects for export
                bpy.ops.object.select_all(action='DESELECT')

                # Determine export name based on object names
                export_name = self.prepare_export_name(objs)

                # Prepare filename ensuring uniqueness
                filename = self.prepare_filename(export_name, key, used_filenames)
                used_filenames.add(filename)

                # Set active object for export (required by some exporters)
                view_layer.objects.active = objs[0]
                full_filepath = os.path.join(export_path, filename)

                # Export using appropriate method based on Blender version
                if hasattr(bpy.ops.wm, "stl_export"):
                    bpy.ops.wm.stl_export(
                        filepath=full_filepath,
                        export_selected_objects=True
                    )
                else:
                    bpy.ops.export_mesh.stl(
                        filepath=full_filepath,
                        use_selection=True
                    )

                exported_count += 1

        except Exception as e:
            logger.error(f"Error exporting group at {key}: {str(e)}")
            self.report({'ERROR'}, f"Failed to export group at {key}: {str(e)}")
            # Continue with remaining groups rather than failing completely

        finally:
            # Restore original selection and active object
            bpy.ops.object.select_all(action='DESELECT')

            for obj in orig_selected:
                try:
                    obj.select_set(True)
                except ReferenceError:
                    pass

            try:
                view_layer.objects.active = orig_active
            except ReferenceError:
                view_layer.objects.active = None

        return exported_count


    def prepare_export_name(self, objs):
        try:
            export_name = DEFAULT_EXPORT_NAME

            for obj in objs:
                clean = clean_blender_name(obj.name)
                lower = clean.lower()

                if "complete" in lower:
                    export_name = clean
                elif "box" in lower and "complete" not in export_name.lower():
                    export_name = clean
                elif export_name == DEFAULT_EXPORT_NAME:
                    export_name = clean

            return safe_filename(export_name)

        except Exception as e:
            logger.error(f"Error preparing export name: {str(e)}")
            return DEFAULT_EXPORT_NAME


    def prepare_filename(self, export_name, key, used_filenames):
        try:
            filename = f"{export_name}{EXPORT_FILE_EXTENSION}"

            if filename in used_filenames:
                filename = f"{export_name}_{key[0]}_{key[1]}{EXPORT_FILE_EXTENSION}"

            return filename

        except Exception as e:
            logger.error(f"Error preparing filename: {str(e)}")
            # Fallback to a simple filename if there's an error
            return f"export_{hash(str(key)) % 10000}{EXPORT_FILE_EXTENSION}"


def clean_blender_name(name):
    try:
        return re.sub(r"\.\d{3}$", "", name)
    except Exception as e:
        logger.error(f"Error cleaning blender name '{name}': {str(e)}")
        return name


def safe_filename(name):
    try:
        for char in INVALID_FILENAME_CHARS:
            name = name.replace(char, "_")
        return name.strip()
    except Exception as e:
        logger.error(f"Error sanitizing filename '{name}': {str(e)}")
        return "invalid_filename"


def group_gridfinity_objects(objects):
    try:
        groups = {}

        for obj in objects:
            if obj.type == 'MESH' and obj.name.lower().startswith("gridfinity"):
                world_loc = obj.matrix_world.to_translation()
                key = (round(world_loc.x, 2), round(world_loc.y, 2))

                if key not in groups:
                    groups[key] = []

                groups[key].append(obj)

        return groups

    except Exception as e:
        logger.error(f"Error grouping gridfinity objects: {str(e)}")
        return {}


def is_gridfinity_object(obj):
    try:
        return obj.type == 'MESH' and obj.name.lower().startswith("gridfinity")
    except Exception:
        return False


def get_object_position(obj):
    try:
        world_loc = obj.matrix_world.to_translation()
        return (round(world_loc.x, 2), round(world_loc.y, 2))
    except Exception:
        return (0.0, 0.0)
