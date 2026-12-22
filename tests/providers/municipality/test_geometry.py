import pytest

from rufas_config_api.providers.municipality.geometry import MultiPolygon

SQUARE = [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]]
SQUARE_WITH_HOLE = [
    [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)],
    [(4.0, 4.0), (6.0, 4.0), (6.0, 6.0), (4.0, 6.0), (4.0, 4.0)],
]
FAR_SQUARE = [[(20.0, 20.0), (22.0, 20.0), (22.0, 22.0), (20.0, 22.0), (20.0, 20.0)]]
# Concave "U": the notch between x=3..7 above y=3 is outside.
U_SHAPE = [[(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10), (0, 0)]]


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (5.0, 5.0, True),
        (0.5, 9.5, True),
        (-0.1, 5.0, False),
        (10.1, 5.0, False),
        (5.0, 10.5, False),
    ],
)
def test_simple_polygon(x: float, y: float, expected: bool) -> None:
    assert MultiPolygon([SQUARE]).covers(x, y) is expected


def test_boundary_and_vertices_are_covered() -> None:
    shape = MultiPolygon([SQUARE])
    assert shape.covers(0.0, 5.0)
    assert shape.covers(10.0, 5.0)
    assert shape.covers(5.0, 0.0)
    assert shape.covers(5.0, 10.0)
    assert shape.covers(0.0, 0.0)
    assert shape.covers(10.0, 10.0)


def test_hole_is_excluded_but_its_boundary_is_covered() -> None:
    shape = MultiPolygon([SQUARE_WITH_HOLE])
    assert not shape.covers(5.0, 5.0)
    assert shape.covers(2.0, 2.0)
    assert shape.covers(4.0, 5.0)


def test_multipolygon_matches_any_part() -> None:
    shape = MultiPolygon([SQUARE_WITH_HOLE, FAR_SQUARE])
    assert shape.covers(21.0, 21.0)
    assert shape.covers(1.0, 1.0)
    assert not shape.covers(15.0, 15.0)
    assert not shape.covers(5.0, 5.0)


def test_concave_polygon() -> None:
    shape = MultiPolygon([U_SHAPE])
    assert shape.covers(1.5, 8.0)
    assert shape.covers(8.5, 8.0)
    assert shape.covers(5.0, 1.0)
    assert not shape.covers(5.0, 8.0)


def test_ray_through_vertex_does_not_double_count() -> None:
    diamond = [[(5.0, 0.0), (10.0, 5.0), (5.0, 10.0), (0.0, 5.0), (5.0, 0.0)]]
    shape = MultiPolygon([diamond])
    # Horizontal ray from these points passes exactly through the vertices at y=5.
    assert shape.covers(5.0, 5.0)
    assert not shape.covers(-1.0, 5.0)
    assert not shape.covers(11.0, 5.0)


def test_bbox_spans_all_parts() -> None:
    shape = MultiPolygon([SQUARE, FAR_SQUARE])
    assert shape.bbox == (0.0, 0.0, 22.0, 22.0)


def test_unclosed_ring_is_treated_as_closed() -> None:
    shape = MultiPolygon([[[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]]])
    assert shape.covers(5.0, 5.0)
    assert shape.covers(0.0, 5.0)


def test_empty_multipolygon_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one polygon"):
        MultiPolygon([])


@pytest.mark.parametrize(
    ("polygons", "message"),
    [
        pytest.param([[]], "at least one ring", id="polygon-without-rings"),
        pytest.param([[[(0.0, 0.0), (1.0, 1.0), (0.0, 0.0)]]], "3 distinct", id="degenerate"),
        pytest.param([[[(0.0, 0.0), (1.0,), (1.0, 1.0)]]], "coordinate", id="short-point"),
    ],
)
def test_malformed_polygons_are_rejected(polygons: list, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        MultiPolygon(polygons)


def test_hole_vertex_is_covered() -> None:
    assert MultiPolygon([SQUARE_WITH_HOLE]).covers(4.0, 4.0)


def test_ray_along_horizontal_edge() -> None:
    # Staircase: the horizontal edge y=2 between x=4..10 lies on the ray's line.
    step = [[(0, 0), (10, 0), (10, 2), (4, 2), (4, 6), (0, 6), (0, 0)]]
    shape = MultiPolygon([step])
    assert shape.covers(2.0, 2.0)
    assert shape.covers(6.0, 2.0)  # on the horizontal edge
    assert not shape.covers(-1.0, 2.0)
    assert not shape.covers(11.0, 2.0)
    assert not shape.covers(6.0, 3.0)


def test_island_inside_hole_of_another_part() -> None:
    island = [[(4.5, 4.5), (5.5, 4.5), (5.5, 5.5), (4.5, 5.5), (4.5, 4.5)]]
    shape = MultiPolygon([SQUARE_WITH_HOLE, island])
    assert shape.covers(5.0, 5.0)
    assert not shape.covers(4.2, 4.2)


def test_duplicate_consecutive_vertices() -> None:
    ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    shape = MultiPolygon([[ring]])
    assert shape.covers(5.0, 5.0)
    assert shape.covers(10.0, 0.0)
    assert not shape.covers(10.5, 0.0)


def test_point_just_outside_edge_is_not_covered() -> None:
    shape = MultiPolygon([SQUARE])
    assert not shape.covers(10.0 + 1e-9, 5.0)
    assert not shape.covers(5.0, -1e-9)
    # Within the absolute epsilon (1e-12 degrees) a point counts as on the boundary.
    assert shape.covers(10.0 + 1e-13, 5.0)


def test_polygons_are_exposed_as_float_tuples() -> None:
    shape = MultiPolygon([[[(0, 0), (1, 0), (1, 1), (0, 0)]]])
    assert shape.polygons == (((((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0)),),))
