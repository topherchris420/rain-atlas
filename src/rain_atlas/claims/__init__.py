"""Portfolio claims check: recheck what other repositories say against their own evidence.

ATLAS reads each repository at a pinned commit, never a working tree, and
classifies every published claim it can find:

* ``RECOMPUTED``: ATLAS recomputed the number from the archived record and
  found it, as displayed, in the repository's prose;
* ``ANCHORED``: the sentence is present and every record it cites still hashes
  to what the repository's own checker recorded, but the number itself was
  computed by that repository's code, which ATLAS does not run;
* ``DRIFTED``: the evidence and the prose no longer agree;
* ``BROKEN``: the evidence is missing, unreadable or does not match its hash;
* ``UNCHECKABLE``: ATLAS abstains, and says why.

This checks transcription and provenance. It does not establish that any
underlying study is scientifically sound.
"""

from .verify import VERDICTS, render_markdown, verify_portfolio

__all__ = ["VERDICTS", "render_markdown", "verify_portfolio"]
