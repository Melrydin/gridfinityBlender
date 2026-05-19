import bpy


class GRIDFINITY_PT_base:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Gridfinity'

    @classmethod
    def poll(cls, context):
        return hasattr(context.scene, "gridfinity")


class VIEW3D_PT_gridfinity_panel(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Gridfinity Generator"
    bl_idname = "VIEW3D_PT_gridfinity"

    def draw(self, context):
        layout = self.layout
        layout.label(text="Create Gridfinity parts and exports", icon='PACKAGE')


class VIEW3D_PT_gridfinity_grid_settings(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Grid Settings"
    bl_idname = "VIEW3D_PT_gridfinity_grid_settings"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        props = context.scene.gridfinity

        layout.use_property_split = True
        layout.use_property_decorate = False

        col = layout.column(align=True)

        col.prop(props, "x", text="Width X")
        col.prop(props, "y", text="Depth Y")

        col.separator(factor=0.5)

        col.prop(props, "use_magnets", text="Add Magnet Holders")
        col.prop(props, "use_infill", text="Solid Baseplate Infill")
        col.prop(props, "stackable_baseplate", text="Stackable Baseplate")


class VIEW3D_PT_gridfinity_complete(GRIDFINITY_PT_base, bpy.types.Panel):
    bl_label = "Complete Gridfinity"
    bl_idname = "VIEW3D_PT_gridfinity_complete"
    bl_parent_id = "VIEW3D_PT_gridfinity"
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        props = context.scene.gridfinity

        layout.use_property_split = True
        layout.use_property_decorate = False

        col = layout.column(align=True)

        col.prop(props, "use_official_height", text="Use Official 7mm Units")

        if props.use_official_height:
            col.prop(props, "gridfinity_z", text="Z Units")
        else:
            col.prop(props, "bin_height", text="Bin Height mm")

        col.separator(factor=0.5)

        col.prop(props, "bin_wall_thickness", text="Wall Thickness mm")
        col.prop(props, "bin_add_profile", text="Add Stacking Profile")
        col.prop(props, "bin_add_label_tab", text="Add Label Tab")

        if props.bin_add_label_tab:
            label_box = layout.box()
            label_box.label(text="Label Tab", icon='FONT_DATA')
            label_box.prop(props, "label_text", text="Tab Text")
            label_box.prop(props, "label_style", text="Text Style")

        layout.separator(factor=0.5)

        col = layout.column(align=True)
        col.operator(
            "gridfinity.create_baseplate_with_bin",
            text="Baseplate + Hollow Bin",
            icon='PACKAGE'
        )
        col.operator(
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
        props = context.scene.gridfinity

        layout.use_property_split = True
        layout.use_property_decorate = False

        col = layout.column(align=True)
        col.prop(props, "drawer_x", text="Max Drawer Width X")
        col.prop(props, "drawer_y", text="Max Drawer Depth Y")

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
        props = context.scene.gridfinity

        layout.use_property_split = True
        layout.use_property_decorate = False

        col = layout.column(align=True)
        col.prop(props, "lid_thickness", text="Lid Thickness mm")
        col.prop(props, "lid_tolerance", text="Tolerance mm")
        col.prop(props, "lid_add_profile", text="Add Stacking Profile")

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

        col = layout.column(align=True)
        col.operator(
            "gridfinity.create_baseplate",
            text="Baseplate Only",
            icon='MESH_GRID'
        )
        col.operator(
            "gridfinity.create_stacking_lip_array",
            text="Stacking Lip Array",
            icon='MOD_ARRAY'
        )
        col.operator(
            "gridfinity.create_bin",
            text="Hollow Bin Only",
            icon='PACKAGE'
        )
        col.operator(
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
        props = context.scene.gridfinity

        layout.use_property_split = True
        layout.use_property_decorate = False

        layout.prop(props, "export_path", text="Folder")

        layout.separator(factor=0.5)

        layout.operator(
            "gridfinity.batch_export",
            text="Batch Export STL",
            icon='EXPORT'
        )
