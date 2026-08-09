"""Split a transcript into candidate items.

Deliberately dumb, and isolated so it can be tuned against real speech. The
patterns are the starting baseline carried from the claude-obsidian pipeline
with its recorded test cases (spec §12), not gospel — if real memos segment
badly, tune the patterns before reaching for a model.

Splitting on pauses instead of punctuation was tested and is a regression
(spec §9.3): the largest token gaps are hesitations, while true task
boundaries have the smallest gaps, because a speaker lists tasks without
pausing between them.
"""

from __future__ import annotations

import re

# Sentence terminators, spoken connectives, and commas. The comma boundary turns
# "wash the car, mow the lawn" into two items; the `(?<!\d)...(?!\d)` guard keeps
# it from cutting numbers like "1,500". Cost: "email them about the cut, then
# follow up" also splits — acceptable, since captured items are usually one clause.
_SPLIT = re.compile(
    r"(?:[.!?]+\s+)|(?:\s+(?:and then|after that|also|next)\s+)|(?:(?<!\d),(?!\d)\s+)",
    re.IGNORECASE,
)

# `(?:\s+|$)` so a piece that is ENTIRELY filler collapses to "" and is dropped by
# the min_words check — splitting "I need to also file the taxes" on the "also"
# connective otherwise leaves "I need to" standing as an item.
#
# Leading connectives (and, then, and then, …) are here because the comma boundary
# in _SPLIT can sever a comma that precedes a connective, stranding "and then" at
# the head of the *next* piece where _SPLIT no longer sees it. The re-strip loop in
# segment() then peels a stacked "and then I need to …" one layer at a time.
_FILLER = re.compile(
    r"^(?:um|uh|so|okay|ok|well|and then|and|then|but|remind me to"
    r"|i need to|i have to|i want to|i am wanting to|i should)(?:\s+|$)",
    re.IGNORECASE,
)


def segment(transcript: str, min_words: int = 3) -> tuple[str, ...]:
    """Split a transcript into candidate item titles.

    Args:
        transcript: Raw text from a transcription backend.
        min_words: Pieces with fewer words than this are dropped.

    Returns:
        Cleaned candidate titles, in spoken order. Empty when nothing survives.
    """
    out: list[str] = []
    for piece in _SPLIT.split(transcript):
        text = " ".join((piece or "").split()).strip(" .,;:!?")
        while True:
            stripped = _FILLER.sub("", text)
            if stripped == text:
                break
            text = stripped
        if len(text.split()) >= min_words:
            out.append(text)
    return tuple(out)
