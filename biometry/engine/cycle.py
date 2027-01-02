"""Tap the buttons of whatever page is in front, one after the other.

The quick alternative to the explorer: no map, no way back, one screen reading
per page instead of several per tap. It used to read the first page only and
kept tapping there after a tap had opened another one, so the log named buttons
that were no longer on the screen, and "hit" meant nothing.

A page is known by its activity, which costs a fraction of reading the screen.
An app that shows all its pages in one activity therefore still looks like one
page here, unless the caller says that it can have `changed`; explore such an
app instead.
"""


class PageCycle:
    READS = 3       # a page can still change while its buttons are being read

    def __init__(self, page_in_front, read_targets, return_to_app, package):
        """page_in_front(): "package/Activity" now, or None if unknown.
        read_targets(): the tappable targets on the screen, in order.
        return_to_app(): bring the app back after a tap has left it."""
        self.page_in_front = page_in_front
        self.read_targets = read_targets
        self.return_to_app = return_to_app
        self.package = package
        self.page = None
        self.targets = []
        self._next = 0

    @staticmethod
    def _asks_for_the_app(page):
        """Android's permission dialog has its own package, but it stands on the app's page and
        waits for an answer. Starting the app again does not close it."""
        return page.split("/")[0].endswith((".permissioncontroller", ".packageinstaller"))

    def read_again(self):
        """The same page shows other buttons, after a scroll. The count goes on, or
        the first ones would be tapped again after every scroll."""
        self.targets = self.read_targets()

    def next(self, changed=False):
        """The next target, always one of the page in front. None if it has none.
        changed: the page may show other buttons than when it was read."""
        page = self.page_in_front()
        if page and page.split("/")[0] != self.package and not self._asks_for_the_app(page):
            self.return_to_app()
            page = self.page_in_front()
        new_page = page and page != self.page
        if not self.targets or changed or new_page:
            if new_page:
                self._next = 0
            for _ in range(self.READS):
                self.page, self.targets = page, self.read_targets()
                page = self.page_in_front()
                if not page or page == self.page:
                    break               # still the page whose buttons were read
        if not self.targets:
            return None
        target = self.targets[self._next % len(self.targets)]
        self._next += 1
        return target
