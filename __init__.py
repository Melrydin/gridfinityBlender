bl_info = {
    "name": "Gridfinity Generator",
    "author": "Melrydin",
    "version": (0, 3, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > Gridfinity",
    "description": "Generates customizable Gridfinity storage solutions",
    "category": "Object",
    "license": "GPL-3.0-or-later",
}

import bpy

from . import properties
from . import operators
from . import ui
from . import exporter

def register():
    # properties
    bpy.utils.register_class(properties.GridfinityProperties)
    bpy.types.Scene.gridfinity = bpy.props.PointerProperty(type=properties.GridfinityProperties)

    # operators
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_baseplate)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_bin)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_solid_bin)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_baseplate_with_bin)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_baseplate_with_solid_bin)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_stacking_lip_array)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_drawer_fitted_grid)
    bpy.utils.register_class(operators.GRIDFINITY_OT_create_lid)

    # exporter
    bpy.utils.register_class(exporter.GRIDFINITY_OT_batch_export)

    # ui
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_panel)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_grid_settings)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_complete)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_drawer)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_lid)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_components)
    bpy.utils.register_class(ui.VIEW3D_PT_gridfinity_export)

def unregister():
    # properties
    del bpy.types.Scene.gridfinity
    bpy.utils.unregister_class(properties.GridfinityProperties)

    # operators
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_baseplate)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_bin)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_solid_bin)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_baseplate_with_bin)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_baseplate_with_solid_bin)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_stacking_lip_array)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_drawer_fitted_grid)
    bpy.utils.unregister_class(operators.GRIDFINITY_OT_create_lid)

    # exporter
    bpy.utils.unregister_class(exporter.GRIDFINITY_OT_batch_export)

    # ui
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_panel)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_grid_settings)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_complete)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_drawer)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_lid)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_components)
    bpy.utils.unregister_class(ui.VIEW3D_PT_gridfinity_export)
