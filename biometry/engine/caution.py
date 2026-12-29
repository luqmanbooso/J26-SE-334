"""Buttons C2 leaves alone unless told otherwise.

An explorer that presses everything also presses "Reset All Progress" and then
"OK". On 2026-12-29 it did, in an app that keeps its data online. A control
whose own words say that it destroys data or spends money is therefore not a
target, and neither is one so close to it that a shaky tap could land there:
a persona that misses is the point of this tool.

This goes by the words on the control. A bare dustbin icon says nothing, so an
account that matters does not belong on the test phone.
"""
import re

_WORDS = re.compile(
    r"\b(?:reset|delete|erase|wipe|uninstall|deactivate|remove"
    r"|clear (?:all|data|history|cache|everything)"
    r"|pay|buy|purchase|place order|subscribe|donate|withdraw|transfer"
    r"|confirm (?:payment|order|booking))\b", re.I)


def is_risky(*labels):
    """Do any of these words (text or resource id) say it changes data or costs money?"""
    for label in labels:
        words = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\-:/.]+", " ", label or "")
        if _WORDS.search(" ".join(words.split())):
            return True
    return False


def _near(a, b):
    """Is the gap between two controls smaller than the height of `b`?"""
    return (abs(a.x - b.x) < (a.width + b.width) / 2.0 + b.height
            and abs(a.y - b.y) < (a.height + b.height) / 2.0 + b.height)


def leave_alone(targets):
    """(targets to use, targets left alone), both in their own order."""
    risky = [t for t in targets if is_risky(t.text, t.element_id, t.resource_id)]
    if not risky:
        return list(targets), []
    kept, left = [], []
    for t in targets:
        (left if any(t is r or _near(t, r) for r in risky) else kept).append(t)
    return kept, left
