import functools
import time
from collections.abc import Iterable, Iterator

import miro_api.models as miro_models
from geometry import Point
from miro_api import MiroApi
from miro_api.exceptions import ApiException

COLOURS = [
    "light_yellow", "light_blue", "light_green", "light_pink", "orange", "cyan", "violet",
    "yellow", "blue", "green", "pink", "gray", "red", "dark_green", "dark_blue", "black",
]

RETRIES = 5
TIMEOUT = 30


class MiroBoard:
    METADATA_FRAME_TITLE = "Metadata"

    def __init__(self, access_token: str, board_name: str, api=None):
        # `api` lets the self-test pass a stand-in that never uses the network.
        self.api = api or MiroApi(access_token)
        matches = [board for board in self.api.get_all_boards(query=board_name) if board.name == board_name]
        if not matches:
            raise KeyError(f"No board with name `{board_name}`")
        if len(matches) > 1:
            raise KeyError(f"{len(matches)} boards are named `{board_name}`; rename one")
        self.board: miro_models.board.Board = matches[0]

    @functools.cached_property
    def name(self):
        return self.board.name

    @functools.cached_property
    def id(self):
        return self.board.id

    def update_metadata_frame(self):
        frame_items = self.api.get_items(self.id, type="frame")
        self.__metadata_frame = next(
            filter(
                lambda i: i.data.title == self.METADATA_FRAME_TITLE, frame_items.data
            )
        )

    def get_stickies(
        self,
    ) -> Iterator[
        tuple[
            str,
            miro_models.sticky_note_data.StickyNoteData,
            miro_models.parent_links_envelope.ParentLinksEnvelope,
            miro_models.position.Position,
        ]
    ]:
        stickies_api = functools.partial(
            self.api.get_items, self.id, limit="50", type="sticky_note", _request_timeout=TIMEOUT
        )
        sticky_items = stickies_api(cursor=None)
        while True:
            yield from (
                (item.id, item.data, item.parent, item.position)
                for item in sticky_items.data
            )
            # The last page may carry an empty cursor rather than none.
            if not sticky_items.cursor or not sticky_items.data:
                return
            sticky_items = stickies_api(cursor=sticky_items.cursor)

    def frames(self) -> dict[str, str]:
        """The frames on this board, as title to item ID."""
        frames_api = functools.partial(self.api.get_items, self.id, limit="50", type="frame",
                                       _request_timeout=TIMEOUT)
        found, page = {}, frames_api(cursor=None)
        while True:
            found.update((item.data.title, item.id) for item in page.data)
            if not page.cursor or not page.data:
                return found
            page = frames_api(cursor=page.cursor)

    def add_frame(self, title: str, *, x: float, y: float, width: float, height: float):
        """Add an empty frame, centred on (x, y), and return it."""
        request = miro_models.frame_create_request.FrameCreateRequest(
            data=miro_models.frame_changes.FrameChanges(title=title, format="custom", type="freeform"),
            position=miro_models.position_change.PositionChange(x=x, y=y),
            geometry=miro_models.geometry_no_rotation.GeometryNoRotation(width=width, height=height),
        )
        return self._retry(self.api.create_frame_item, request)

    def rename_frame(self, frame_id: str, title: str):
        request = miro_models.frame_update_request.FrameUpdateRequest(
            data=miro_models.frame_changes.FrameChanges(title=title, format="custom", type="freeform"),
        )
        for attempt in range(RETRIES):
            try:
                return self.api.update_frame_item(self.id, frame_id, request, _request_timeout=TIMEOUT)
            except ApiException as e:
                if e.status != 429 or attempt == RETRIES - 1:
                    raise
                time.sleep(2**attempt)

    def add_sticky(self, content: str, colour: str, *, x: float = 0, y: float = 0, parent: str | None = None):
        """Add a single sticky note to this board and return it. With a parent
        frame, (x, y) is measured from the frame's top-left corner."""
        note_data = miro_models.sticky_note_data.StickyNoteData(content=content)
        position_change = miro_models.position_change.PositionChange(x=x, y=y)
        request = miro_models.sticky_note_create_request.StickyNoteCreateRequest(
            data=note_data,
            style=miro_models.sticky_note_style.StickyNoteStyle(fill_color=colour),
            position=position_change,
            parent=miro_models.parent.Parent(id=parent) if parent else None,
        )
        return self._retry(self.api.create_sticky_note_item, request)

    def _retry(self, create, request):
        for attempt in range(RETRIES):
            try:
                return create(self.id, request, _request_timeout=TIMEOUT)
            except ApiException as e:
                if e.status != 429 or attempt == RETRIES - 1:
                    raise
                time.sleep(2**attempt)

    def add_stickies(self, contents: Iterable[str], colours: Iterable[str], spiral: Iterator[Point]):
        """Add sticky notes from an iterator to this board, at successive
        positions of `spiral`, and yield each one. Passing the spiral in lets
        a later run continue where the notes already on the board end."""
        for content, colour in zip(contents, colours, strict=True):
            coord = next(spiral)
            yield self.add_sticky(content, colour, x=round(coord.x), y=round(coord.y))

    @staticmethod
    def role_to_colour(role: str) -> str:
        match role:
            case "bench_annotator":
                colour = "light_pink"
            case "stool_annotator":
                colour = "light_blue"
            case _:
                raise ValueError(f"Unrecognised role: [ {role} ]")
        return colour
