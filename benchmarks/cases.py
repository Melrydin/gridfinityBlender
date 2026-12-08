"""Benchmark inputs for the public Blender operators."""

from dataclasses import dataclass, field
from itertools import product


@dataclass(frozen=True)
class Case:
    name: str
    operator: str
    settings: dict = field(default_factory=dict)
    setup: str | None = None
    hide_one: bool = False


BEDS = {
    "fits": (220, 220),
    "split-x": (90, 220),
    "split-y": (220, 60),
    "split-xy": (90, 60),
}
COMPARTMENTS = {"single": (1, 1), "columns": (3, 1), "rows": (1, 2), "grid": (2, 2)}
PLATE_FLAGS = ("use_magnets", "use_infill", "stackable_baseplate", "baseplate_dovetails")
TILED_FLAGS = ("use_magnets", "baseplate_dovetails")


def settings(size=(3, 2), bed=(220, 220), drawer=(120.5, 65.5), **overrides):
    x, y = size
    bed_x, bed_y = bed
    drawer_x, drawer_y = drawer
    defaults = dict(
        x=x,
        y=y,
        print_bed_x=bed_x,
        print_bed_y=bed_y,
        drawer_x=drawer_x,
        drawer_y=drawer_y,
        use_official_height=True,
        gridfinity_z=6,
        bin_height=25.0,
        bin_wall_thickness=1.2,
        divisions_x=1,
        divisions_y=1,
        bin_add_profile=False,
        use_scoop=False,
        bin_add_label_tab=False,
        label_text="",
        label_style="DEBOSSED",
        lid_thickness=2.0,
        lid_tolerance=0.15,
        lid_add_profile=False,
        use_magnets=False,
        use_infill=False,
        stackable_baseplate=False,
        baseplate_dovetails=False,
        split_to_fit_print_bed=True,
        dovetail_clearance=0.20,
    )
    return defaults | overrides


def flags(values, keys):
    return dict(zip(keys, values, strict=True))


def flag_name(values, names):
    return "-".join(name for value, name in zip(values, names, strict=True) if value) or "plain"


def lids():
    for profile, (name, thickness, wall, tolerance) in product(
        (False, True),
        (("thin", 1.0, 0.4, 0.10), ("default", 2.0, 1.2, 0.15), ("thick", 4.0, 2.5, 0.30)),
    ):
        yield Case(
            f"lid/{name}/profile-{int(profile)}",
            "create_lid",
            settings(
                lid_add_profile=profile,
                lid_thickness=thickness,
                bin_wall_thickness=wall,
                lid_tolerance=tolerance,
            ),
        )


def box_matrix():
    for bed_name, bed in BEDS.items():
        for profile in (False, True):
            solid = settings(bed=bed, bin_add_profile=profile)
            yield Case(f"solid/{bed_name}/profile-{int(profile)}", "create_solid_bin", solid)
            for options in product((False, True), repeat=len(TILED_FLAGS)):
                plate = flag_name(options, ("magnets", "joints"))
                yield Case(
                    f"combined-solid/{bed_name}/profile-{int(profile)}/{plate}",
                    "create_baseplate_with_solid_bin",
                    solid | flags(options, TILED_FLAGS),
                )
        for (layout, (columns, rows)), profile, scoop in product(COMPARTMENTS.items(), (False, True), (False, True)):
            labels = (
                ("off", "tab", "embossed", "debossed")
                if layout == "single"
                else (
                    "off",
                    "tab",
                    "embossed",
                    "debossed",
                    "override",
                )
            )
            for label in labels:
                hollow = settings(
                    bed=bed,
                    divisions_x=columns,
                    divisions_y=rows,
                    bin_add_profile=profile,
                    use_scoop=scoop,
                    bin_add_label_tab=label != "off",
                    label_text="A" if label in ("embossed", "debossed") else "",
                    label_style="EMBOSSED" if label == "embossed" else "DEBOSSED",
                )
                if label == "override":
                    hollow |= dict(label_column=columns, label_row=rows, compartment_label_text="B")
                name = f"{bed_name}/{layout}/profile-{int(profile)}-scoop-{int(scoop)}/{label}"
                yield Case(f"hollow/{name}", "create_bin", hollow)
                for options in product((False, True), repeat=len(TILED_FLAGS)):
                    plate = flag_name(options, ("magnets", "joints"))
                    yield Case(
                        f"combined-hollow/{name}/{plate}",
                        "create_baseplate_with_bin",
                        hollow | flags(options, TILED_FLAGS),
                    )


def plate_matrix():
    for name, operator in (
        ("baseplate", "create_baseplate"),
        ("lip", "create_stacking_lip_array"),
        ("drawer", "create_drawer_fitted_grid"),
    ):
        keys = TILED_FLAGS if name == "baseplate" else PLATE_FLAGS
        names = ("magnets", "joints") if name == "baseplate" else ("magnets", "infill", "stackable", "joints")
        for (bed_name, bed), values in product(BEDS.items(), product((False, True), repeat=len(keys))):
            yield Case(
                f"{name}/{bed_name}/{flag_name(values, names)}", operator, settings(bed=bed, **flags(values, keys))
            )


def dimension_cases():
    for component, operator in (("hollow", "create_bin"), ("solid", "create_solid_bin")):
        for index, (units, height, wall, clearance) in enumerate(
            (
                (1, 7.0, 0.4, 0.05),
                (None, 42.5, 1.2, 0.20),
                (12, 84.0, 2.5, 0.50),
            )
        ):
            yield Case(
                f"{component}/dimensions-{index + 1}",
                operator,
                settings(
                    size=(1, 1),
                    bed=(25, 30),
                    use_official_height=units is not None,
                    gridfinity_z=units or 6,
                    bin_height=height,
                    bin_wall_thickness=wall,
                    dovetail_clearance=clearance,
                ),
            )
    for (size, bed), (magnets, joints) in product(
        (((8, 8), (90, 90)), ((20, 20), (220, 220))), product((False, True), repeat=2)
    ):
        name = flag_name((magnets, joints), ("magnets", "joints"))
        yield Case(
            f"baseplate/{size[0]}x{size[1]}/{name}",
            "create_baseplate",
            settings(
                size=size,
                bed=bed,
                use_magnets=magnets,
                baseplate_dovetails=joints,
            ),
        )
    for joints in (False, True):
        joint_mode = "joints" if joints else "no-joints"
        yield Case(
            f"lip/8x8/filled-stackable-magnets/{joint_mode}",
            "create_stacking_lip_array",
            settings(
                size=(8, 8),
                bed=(90, 90),
                use_magnets=True,
                use_infill=True,
                stackable_baseplate=True,
                baseplate_dovetails=joints,
            ),
        )
    yield Case(
        "hollow/oversized-split-disabled",
        "create_bin",
        settings(
            size=(4, 4),
            bed=(45, 45),
            split_to_fit_print_bed=False,
        ),
    )
    for style in ("EMBOSSED", "DEBOSSED"):
        yield Case(
            f"hollow/long-label-with-override/{style.lower()}",
            "create_bin",
            settings(
                divisions_x=2,
                divisions_y=2,
                bin_add_label_tab=True,
                label_style=style,
                label_text="Spare hardware",
                label_column=2,
                label_row=2,
                compartment_label_text="M3 socket-head screws",
            ),
        )


def exports():
    return (
        Case("export/baseplate", "batch_export", settings(bed=(90, 60)), setup="create_baseplate"),
        Case("export/split-hollow", "batch_export", settings(bed=(90, 60)), setup="create_bin"),
        Case("export/split-solid", "batch_export", settings(bed=(90, 60)), setup="create_solid_bin"),
        Case("export/combined", "batch_export", settings(bed=(90, 60)), setup="create_baseplate_with_bin"),
        Case("export/hidden-part", "batch_export", settings(bed=(90, 60)), setup="create_baseplate", hide_one=True),
    )


def extended_exports():
    for name, setup in (
        ("lid", "create_lid"),
        ("whole-box", "create_bin"),
        ("lip", "create_stacking_lip_array"),
        ("drawer", "create_drawer_fitted_grid"),
        ("combined-solid", "create_baseplate_with_solid_bin"),
    ):
        bed = BEDS["fits"] if name in ("lid", "whole-box") else BEDS["split-xy"]
        yield Case(f"export/{name}", "batch_export", settings(bed=bed), setup=setup)


def representative_cases():
    return (
        Case("reference/simple-box", "create_bin", settings(size=(2, 2))),
        Case("reference/16-box-parts", "create_bin", settings(size=(4, 4), bed=(45, 45))),
        Case(
            "reference/large-box-with-scoops",
            "create_bin",
            settings(
                size=(6, 6),
                bed=(130, 130),
                divisions_x=3,
                divisions_y=3,
                use_scoop=True,
                bin_add_profile=True,
                bin_add_label_tab=True,
                label_text="A",
            ),
        ),
        Case("reference/lid-stacking", "create_lid", settings(lid_add_profile=True)),
        Case("reference/solid-split", "create_solid_bin", settings(bed=(90, 60))),
        Case(
            "reference/baseplate-magnetic",
            "create_baseplate",
            settings(
                size=(4, 4),
                bed=(90, 90),
                use_magnets=True,
                baseplate_dovetails=True,
            ),
        ),
        Case("reference/combined-hollow", "create_baseplate_with_bin", settings(bed=(90, 60), use_scoop=True)),
        Case(
            "reference/combined-solid",
            "create_baseplate_with_solid_bin",
            settings(
                bed=(90, 60),
                bin_add_profile=True,
                baseplate_dovetails=True,
            ),
        ),
        Case(
            "reference/lip-stacked",
            "create_stacking_lip_array",
            settings(
                bed=(90, 60),
                stackable_baseplate=True,
                baseplate_dovetails=True,
            ),
        ),
        Case(
            "reference/drawer-filled",
            "create_drawer_fitted_grid",
            settings(
                bed=(90, 60),
                use_infill=True,
                use_magnets=True,
                baseplate_dovetails=True,
            ),
        ),
        *exports(),
    )


def cases(suite):
    if suite == "smoke":
        return representative_cases()
    return (*representative_cases(), *lids(), *box_matrix(), *plate_matrix(), *dimension_cases(), *extended_exports())
