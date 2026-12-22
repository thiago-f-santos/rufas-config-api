"""Point-in-(multi)polygon with PostGIS ``ST_Covers`` semantics (boundary counts as inside).

Coordinates are GeoJSON ``(longitude, latitude)`` pairs.
"""

from collections.abc import Sequence

type Ring = Sequence[Sequence[float]]
type Polygon = Sequence[Ring]
type BBox = tuple[float, float, float, float]

_EPSILON = 1e-12


def _on_segment(x: float, y: float, x1: float, y1: float, x2: float, y2: float) -> bool:
    if not (min(x1, x2) - _EPSILON <= x <= max(x1, x2) + _EPSILON):
        return False
    if not (min(y1, y2) - _EPSILON <= y <= max(y1, y2) + _EPSILON):
        return False
    cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
    return abs(cross) <= _EPSILON


def _ring_position(x: float, y: float, ring: Ring) -> int:
    """1 if strictly inside ``ring``, 0 if on it, -1 if outside (even-odd ray casting)."""
    inside = False
    count = len(ring)
    for i in range(count):
        x1, y1 = ring[i - 1][0], ring[i - 1][1]
        x2, y2 = ring[i][0], ring[i][1]
        if _on_segment(x, y, x1, y1, x2, y2):
            return 0
        # Half-open rule on y: a ray through a shared vertex is counted once.
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return 1 if inside else -1


def polygon_covers(polygon: Polygon, x: float, y: float) -> bool:
    outer, *holes = polygon
    position = _ring_position(x, y, outer)
    if position <= 0:
        return position == 0
    return all(_ring_position(x, y, hole) <= 0 for hole in holes)


def _normalise_ring(ring: Ring) -> tuple[tuple[float, float], ...]:
    points: list[tuple[float, float]] = []
    for point in ring:
        if len(point) < 2:
            raise ValueError(f"Invalid coordinate {point!r}: expected (x, y)")
        points.append((float(point[0]), float(point[1])))
    if len(set(points)) < 3:
        raise ValueError("Every ring needs at least 3 distinct points")
    return tuple(points)


def _normalise_polygon(polygon: Polygon) -> tuple[tuple[tuple[float, float], ...], ...]:
    if not polygon:
        raise ValueError("Every polygon needs at least one ring (the outer boundary)")
    return tuple(_normalise_ring(ring) for ring in polygon)


class MultiPolygon:
    """Immutable multipolygon (list of polygons, each ``[outer, *holes]``) with a bbox."""

    __slots__ = ("_bbox", "_polygons")

    def __init__(self, polygons: Sequence[Polygon]) -> None:
        if not polygons:
            raise ValueError("MultiPolygon needs at least one polygon")
        self._polygons: tuple[tuple[tuple[tuple[float, float], ...], ...], ...] = tuple(
            _normalise_polygon(polygon) for polygon in polygons
        )
        xs = [p[0] for polygon in self._polygons for p in polygon[0]]
        ys = [p[1] for polygon in self._polygons for p in polygon[0]]
        self._bbox: BBox = (min(xs), min(ys), max(xs), max(ys))

    @property
    def polygons(self) -> tuple[tuple[tuple[tuple[float, float], ...], ...], ...]:
        """Polygons as ``((outer, *holes), ...)`` with float ``(x, y)`` points."""
        return self._polygons

    @property
    def bbox(self) -> BBox:
        return self._bbox

    def covers(self, x: float, y: float) -> bool:
        min_x, min_y, max_x, max_y = self._bbox
        # Same absolute tolerance as the boundary test, so edge points survive the prefilter.
        if not (
            min_x - _EPSILON <= x <= max_x + _EPSILON and min_y - _EPSILON <= y <= max_y + _EPSILON
        ):
            return False
        return any(polygon_covers(polygon, x, y) for polygon in self._polygons)
