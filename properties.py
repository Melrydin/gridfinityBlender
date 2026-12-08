import bpy


def _label_key(props):
    return f"{props.label_column}_{props.label_row}"


def _get_compartment_label(props):
    return props.get("compartment_labels", {}).get(_label_key(props), "")


def _set_compartment_label(props, text):
    labels = dict(props.get("compartment_labels", {}).items())
    key = _label_key(props)
    if text:
        labels[key] = text
    else:
        labels.pop(key, None)
    props["compartment_labels"] = labels


class GridfinityProperties(bpy.types.PropertyGroup):
    x: bpy.props.IntProperty(
        name="X Units",
        description="Number of units in X direction",
        default=2,
        min=1,
        max=50
    )
    y: bpy.props.IntProperty(
        name="Y Units",
        description="Number of units in Y direction",
        default=2,
        min=1,
        max=50
    )
    split_to_fit_print_bed: bpy.props.BoolProperty(
        name="Split to Fit Print Bed",
        description="Split oversized boxes and baseplates into parts that fit the print bed",
        default=True,
    )
    print_bed_x: bpy.props.FloatProperty(
        name="Print Bed X",
        description="Usable print bed width in millimeters",
        default=220.0,
        min=0.01,
        precision=2
    )
    print_bed_y: bpy.props.FloatProperty(
        name="Print Bed Y",
        description="Usable print bed depth in millimeters",
        default=220.0,
        min=0.01,
        precision=2
    )
    baseplate_dovetails: bpy.props.BoolProperty(
        name="Baseplate Dovetail Joints",
        description="Join adjacent baseplate parts on their internal split edges",
        default=False,
    )
    dovetail_clearance: bpy.props.FloatProperty(
        name="Dovetail Clearance (mm)",
        description="Gap per mating face for split boxes and baseplate dovetails",
        default=0.20,
        min=0.05,
        max=0.50,
        precision=2,
    )
    bin_height: bpy.props.FloatProperty(
        name="Bin Height mm",
        description="Total height of the bin in millimeters",
        default=25.0,
        min=1.0
    )
    bin_wall_thickness: bpy.props.FloatProperty(
        name="Wall Thickness mm",
        description="Thickness of the bin walls in millimeters",
        default=1.2,
        min=0.4,
        max=2.5
    )
    divisions_x: bpy.props.IntProperty(
        name="Compartments X",
        description="Number of compartments across the width of a hollow bin",
        default=1,
        min=1,
        max=50
    )
    divisions_y: bpy.props.IntProperty(
        name="Compartments Y",
        description="Number of compartments across the depth of a hollow bin",
        default=1,
        min=1,
        max=50
    )
    drawer_x: bpy.props.FloatProperty(
        name="Drawer X mm",
        description="Maximum X dimension of the drawer",
        default=250.0,
        min=42.0
    )
    drawer_y: bpy.props.FloatProperty(
        name="Drawer Y mm",
        description="Maximum Y dimension of the drawer",
        default=250.0,
        min=42.0
    )
    export_path: bpy.props.StringProperty(
        name="Export Path",
        description="Directory to export the STL files",
        subtype='DIR_PATH',
        default="//"
    )
    use_magnets: bpy.props.BoolProperty(
        name="Include Magnets",
        description="Add magnetic baseplates to the bottom",
        default=False
    )
    use_infill: bpy.props.BoolProperty(
        name="Solid Infill",
        description="Fill the grooves and junction holes between neighboring cells (flat T and filled X)",
        default=False
    )
    lid_thickness: bpy.props.FloatProperty(
        name="Lid Thickness",
        default=2.0
    )
    lid_tolerance: bpy.props.FloatProperty(
        name="Fit Tolerance",
        default=0.15
    )
    lid_add_profile: bpy.props.BoolProperty(
    name="Add Stacking Profile",
    description="Add a top profile for stacking bins on the lid",
    default=False
    )
    bin_add_profile: bpy.props.BoolProperty(
    name="Add Stacking Profile",
    description="Add the top profile for stacking bins",
    default=False
    )
    use_official_height: bpy.props.BoolProperty(
    name="Use Official Units",
    description="Use official Gridfinity Z units instead of absolute millimeters",
    default=True
    )
    gridfinity_z: bpy.props.IntProperty(
        name="Gridfinity Z Units",
        description="Height in 7mm Gridfinity standard units",
        default=6,
        min=1
    )
    stackable_baseplate: bpy.props.BoolProperty(
    name="Stackable Baseplate",
    description="Add a Gridfinity foot underside that seats into a socketed grid below",
    default=False
    )
    use_scoop: bpy.props.BoolProperty(
        name="Finger Scoop",
        description="Add a rear ramp from the middle of each compartment to slide out small parts",
        default=False
    )
    bin_add_label_tab: bpy.props.BoolProperty(
        name="Add Label Tab",
        description="Add a level label tab across the full width of each compartment",
        default=False
    )
    label_text: bpy.props.StringProperty(
        name="Label Text",
        description="Text to engrave or emboss on the tab",
        default=""
    )
    label_column: bpy.props.IntProperty(
        name="Column",
        description="Compartment column counted from left to right",
        min=1, max=50,
        get=lambda props: min(props.get("label_column_index", 1), props.divisions_x),
        set=lambda props, value: props.__setitem__("label_column_index", min(value, props.divisions_x)),
    )
    label_row: bpy.props.IntProperty(
        name="Row",
        description="Compartment row counted from front to back",
        min=1, max=50,
        get=lambda props: min(props.get("label_row_index", 1), props.divisions_y),
        set=lambda props, value: props.__setitem__("label_row_index", min(value, props.divisions_y)),
    )
    compartment_label_text: bpy.props.StringProperty(
        name="Compartment Text",
        description="Text for the selected compartment. Leave empty to use the default text",
        get=_get_compartment_label,
        set=_set_compartment_label,
    )
    label_style: bpy.props.EnumProperty(
        name="Label Style",
        description="Choose between raised or engraved text",
        items=[
            ('EMBOSSED', "Embossed", "Raised text"),
            ('DEBOSSED', "Debossed", "Engraved text")
        ],
        default='DEBOSSED'
    )
