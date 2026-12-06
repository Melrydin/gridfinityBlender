import bpy
import bmesh
import mathutils
from . import dovetails, geometry, print_bed


def create_object_from_bmesh(name, bm, collection):
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def apply_modifiers_via_depsgraph(obj, depsgraph):
    eval_obj = obj.evaluated_get(depsgraph)
    new_mesh = bpy.data.meshes.new_from_object(eval_obj)

    old_mesh = obj.data
    obj.data = new_mesh
    obj.modifiers.clear()

    bpy.data.meshes.remove(old_mesh)


def center_origin_to_bounds(obj, assembly_center=None):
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


def remove_mesh_object(obj):
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def create_lip_grid_object(context, params, nx, ny, name):
    verts, faces = geometry.generate_lip_array(
        nx, ny, params['use_magnets'], params['use_infill'], params['stackable_baseplate']
    )
    if not verts:
        raise ValueError("Failed to generate lip array geometry.")

    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    try:
        mesh.from_pydata(verts, [], faces)
        bm.from_mesh(mesh)
        geometry.stitch_lip_array(bm)
        # The reference pieces contain non-planar faces around the magnet
        # pockets. Triangulate before exact Boolean cuts to keep them closed.
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
    except Exception:
        bpy.data.meshes.remove(mesh)
        raise
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    context.collection.objects.link(obj)
    return obj


def apply_tab_label(context, target_obj, params):
    overrides = params['compartment_labels']
    default = params['label_text']
    labels = []
    divided = (params['divisions_x'], params['divisions_y']) != (1, 1)
    for surface in params.get('label_surfaces', []):
        column, row = surface.compartment
        text = overrides.get(f"{column}_{row}", default) if divided else default
        if text.strip():
            labels.append((text, surface))
    if not labels:
        return

    text_objects = []
    vertices, faces = [], []
    try:
        for text, surface in labels:
            text_obj = geometry.create_tab_text_object(params, text, surface)
            text_objects.append(text_obj)
            context.collection.objects.link(text_obj)
        context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        for text_obj in text_objects:
            evaluated = text_obj.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                offset = len(vertices)
                vertices.extend(evaluated.matrix_world @ vertex.co for vertex in mesh.vertices)
                faces.extend(tuple(offset + index for index in face.vertices) for face in mesh.polygons)
            finally:
                evaluated.to_mesh_clear()
    finally:
        for text_obj in text_objects:
            curve = text_obj.data
            bpy.data.objects.remove(text_obj, do_unlink=True)
            bpy.data.curves.remove(curve)

    if not faces:
        return
    cutter_mesh = bpy.data.meshes.new("LabelMesh")
    cutter_mesh.from_pydata(vertices, [], faces)
    cutter_obj = bpy.data.objects.new("LabelMesh", cutter_mesh)
    context.collection.objects.link(cutter_obj)
    modifier = target_obj.modifiers.new(name="LabelBool", type='BOOLEAN')
    modifier.operation = 'UNION' if params['label_style'] == 'EMBOSSED' else 'DIFFERENCE'
    modifier.object = cutter_obj
    modifier.solver = 'EXACT'
    modifier_name = modifier.name
    try:
        context.view_layer.update()
        apply_modifiers_via_depsgraph(target_obj, context.evaluated_depsgraph_get())
    finally:
        remaining = target_obj.modifiers.get(modifier_name)
        if remaining is not None:
            target_obj.modifiers.remove(remaining)
        remove_mesh_object(cutter_obj)


class GridfinityBaseOperator(bpy.types.Operator):
    bl_options = {'REGISTER', 'UNDO'}

    def get_base_params(self, context):
        props = context.scene.gridfinity

        if props.use_official_height:
            actual_height_mm = props.gridfinity_z * 7.0
        else:
            actual_height_mm = props.bin_height

        return {
            'nx': props.x,
            'ny': props.y,
            'height_mm': actual_height_mm,
            'thickness_mm': props.bin_wall_thickness,
            'use_magnets': props.use_magnets,
            'use_infill': props.use_infill,
            'bin_add_profile': props.bin_add_profile,
            'lid_thickness': props.lid_thickness,
            'bin_wall_thickness': props.bin_wall_thickness,
            'divisions_x': props.divisions_x,
            'divisions_y': props.divisions_y,
            'lid_tolerance': props.lid_tolerance,
            'lid_add_profile': props.lid_add_profile,
            'stackable_baseplate': props.stackable_baseplate,
            'use_scoop': props.use_scoop,
            'bin_add_label_tab': props.bin_add_label_tab,
            'label_text': props.label_text,
            'compartment_labels': props.get('compartment_labels', {}),
            'label_style': props.label_style
        }

    def generate_hollow_bin(self, params):
        label_surfaces = []
        try:
            mesh = geometry.create_bin_mesh(
                params['nx'], params['ny'], params['height_mm'], params['thickness_mm'],
                params['bin_add_profile'], params['bin_add_label_tab'], use_scoop=params['use_scoop'],
                divisions_x=params['divisions_x'], divisions_y=params['divisions_y'],
                label_surfaces=label_surfaces,
            )
            if label_surfaces:
                params['label_surfaces'] = label_surfaces
            return mesh
        except ValueError as error:
            self.report({'ERROR'}, str(error))
            return None

    def finalize_object(self, context, obj, name):
        if obj.name not in context.collection.objects:
            context.collection.objects.link(obj)
        obj.name = name
        center_origin_to_bounds(obj)
        return {'FINISHED'}

    def publish_segments(self, context, obj, name, bounds, segments, export_key):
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

    def report_split(self, component, bounds, part_count):
        width, depth = ((upper - lower) * print_bed.METERS_TO_MM for lower, upper in bounds[:2])
        self.report(
            {'INFO'},
            f"{component} ({width:.2f} × {depth:.2f} mm) exceeds the print bed. "
            f"Created {part_count} printable parts.",
        )

    def finalize_box(self, context, obj, name, params, *, hollow, with_baseplate=False):
        segments = []
        published = None
        success = False
        try:
            if hollow and params['bin_add_label_tab']:
                apply_tab_label(context, obj, params)
            props = context.scene.gridfinity
            limits = print_bed.print_bed_limits(context) if props.split_to_fit_print_bed else ()
            bounds = print_bed.mesh_bounds(obj.data)
            if any(upper - lower > limit + print_bed.BOUNDS_TOLERANCE
                   for (lower, upper), limit in zip(bounds, limits)):
                clearance = props.dovetail_clearance / print_bed.METERS_TO_MM
                grid_origin = tuple(-params[key] * geometry.GRIDFINITY_PITCH / 2 for key in ('nx', 'ny'))
                spans = print_bed.plan_box(
                    bounds, grid_origin, limits, dovetails.MIN_REACH, dovetails.minimum_joint_space(clearance),
                )
                segments = print_bed.split_mesh(context, obj, bounds, limits, spans)
                segments = dovetails.add_joints(context, segments, limits, clearance, spacing=geometry.GRIDFINITY_PITCH)
                published = self.publish_segments(context, obj, name, bounds, segments, print_bed.BOX_PART_MM_EXPORT)
            else:
                self.finalize_object(context, obj, name)
                published = [obj]
            if with_baseplate and self.create_print_bed_baseplate(context, params) == {'CANCELLED'}:
                return {'CANCELLED'}
            success = True
        except ValueError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            if not success:
                if published is None:
                    remove_mesh_object(obj)
                    for _, _, mesh in segments:
                        bpy.data.meshes.remove(mesh)
                else:
                    for part in published:
                        remove_mesh_object(part)
        if segments:
            self.report_split("Box", bounds, len(segments))
        return {'FINISHED'}

    def finalize_baseplate(self, context, obj, name, grid_size=None):
        segments = []
        try:
            props = context.scene.gridfinity
            limits = print_bed.print_bed_limits(context) if props.split_to_fit_print_bed else ()
            bounds = print_bed.mesh_bounds(obj.data)
            tab_reach = dovetails.MIN_REACH if limits and props.baseplate_dovetails else 0.0
            if grid_size is None:
                if limits:
                    segments = print_bed.split_for_print_bed(context, obj, bounds, limits, tab_reach)
            else:
                # The unit mesh is already in its final profile, including
                # optional magnet pockets. Tiling translates it by exact pitch.
                for axis, cells in enumerate(grid_size):
                    lower, upper = bounds[axis]
                    bounds[axis] = (lower, upper + (cells - 1) * geometry.GRIDFINITY_PITCH)
                segments = print_bed.tile_for_print_bed(obj, grid_size, bounds, limits, tab_reach)
            if tab_reach and segments:
                clearance = props.dovetail_clearance / print_bed.METERS_TO_MM
                segments = dovetails.add_joints(context, segments, limits, clearance)
            if not segments:
                obj[print_bed.BASEPLATE_MM_EXPORT] = True
                return self.finalize_object(context, obj, name)
            self.publish_segments(context, obj, name, bounds, segments, print_bed.BASEPLATE_MM_EXPORT)
        except Exception as error:
            remove_mesh_object(obj)
            for _, _, mesh in segments:
                bpy.data.meshes.remove(mesh)
            if not isinstance(error, ValueError):
                raise
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}

        self.report_split("Baseplate", bounds, len(segments))
        return {'FINISHED'}

    def create_print_bed_baseplate(self, context, params):
        obj = self.generate_baseplate_unit(context, params)
        nx, ny = params['nx'], params['ny']
        return self.finalize_baseplate(context, obj, f"Gridfinity_Baseplate_{nx}x{ny}", (nx, ny))

    def generate_baseplate_unit(self, context, params):
        collection = context.collection

        bm_base = geometry.create_baseplate_unit_mesh()
        obj = create_object_from_bmesh("Gridfinity_Baseplate", bm_base, collection)

        if params['use_magnets']:
            bm_cutter = geometry.create_magnet_cutter()
            cutter_obj = create_object_from_bmesh("Magnet_Cutter", bm_cutter, collection)

            bool_mod = obj.modifiers.new(name="Gridfinity_Holes", type='BOOLEAN')
            bool_mod.operation = 'DIFFERENCE'
            bool_mod.object = cutter_obj
            bool_mod.solver = 'EXACT'

            try:
                context.view_layer.update()
                apply_modifiers_via_depsgraph(obj, context.evaluated_depsgraph_get())
            except Exception:
                remove_mesh_object(obj)
                raise
            finally:
                remove_mesh_object(cutter_obj)

        return obj


class GRIDFINITY_OT_create_lid(GridfinityBaseOperator):
    """Create a flush fitting lid for standard bins"""
    bl_idname = "gridfinity.create_lid"
    bl_label = "Create Gridfinity Lid"

    def execute(self, context):
        params = self.get_base_params(context)

        bm_lid = geometry.create_lid_mesh(
            params['nx'],
            params['ny'],
            params['lid_thickness'],
            params['bin_wall_thickness'],
            params['lid_tolerance']
        )

        if params['lid_add_profile']:
            bm_lid = geometry.apply_stacking_profile_to_lid(bm_lid)

        obj = create_object_from_bmesh("Gridfinity_Lid", bm_lid, context.collection)

        self.report({'INFO'}, "Gridfinity lid created.")

        final_name = f"Gridfinity_Lid_{params['nx']}x{params['ny']}_T{int(params['lid_thickness'])}"
        return self.finalize_object(context, obj, final_name)


class GRIDFINITY_OT_create_bin(GridfinityBaseOperator):
    """Create a hollow Gridfinity bin on top of the baseplate with inner bottom bevel"""
    bl_idname = "gridfinity.create_bin"
    bl_label = "Create Gridfinity Bin"

    def execute(self, context):
        params = self.get_base_params(context)

        bm_bin = self.generate_hollow_bin(params)
        if bm_bin is None:
            return {'CANCELLED'}

        obj = create_object_from_bmesh("Gridfinity_Bin", bm_bin, context.collection)

        final_name = f"Gridfinity_Box_{params['nx']}x{params['ny']}_H{int(params['height_mm'])}"
        return self.finalize_box(context, obj, final_name, params, hollow=True)


class GRIDFINITY_OT_create_solid_bin(GridfinityBaseOperator):
    """Create a solid Gridfinity bin with a 2mm top rim and inner bottom bevel"""
    bl_idname = "gridfinity.create_solid_bin"
    bl_label = "Create Solid Bin"

    def execute(self, context):
        params = self.get_base_params(context)

        bm_bin = geometry.create_solid_bin_mesh(
            params['nx'],
            params['ny'],
            params['height_mm'],
            params['thickness_mm'],
            params['bin_add_profile']
        )

        obj = create_object_from_bmesh("Gridfinity_Solid_Bin", bm_bin, context.collection)

        final_name = f"Gridfinity_Complete_SolidBox_{params['nx']}x{params['ny']}_H{int(params['height_mm'])}"
        return self.finalize_box(context, obj, final_name, params, hollow=False)


class GRIDFINITY_OT_create_baseplate(GridfinityBaseOperator):
    """Create a Gridfinity baseplate unit restricted to 4.75mm height"""
    bl_idname = "gridfinity.create_baseplate"
    bl_label = "Create Gridfinity Baseplate"

    def execute(self, context):
        params = self.get_base_params(context)
        return self.create_print_bed_baseplate(context, params)


class GRIDFINITY_OT_create_baseplate_with_bin(GridfinityBaseOperator):
    """Create a Gridfinity baseplate with a hollow bin on top"""
    bl_idname = "gridfinity.create_baseplate_with_bin"
    bl_label = "Baseplate + Hollow Bin"

    def execute(self, context):
        params = self.get_base_params(context)

        bm_bin = self.generate_hollow_bin(params)
        if bm_bin is None:
            return {'CANCELLED'}
        bin_obj = create_object_from_bmesh("Gridfinity_Bin", bm_bin, context.collection)
        final_name = f"Gridfinity_Complete_Box_{params['nx']}x{params['ny']}_H{int(params['height_mm'])}"
        return self.finalize_box(context, bin_obj, final_name, params, hollow=True, with_baseplate=True)


class GRIDFINITY_OT_create_baseplate_with_solid_bin(GridfinityBaseOperator):
    """Create a Gridfinity baseplate with a solid bin on top"""
    bl_idname = "gridfinity.create_baseplate_with_solid_bin"
    bl_label = "Baseplate + Solid Bin"

    def execute(self, context):
        params = self.get_base_params(context)

        bm_bin = geometry.create_solid_bin_mesh(
            params['nx'],
            params['ny'],
            params['height_mm'],
            params['thickness_mm'],
            params['bin_add_profile']
        )

        bin_obj = create_object_from_bmesh("Gridfinity_Solid_Bin", bm_bin, context.collection)

        final_name = f"Gridfinity_Complete_SolidBox_{params['nx']}x{params['ny']}_H{int(params['height_mm'])}"
        return self.finalize_box(context, bin_obj, final_name, params, hollow=False, with_baseplate=True)


class GRIDFINITY_OT_create_stacking_lip_array(GridfinityBaseOperator):
    """Generate grid array using Marching Squares neighbor logic"""
    bl_idname = "gridfinity.create_stacking_lip_array"
    bl_label = "Create Stacking Lip Array"

    def execute(self, context):
        params = self.get_base_params(context)
        nx = params['nx']
        ny = params['ny']
        name = f"Gridfinity_Lip_Array_{nx}x{ny}"

        try:
            obj = create_lip_grid_object(context, params, nx, ny, name)
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        return self.finalize_baseplate(context, obj, name)


class GRIDFINITY_OT_create_drawer_fitted_grid(GridfinityBaseOperator):
    """Creates a grid and cuts it to the exact drawer dimensions directly via depsgraph"""
    bl_idname = "gridfinity.create_drawer_fitted_grid"
    bl_label = "Create Fitted Drawer Grid"

    def execute(self, context):
        props = context.scene.gridfinity
        drawer_x = props.drawer_x
        drawer_y = props.drawer_y

        params = self.get_base_params(context)

        pitch_mm = geometry.GRIDFINITY_PITCH * 1000.0

        nx = int((drawer_x / pitch_mm) + 1)
        ny = int((drawer_y / pitch_mm) + 1)

        try:
            grid_obj = create_lip_grid_object(context, params, nx, ny, "Gridfinity_Drawer_Grid")
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        cutter_mesh = bpy.data.meshes.new("Drawer_Cutter_Mesh")
        cutter = bpy.data.objects.new("Drawer_Cutter_Temp", cutter_mesh)
        context.collection.objects.link(cutter)

        bm_cutter = bmesh.new()
        bmesh.ops.create_cube(bm_cutter, size=1.0)

        size_x = (drawer_x * 0.001) + 1.0
        size_y = (drawer_y * 0.001) + 1.0
        size_z = 1.0

        bmesh.ops.scale(bm_cutter, vec=(size_x, size_y, size_z), verts=bm_cutter.verts)

        loc_x = ((drawer_x * 0.001) - 1.0) / 2.0
        loc_y = ((drawer_y * 0.001) - 1.0) / 2.0
        bmesh.ops.translate(bm_cutter, vec=(loc_x, loc_y, 0.0), verts=bm_cutter.verts)

        bm_cutter.to_mesh(cutter_mesh)
        bm_cutter.free()

        bool_mod = grid_obj.modifiers.new(name="Drawer_Cut", type='BOOLEAN')
        bool_mod.operation = 'INTERSECT'
        bool_mod.object = cutter
        bool_mod.solver = 'EXACT'
        bool_mod.use_hole_tolerant = True

        try:
            context.view_layer.update()
            apply_modifiers_via_depsgraph(grid_obj, context.evaluated_depsgraph_get())
        except Exception:
            remove_mesh_object(grid_obj)
            raise
        finally:
            remove_mesh_object(cutter)

        final_name = f"Gridfinity_Drawer_Grid_{int(drawer_x)}x{int(drawer_y)}"
        return self.finalize_baseplate(context, grid_obj, final_name)
