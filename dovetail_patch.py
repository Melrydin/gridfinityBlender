"""Cut a small window out of a segment so Booleans see hundreds of triangles instead of tens of thousands."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import wraps

import bmesh
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from .print_bed import validate_printable

logger = logging.getLogger(__name__)

CAP_TOLERANCE = 0.0000005
SNAP_DISTANCE = 0.0000001
WELD_DISTANCE = 0.000001
WALL_CLEARANCE = 0.0001
SLIVER_HEIGHT = 2e-6

# X and Y interval of a box that is unbounded in Z.
Region = tuple[tuple[float, float], tuple[float, float]]


@dataclass
class Window:
    mesh: bpy.types.Mesh
    volume: float
    remainder: bmesh.types.BMesh
    origins: dict[bmesh.types.BMVert, int]
    untouched: np.ndarray
    region: Region

    def release(self) -> None:
        self.remainder.free()
        bpy.data.meshes.remove(self.mesh)


@dataclass
class Surface:
    """Triangle soup of a segment with the XY extent of every triangle, so a window query is a mask."""

    vertices: np.ndarray
    triangles: np.ndarray
    low: np.ndarray
    high: np.ndarray


def _extents(vertices: np.ndarray, triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    corners = vertices[triangles][:, :, :2]
    return corners.min(axis=1), corners.max(axis=1)


def make_surface(vertices: np.ndarray, triangles: np.ndarray) -> Surface:
    return Surface(vertices, triangles, *_extents(vertices, triangles))


def read_surface(mesh: bpy.types.Mesh) -> Surface:
    """Beauty triangulation like the Boolean post-processing; ear clipping leaves slivers on large faces."""
    bm = bmesh.new()
    flat = bpy.data.meshes.new("Dovetail Triangles")
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 3])
        bm.to_mesh(flat)
        vertices = np.empty(3 * len(flat.vertices), np.float32)
        flat.vertices.foreach_get("co", vertices)
        flat.calc_loop_triangles()
        triangles = np.empty(3 * len(flat.loop_triangles), np.int32)
        flat.loop_triangles.foreach_get("vertices", triangles)
    finally:
        bm.free()
        bpy.data.meshes.remove(flat)
    return make_surface(vertices.reshape(-1, 3), triangles.reshape(-1, 3))


def fill_mesh(mesh: bpy.types.Mesh, vertices: np.ndarray, triangles: np.ndarray) -> None:
    # from_pydata flattens shading on every call, which dominates for the many small meshes of a joint.
    count = len(triangles)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", np.ascontiguousarray(vertices, np.float32).ravel())
    mesh.loops.add(3 * count)
    mesh.loops.foreach_set("vertex_index", np.ascontiguousarray(triangles, np.int32).ravel())
    mesh.polygons.add(count)
    mesh.polygons.foreach_set("loop_start", np.arange(0, 3 * count, 3, dtype=np.int32))
    mesh.update(calc_edges=True)


def polygon_tree(mesh: bpy.types.Mesh) -> BVHTree:
    """Ray-cast tree over the original polygons, so joint probing sees the same surface as the full-mesh cut."""
    vertices = np.empty(3 * len(mesh.vertices), np.float32)
    mesh.vertices.foreach_get("co", vertices)
    corners = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    starts = np.empty(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    polygons = np.split(corners, starts[1:])
    return BVHTree.FromPolygons(vertices.reshape(-1, 3).tolist(), [polygon.tolist() for polygon in polygons])


def build_mesh(surface: Surface) -> bpy.types.Mesh:
    """Drop vertices that no triangle uses, since loose vertices would fail the printable check."""
    used, inverse = np.unique(surface.triangles, return_inverse=True)
    mesh = bpy.data.meshes.new("Dovetail Segment")
    fill_mesh(mesh, surface.vertices[used], inverse.reshape(-1, 3))
    # Since Blender 4.1 a missing sharp_face attribute means smooth shading.
    flat = mesh.attributes.new("sharp_face", "BOOLEAN", "FACE")
    flat.data.foreach_set("value", np.ones(len(mesh.polygons), np.bool_))
    return mesh


def _inside(coordinates: Sequence[float], region: Region) -> bool:
    return all(
        lower - CAP_TOLERANCE <= coordinates[axis] <= upper + CAP_TOLERANCE
        for axis, (lower, upper) in enumerate(region)
    )


def _bisect_walls(bm: bmesh.types.BMesh, region: Region) -> None:
    for axis, bounds in enumerate(region):
        normal = [0.0, 0.0, 0.0]
        normal[axis] = 1.0
        for coordinate in bounds:
            origin = [0.0, 0.0, 0.0]
            origin[axis] = coordinate
            bmesh.ops.bisect_plane(
                bm, geom=[*bm.verts, *bm.edges, *bm.faces], dist=SNAP_DISTANCE, plane_co=origin, plane_no=normal
            )


def _is_outer_cut(edge: bmesh.types.BMEdge, region: Region) -> bool:
    start, end = edge.verts
    for axis, bounds in enumerate(region):
        if any(_on_wall(start, axis, coordinate) and _on_wall(end, axis, coordinate) for coordinate in bounds):
            other = 1 - axis
            middle = (start.co[other] + end.co[other]) / 2
            return not region[other][0] - CAP_TOLERANCE <= middle <= region[other][1] + CAP_TOLERANCE
    return False


def _weld_cuts(bm: bmesh.types.BMesh, region: Region) -> None:
    """Merge cut vertices that landed on top of each other when a bisect crossed collinear edges."""
    walls = [(axis, coordinate) for axis, bounds in enumerate(region) for coordinate in bounds]
    cut = [vertex for vertex in bm.verts if any(_on_wall(vertex, axis, coordinate) for axis, coordinate in walls)]
    bmesh.ops.remove_doubles(bm, verts=cut, dist=WELD_DISTANCE)


def _dissolve_outer_cuts(bm: bmesh.types.BMesh, region: Region) -> None:
    """Undo cuts outside the box, because the neighbors of those faces are not part of the window."""
    cuts = [edge for edge in bm.edges if edge.is_manifold and _is_outer_cut(edge, region)]
    bmesh.ops.dissolve_edges(bm, edges=cuts, use_verts=True, use_face_split=False)


def _on_wall(vertex: bmesh.types.BMVert, axis: int, coordinate: float) -> bool:
    return abs(vertex.co[axis] - coordinate) <= CAP_TOLERANCE


def _join_corner_lines(piece: bmesh.types.BMesh, region: Region) -> None:
    """Pair surface crossings along each vertical box edge into the edges where two caps meet."""
    for x in region[0]:
        for y in region[1]:
            crossings = sorted(
                (v for v in piece.verts if v.is_boundary and _on_wall(v, 0, x) and _on_wall(v, 1, y)),
                key=lambda vertex: vertex.co.z,
            )
            if len(crossings) % 2:
                raise ValueError("A dovetail window has an unpaired surface crossing.")
            for lower, upper in zip(crossings[::2], crossings[1::2], strict=True):
                piece.edges.new((lower, upper))


def _cap_walls(piece: bmesh.types.BMesh, region: Region) -> None:
    _join_corner_lines(piece, region)
    loops = []
    for axis, bounds in enumerate(region):
        for coordinate in bounds:
            loops.append(
                [
                    edge
                    for edge in piece.edges
                    if (edge.is_boundary or edge.is_wire)
                    and all(_on_wall(vertex, axis, coordinate) for vertex in edge.verts)
                ]
            )
    for edges in filter(None, loops):
        try:
            bmesh.ops.triangle_fill(piece, edges=edges, use_beauty=True)
        except RuntimeError as error:
            raise ValueError("A dovetail window could not be closed.") from error
    bmesh.ops.recalc_face_normals(piece, faces=piece.faces[:])


def _clear_walls(region: Region, coordinates: np.ndarray) -> Region:
    """Push each wall outward until no vertex lies near it, so no genuine face can be coplanar with a wall."""
    cleared = []
    for axis, (lower, upper) in enumerate(region):
        values = coordinates[:, axis]
        while np.any(np.abs(values - lower) < WALL_CLEARANCE):
            lower -= 2 * WALL_CLEARANCE
        while np.any(np.abs(values - upper) < WALL_CLEARANCE):
            upper += 2 * WALL_CLEARANCE
        cleared.append((lower, upper))
    return tuple(cleared)


def _local_bmesh(
    surface: Surface,
    region: Region,
    scratch: bpy.types.Mesh,
) -> tuple[bmesh.types.BMesh, dict, np.ndarray, Region]:
    slack = 4 * WALL_CLEARANCE
    lower = np.array([bounds[0] for bounds in region]) - slack
    upper = np.array([bounds[1] for bounds in region]) + slack
    touching = np.all((surface.high >= lower) & (surface.low <= upper), axis=1)
    sources, inverse = np.unique(surface.triangles[touching], return_inverse=True)
    region = _clear_walls(region, surface.vertices[sources])
    scratch.clear_geometry()
    fill_mesh(scratch, surface.vertices[sources], inverse.reshape(-1, 3))
    bm = bmesh.new()
    bm.from_mesh(scratch)
    # Bisecting interpolates custom data, so a dictionary is the only reliable way to tell new vertices from old.
    return bm, dict(zip(bm.verts, sources.tolist(), strict=True)), ~touching, region


def _split_faces(bm: bmesh.types.BMesh, indices: list) -> bmesh.types.BMesh:
    """Move the faces at the given positions into a new BMesh."""
    bm.faces.ensure_lookup_table()
    chosen = set(indices)
    piece = bm.copy()
    piece.faces.ensure_lookup_table()
    bmesh.ops.delete(
        piece, geom=[face for position, face in enumerate(piece.faces) if position not in chosen], context="FACES"
    )
    bmesh.ops.delete(bm, geom=[bm.faces[index] for index in indices], context="FACES")
    return piece


def as_value_error(function: Callable) -> Callable:
    """Turn bmesh RuntimeErrors into the ValueError that the joint search handles; other errors are bugs."""

    @wraps(function)
    def wrapper(*arguments, **keywords):
        try:
            return function(*arguments, **keywords)
        except RuntimeError as error:
            logger.debug("Dovetail step %s failed", function.__name__, exc_info=True)
            raise ValueError("A dovetail window could not be rebuilt.") from error

    return wrapper


@as_value_error
def open_window(surface: Surface, region: Region, scratch: bpy.types.Mesh) -> Window:
    """Separate the part of the surface inside the region and close it into a solid."""
    bm, origins, untouched, region = _local_bmesh(surface, region, scratch)
    piece = None
    mesh = bpy.data.meshes.new("Dovetail Window")
    try:
        _bisect_walls(bm, region)
        _weld_cuts(bm, region)
        _dissolve_outer_cuts(bm, region)
        inside = [
            position
            for position, face in enumerate(bm.faces)
            if all(_inside(vertex.co, region) for vertex in face.verts)
        ]
        piece = _split_faces(bm, inside)
        _cap_walls(piece, region)
        piece.to_mesh(mesh)
        return Window(mesh, validate_printable(mesh), bm, origins, untouched, region)
    except Exception:
        bm.free()
        bpy.data.meshes.remove(mesh)
        raise
    finally:
        if piece is not None:
            piece.free()


def _off_walls(vertex: bmesh.types.BMVert, region: Region) -> bool:
    return not any(_on_wall(vertex, axis, coordinate) for axis, bounds in enumerate(region) for coordinate in bounds)


@as_value_error
def tidy_mesh(mesh: bpy.types.Mesh, region: Region) -> None:
    """Merge micrometer-scale edges that the Boolean leaves behind, since they pinch edges and vertices.

    Vertices on the window walls stay put because they must match the surrounding segment exactly.
    Dissolving the collapsed edges as well would leave zero-area triangles."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=[v for v in bm.verts if _off_walls(v, region)], dist=WELD_DISTANCE)
        bm.to_mesh(mesh)
    finally:
        bm.free()


def _is_cap(face: bmesh.types.BMFace, region: Region) -> bool:
    return any(
        all(_on_wall(vertex, axis, coordinate) for vertex in face.verts)
        for axis, bounds in enumerate(region)
        for coordinate in bounds
    )


def _sew(window: Window, result_mesh: bpy.types.Mesh) -> None:
    bm, region = window.remainder, window.region
    existing = set(bm.faces)
    bm.from_mesh(result_mesh)
    caps = [face for face in bm.faces if face not in existing and _is_cap(face, region)]
    bmesh.ops.delete(bm, geom=caps, context="FACES")
    seam = [vertex for vertex in bm.verts if vertex.is_boundary and _inside(vertex.co, region)]
    bmesh.ops.remove_doubles(bm, verts=seam, dist=WELD_DISTANCE)
    if any(edge.is_boundary and all(_inside(vertex.co, region) for vertex in edge.verts) for edge in bm.edges):
        raise ValueError("A dovetail window does not fit back into its segment.")
    bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 3])
    _merge_slivers(bm)


def _longest_edge(face: bmesh.types.BMFace) -> bmesh.types.BMEdge:
    return max(face.edges, key=lambda edge: edge.calc_length())


def _merge_slivers(bm: bmesh.types.BMesh) -> None:
    """Fold a collinear triangle into the face across its long edge, then retriangulate the planar quad."""
    for _ in range(3):
        long_edges = []
        for face in bm.faces:
            if len(face.verts) == 3:
                edge = _longest_edge(face)
                if 2 * face.calc_area() < SLIVER_HEIGHT * edge.calc_length() and len(edge.link_faces) == 2:
                    long_edges.append(edge)
        if not long_edges:
            return
        bmesh.ops.dissolve_edges(bm, edges=list(set(long_edges)), use_verts=False, use_face_split=False)
        bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 3])


@as_value_error
def close_window(window: Window, result_mesh: bpy.types.Mesh, surface: Surface) -> Surface:
    """Return the segment surface with the window replaced by the Boolean result."""
    _sew(window, result_mesh)
    indices, created = {}, []
    for vertex in window.remainder.verts:
        if vertex in window.origins:
            indices[vertex] = window.origins[vertex]
        else:
            indices[vertex] = len(surface.vertices) + len(created)
            created.append(tuple(vertex.co))
    faces = [[indices[vertex] for vertex in face.verts] for face in window.remainder.faces]
    window_triangles = np.array(faces, np.int32)
    vertices = np.concatenate((surface.vertices, np.array(created, np.float32).reshape(-1, 3)))
    low, high = _extents(vertices, window_triangles)
    kept = window.untouched
    return Surface(
        vertices,
        np.concatenate((surface.triangles[kept], window_triangles)),
        np.concatenate((surface.low[kept], low)),
        np.concatenate((surface.high[kept], high)),
    )
