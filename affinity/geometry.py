"""Board positions for laying out sticky notes before they are grouped."""

import math
from typing import NamedTuple


class Point(NamedTuple):
    x: float
    y: float


ORIGIN = Point(0.0, 0.0)


class ArchimedeanSpiral:
    """Endless positions along an Archimedean spiral (r = b * theta), starting
    at the centre and winding outwards.

    Neighbouring points are about `spacing` apart along the curve, and
    neighbouring loops are exactly `spacing` apart, so items smaller than
    `spacing` in both directions do not overlap. The size of the spiral then
    shows at a glance how many notes there are.
    """

    def __init__(self, spacing: float = 330.0, centre: Point = ORIGIN):
        if spacing <= 0:
            raise ValueError("spacing must be positive")
        self.spacing = spacing
        self.centre = centre
        self.b = spacing / (2 * math.pi)
        self.theta = 0.0

    def __iter__(self):
        return self

    def __next__(self) -> Point:
        r = self.b * self.theta
        point = Point(self.centre.x + r * math.cos(self.theta), self.centre.y + r * math.sin(self.theta))
        # Arc length grows as sqrt(r^2 + b^2) per radian; step one spacing along it.
        self.theta += self.spacing / math.hypot(r, self.b)
        return point

    def skip(self, n: int) -> "ArchimedeanSpiral":
        """Advance past the first n positions, to continue a layout."""
        for _ in range(n):
            next(self)
        return self


def session_rows(sessions: dict[str, int], spacing: float = 330.0, per_row: int = 10) -> dict[tuple[str, int], Point]:
    """Positions that put each session's notes together, in turn order:
    left to right, wrapping after `per_row` notes, with an empty row between
    sessions. `sessions` maps each session to its number of notes, in order;
    the result maps (session, index) to a position."""
    if spacing <= 0 or per_row < 1:
        raise ValueError("spacing must be positive and per_row at least 1")
    points, top = {}, 0.0
    for session, count in sessions.items():
        for i in range(count):
            points[(session, i)] = Point(i % per_row * spacing, top + i // per_row * spacing)
        top += (math.ceil(count / per_row) + 1) * spacing
    return points


class Block(NamedTuple):
    """A frame for one cluster: its center and size on the board, and the
    centre of each note inside it, measured from the frame's top-left corner."""

    centre: Point
    width: float
    height: float
    slots: list[Point]


def cluster_blocks(clusters: dict[str, int], spacing: float = 330.0, per_row: int = 6,
                   max_width: int = 30) -> dict[str, Block]:
    """One block per cluster, `per_row` notes wide at most, placed left to
    right and wrapping once a row of blocks is about `max_width` notes wide,
    with a gap of one note between blocks. `clusters` maps each cluster to its
    number of notes, in order."""
    if spacing <= 0 or per_row < 1 or max_width < per_row:
        raise ValueError("spacing must be positive and max_width at least per_row")
    blocks, left, top, row_height = {}, 0.0, 0.0, 0.0
    for name, count in clusters.items():
        cols = max(1, min(count, per_row))
        width, height = cols * spacing, max(1, math.ceil(count / cols)) * spacing
        if left and left + width > max_width * spacing:
            left, top, row_height = 0.0, top + row_height + spacing, 0.0
        slots = [Point(spacing / 2 + i % cols * spacing, spacing / 2 + i // cols * spacing) for i in range(count)]
        blocks[name] = Block(Point(left + width / 2, top + height / 2), width, height, slots)
        left += width + spacing
        row_height = max(row_height, height)
    return blocks
