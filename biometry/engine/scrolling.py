"""Where a scrolling list is, worked out from what it shows.

A swipe never moves a list by an exact amount, and a dump gives positions on the
screen, not in the list. So the list's offset is read back after every move by
matching what is still visible with what was seen before. With it, a control has
one position in the list however far the list is scrolled, and is not mistaken
for a new control after each swipe.
"""
from collections import Counter

EDGE_PX = 1.0            # a control this close to the list's edge is cut off there
MOVED_PX = 2.0           # less than this is no movement
SAME_PX = 3              # a control this little off in place or size is the same one
BIG_FRACTION = 0.4       # a cut-off control this tall is still easy to hit


def _mark(element):
    return (element.resource_id, element.element_id, element.text,
            element.width, element.height)


def _cut(view, element):
    """Whether the element is cut off at the list's (top, bottom) edge."""
    half = element.height / 2.0
    return (element.y - half <= view.y1 + EDGE_PX,
            element.y + half >= view.y2 - EDGE_PX)


def _marks(view):
    """The list's whole, labelled, one-of-a-kind elements and their y."""
    found = [(_mark(e), e.y) for e in view.inside
             if e.element_id != "unnamed" and not any(_cut(view, e))]
    count = Counter(m for m, _ in found)
    return {m: y for m, y in found if count[m] == 1}


def landmarks(view, limit=20):
    """What to look for to find this spot in the list again, as plain lists that
    can be saved in a plan."""
    if view is None:
        return []
    return [[*m, y] for m, y in sorted(_marks(view).items(), key=lambda i: i[1])[:limit]]


def drift(saved, view):
    """How far down the screen the list stands compared with when `saved` was
    taken, in px; None if nothing in it is recognised."""
    then = {tuple(row[:-1]): row[-1] for row in saved}
    votes = Counter(int(round(y - then[m])) for m, y in _marks(view).items()
                    if m in then) if view is not None else None
    if not votes:
        return None
    return max(votes, key=lambda d: (votes[d], -abs(d)))


class ScrollMemory:
    """What is known about one screen's list. The offset is 0 where the list
    stood when the screen was first seen, and grows downwards."""

    def __init__(self):
        self.view = None
        self.offset = 0.0
        self.at_end = False
        self.keys = {}           # control key -> its y in the list
        self._gone = set()       # keys that were not where they should be
        self._content = {}       # mark -> its y in the list

    # --- position -----------------------------------------------------------

    def _votes(self, marks):
        return Counter(int(round(self._content[m] - y))
                       for m, y in marks.items() if m in self._content)

    def locate(self, view, expected=None):
        """Work out the offset from `view`. False if nothing in it is known.
        `expected` settles a tie; by default the list has not moved."""
        self.view = view
        if view is None:
            return True
        marks = _marks(view)
        if self._content:
            votes = self._votes(marks)
            if not votes:
                return False
            near = self.offset if expected is None else expected
            self.offset = float(max(
                votes, key=lambda o: (votes[o], -abs(o - near))))
        for m, y in marks.items():
            self._content[m] = y + self.offset
        return True

    def restart(self, view, at_end=False):
        """The list shows something else entirely: start again from here."""
        self.offset, self.at_end, self._content = 0.0, at_end, {}
        self.locate(view)

    def recognises(self, view, expected=None):
        """True if `view` is clearly this list, whatever its offset: at least
        three elements, and half of all, moved together. Right after a swipe
        much of the list is new, so there one element is enough if it stands
        near the `expected` offset. The frame is not compared, because of two nested scroll areas Android may report only the
        inner one once the outer is at its end."""
        if view is None or not self._content:
            return False
        marks = _marks(view)
        votes = self._votes(marks)
        if expected is not None and any(
                abs(o - expected) <= 0.25 * view.height for o in votes):
            return True
        best = max(votes.values(), default=0)
        return best >= 3 and best * 2 >= len(marks)

    # --- controls -----------------------------------------------------------

    def known(self, key):
        """The key this control was first met under. A list that bounces at its
        end redraws rows a pixel taller or half a pixel off."""
        if key in self.keys:
            return key
        return next((k for k in self.keys if k[:2] == key[:2] and all(
            abs(a - b) <= SAME_PX for a, b in zip(k[2:], key[2:]))), key)

    def holds(self, element):
        return self.view is not None and element in self.view.inside

    def wait_for(self, element):
        """True for a sliver at the edge of the list that scrolling will show
        whole; tapping it now would count it twice."""
        if (not self.holds(element)
                or element.height >= BIG_FRACTION * self.view.height):
            return False
        top, bottom = _cut(self.view, element)
        return (top and self.offset > 0) or (bottom and not self.at_end)

    def direction_to(self, y):
        """Which way to scroll to show list position y; None if it is on screen."""
        low, high = self.view.y1 + self.offset, self.view.y2 + self.offset
        margin = 0.1 * self.view.height
        if low + margin <= y <= high - margin:
            return None
        return "up" if y < (low + high) / 2.0 else "down"

    def direction_of(self, keys):
        """Which way the first of `keys` lies that is worth scrolling to."""
        for key in sorted(keys, key=repr):
            if key in self._gone or key not in self.keys:
                continue
            direction = self.direction_to(self.keys[key])
            if direction is not None:
                return direction
            self._gone.add(key)          # it should be on screen and is not
        return None

    def blocked(self, direction):
        """The list would not move that way: nothing more is there."""
        if direction == "down":
            self.at_end = True
        if self.view is not None:
            self._gone.update(k for k, y in self.keys.items()
                              if self.direction_to(y) == direction)
