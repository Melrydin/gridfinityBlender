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

classes = (
    properties.GridfinityProperties,
    operators.GRIDFINITY_OT_create_baseplate,
    operators.GRIDFINITY_OT_create_bin,
    operators.GRIDFINITY_OT_create_solid_bin,
    operators.GRIDFINITY_OT_create_baseplate_with_bin,
    operators.GRIDFINITY_OT_create_baseplate_with_solid_bin,
    operators.GRIDFINITY_OT_create_stacking_lip_array,
    operators.GRIDFINITY_OT_create_drawer_fitted_grid,
    operators.GRIDFINITY_OT_create_lid,
    exporter.GRIDFINITY_OT_batch_export,
    ui.VIEW3D_PT_gridfinity_panel,
    ui.VIEW3D_PT_gridfinity_grid_settings,
    ui.VIEW3D_PT_gridfinity_complete,
    ui.VIEW3D_PT_gridfinity_drawer,
    ui.VIEW3D_PT_gridfinity_lid,
    ui.VIEW3D_PT_gridfinity_components,
    ui.VIEW3D_PT_gridfinity_export,
)

_register_classes, _unregister_classes = bpy.utils.register_classes_factory(classes)


def register():
    _register_classes()
    bpy.types.Scene.gridfinity = bpy.props.PointerProperty(type=properties.GridfinityProperties)


def unregister():
    del bpy.types.Scene.gridfinity
    _unregister_classes()
