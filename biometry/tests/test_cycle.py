"""Cycling through a page's buttons must never name a button that has gone."""
from engine.cycle import PageCycle


class App:
    """Pages with buttons; the test moves between them."""

    pages = {"a/One": ["start"], "a/Two": ["next", "skip"], "a/Empty": [], "b/Other": ["x"]}

    def __init__(self, page="a/One"):
        self.page, self.reads, self.returns = page, 0, 0
        self.cycle = PageCycle(lambda: self.page, self.read, self.back, "a")

    def read(self):
        self.reads += 1
        return list(self.pages[self.page])

    def back(self):
        self.returns += 1
        self.page = "a/One"


def test_a_page_is_read_once_however_often_it_is_tapped():
    app = App("a/Two")
    assert [app.cycle.next() for _ in range(5)] == ["next", "skip", "next", "skip", "next"]
    assert app.reads == 1


def test_after_a_tap_opens_a_page_its_own_buttons_are_tapped():
    app = App()
    assert app.cycle.next() == "start"
    app.page = "a/Two"
    assert [app.cycle.next(), app.cycle.next()] == ["next", "skip"]
    assert app.reads == 2


def test_leaving_the_app_brings_it_back_instead_of_tapping_elsewhere():
    app = App()
    app.cycle.next()
    app.page = "b/Other"
    assert app.cycle.next() == "start" and app.returns == 1


def test_a_page_without_buttons_gives_nothing():
    app = App("a/Empty")
    assert app.cycle.next() is None


def test_an_unknown_page_keeps_the_buttons_it_had():
    app = App("a/Two")
    app.cycle.next()
    app.page = None
    assert app.cycle.next() == "skip" and app.reads == 1


def test_a_page_that_changes_while_it_is_read_is_read_again():
    app = App("a/One")
    slow_read = app.read

    def read():
        found = slow_read()
        app.page = "a/Two"          # the next page opened meanwhile
        return found

    app.cycle.read_targets = read
    assert app.cycle.next() == "next" and app.reads == 2
