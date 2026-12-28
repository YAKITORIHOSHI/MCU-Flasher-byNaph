"""Words on the map: a note or a label for whoever reads the circuit. No current ever reaches them."""

from __future__ import annotations

from .base import CATALOG, Part, PropDef


class TextPart(Part):
    KIND = "text"
    LABEL = "Text"
    ONLY_WORDS = True
    SIZE = (60, 30)  # until the map has measured the words
    LIVE = "text", "size", "color", "background"
    text = PropDef("note", "Text", "Text")
    size = PropDef("int", 18, "Size", minimum=8, maximum=96, step=1)
    color = PropDef("choice", "automatic", "Color",
                    choices=["automatic", "black", "white", "grey", "red", "orange", "green", "blue", "purple"])
    background = PropDef("choice", "none", "Background", choices=["none", "yellow", "blue", "green", "pink", "grey"])

    def prop_defs(self):
        """The words first, and then how they look."""
        found = super().prop_defs()
        return {name: found[name] for name in self.LIVE}

    def state(self):
        return dict(self.props)


CATALOG[TextPart.KIND] = TextPart
