import bpy
import os
import re


class GRIDFINITY_OT_batch_export(bpy.types.Operator):
    """Export Gridfinity objects grouped by world location reading direct object names"""
    bl_idname = "gridfinity.batch_export"
    bl_label = "Batch Export Gridfinity"
    bl_options = {'REGISTER'}

    def execute(self, context):
        props = context.scene.gridfinity
        export_path = bpy.path.abspath(props.export_path)

        if not os.path.isdir(export_path):
            self.report({'ERROR'}, "Target directory does not exist")
            return {'CANCELLED'}

        groups = group_gridfinity_objects(context.view_layer.objects)

        if not groups:
            self.report({'WARNING'}, "No Gridfinity mesh objects found")
            return {'CANCELLED'}

        exported_count = 0

        view_layer = context.view_layer
        orig_active = view_layer.objects.active
        orig_selected = context.selected_objects[:]

        used_filenames = set()

        try:
            for key, objs in sorted(groups.items()):
                bpy.ops.object.select_all(action='DESELECT')

                export_name = "Gridfinity_Export"

                for obj in objs:
                    obj.select_set(True)

                    clean = clean_blender_name(obj.name)
                    lower = clean.lower()

                    if "complete" in lower:
                        export_name = clean
                    elif "box" in lower and "complete" not in export_name.lower():
                        export_name = clean
                    elif export_name == "Gridfinity_Export":
                        export_name = clean

                export_name = safe_filename(export_name)

                filename = f"{export_name}.stl"

                if filename in used_filenames:
                    filename = f"{export_name}_{key[0]}_{key[1]}.stl"

                used_filenames.add(filename)

                view_layer.objects.active = objs[0]

                full_filepath = os.path.join(export_path, filename)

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

        finally:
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

        self.report({'INFO'}, f"Successfully exported {exported_count} STL files")
        return {'FINISHED'}


def clean_blender_name(name):
    return re.sub(r"\.\d{3}$", "", name)


def safe_filename(name):
    invalid = '<>:"/\\|?*'
    for char in invalid:
        name = name.replace(char, "_")
    return name.strip()


def group_gridfinity_objects(objects):
    groups = {}

    for obj in objects:
        if obj.type == 'MESH' and obj.name.lower().startswith("gridfinity"):
            world_loc = obj.matrix_world.to_translation()
            key = (round(world_loc.x, 2), round(world_loc.y, 2))

            if key not in groups:
                groups[key] = []

            groups[key].append(obj)

    return groups
