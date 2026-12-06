import bpy


def setup_ui_layout(layout):
    layout.use_property_split = True
    layout.use_property_decorate = False


class GRIDFINITY_PT_base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Gridfinity'

    @classmethod
    def poll(cls, context):
        return hasattr(context.scene, "gridfinity")

    def draw_header(self, context):
        pass

    def draw(self, context):
        pass


class VIEW3D_PT_gridfinity_panel(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Gridfinity Generator"
    bl_idname = "VIEW3D_PT_gridfinity"

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        layout.label(text="Create Gridfinity parts and exports", icon='PACKAGE')


class VIEW3D_PT_gridfinity_grid_settings(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Grid Settings"
    bl_idname = "VIEW3D_PT_gridfinity_grid_settings"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        props = context.scene.gridfinity

        column = layout.column(align=True)

        column.prop(props, "x", text="Width X")
        column.prop(props, "y", text="Depth Y")

        column.separator(factor=0.5)

        column.prop(props, "split_to_fit_print_bed")
        split_settings = column.column(align=True)
        split_settings.active = props.split_to_fit_print_bed
        split_settings.prop(props, "print_bed_x", text="Print Bed X (mm)")
        split_settings.prop(props, "print_bed_y", text="Print Bed Y (mm)")
        split_settings.prop(props, "baseplate_dovetails")
        split_settings.prop(props, "dovetail_clearance", slider=True)

        column.separator(factor=0.5)

        column.prop(props, "use_magnets", text="Add Magnet Holders")
        column.prop(props, "use_infill", text="Solid Baseplate Infill")
        column.prop(props, "stackable_baseplate", text="Stackable Baseplate")


class VIEW3D_PT_gridfinity_complete(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Complete Gridfinity"
    bl_idname = "VIEW3D_PT_gridfinity_complete"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        props = context.scene.gridfinity

        column = layout.column(align=True)

        column.prop(props, "use_official_height", text="Use Official 7mm Units")

        if props.use_official_height:
            column.prop(props, "gridfinity_z", text="Z Units")
        else:
            column.prop(props, "bin_height", text="Bin Height mm")

        column.separator(factor=0.5)

        column.prop(props, "bin_wall_thickness", text="Wall Thickness mm")
        column.prop(props, "divisions_x")
        column.prop(props, "divisions_y")
        column.prop(props, "bin_add_profile", text="Add Stacking Profile")
        column.prop(props, "use_scoop")
        column.prop(props, "bin_add_label_tab", text="Add Label Tab")

        if props.bin_add_label_tab:
            label_box = layout.box()
            label_box.label(text="Label Tab", icon='FONT_DATA')
            divided = (props.divisions_x, props.divisions_y) != (1, 1)
            label_box.prop(props, "label_text", text="Default Text" if divided else "Tab Text")
            if divided:
                coordinates = label_box.row(align=True)
                coordinates.prop(props, "label_column")
                coordinates.prop(props, "label_row")
                label_box.prop(props, "compartment_label_text")
            label_box.prop(props, "label_style", text="Text Style")

        layout.separator(factor=0.5)

        column = layout.column(align=True)
        column.operator(
            "gridfinity.create_baseplate_with_bin",
            text="Baseplate + Hollow Bin",
            icon='PACKAGE'
        )
        column.operator(
            "gridfinity.create_baseplate_with_solid_bin",
            text="Baseplate + Solid Bin",
            icon='CUBE'
        )


class VIEW3D_PT_gridfinity_drawer(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Drawer Fit Mode"
    bl_idname = "VIEW3D_PT_gridfinity_drawer"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        props = context.scene.gridfinity

        column = layout.column(align=True)
        column.prop(props, "drawer_x", text="Max Drawer Width X")
        column.prop(props, "drawer_y", text="Max Drawer Depth Y")

        layout.separator(factor=0.5)

        layout.operator(
            "gridfinity.create_drawer_fitted_grid",
            text="Generate Fitted Grid",
            icon='VIEW_ORTHO'
        )


class VIEW3D_PT_gridfinity_lid(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Lid Generator"
    bl_idname = "VIEW3D_PT_gridfinity_lid"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 3
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        props = context.scene.gridfinity

        column = layout.column(align=True)
        column.prop(props, "lid_thickness", text="Lid Thickness mm")
        column.prop(props, "lid_tolerance", text="Tolerance mm")
        column.prop(props, "lid_add_profile", text="Add Stacking Profile")

        layout.separator(factor=0.5)

        layout.operator(
            "gridfinity.create_lid",
            text="Create Fitted Lid",
            icon='MESH_PLANE'
        )


class VIEW3D_PT_gridfinity_components(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Standalone Components"
    bl_idname = "VIEW3D_PT_gridfinity_components"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 4
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)

        column = layout.column(align=True)
        column.operator(
            "gridfinity.create_baseplate",
            text="Baseplate Only",
            icon='MESH_GRID'
        )
        column.operator(
            "gridfinity.create_stacking_lip_array",
            text="Stacking Lip Array",
            icon='MOD_ARRAY'
        )
        column.operator(
            "gridfinity.create_bin",
            text="Hollow Bin Only",
            icon='PACKAGE'
        )
        column.operator(
            "gridfinity.create_solid_bin",
            text="Solid Bin Only",
            icon='CUBE'
        )


class VIEW3D_PT_gridfinity_export(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Export Utilities"
    bl_idname = "VIEW3D_PT_gridfinity_export"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 5
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        setup_ui_layout(layout)
        props = context.scene.gridfinity

        layout.prop(props, "export_path", text="Folder")

        layout.separator(factor=0.5)

        layout.operator(
            "gridfinity.batch_export",
            text="Batch Export STL",
            icon='EXPORT'
        )
