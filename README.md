# Kirigami makers

Two browser tools that turn a 3MF model into something you cut from one sheet of card with a
laser cutter, with optional pen lines to draw on the sheet before cutting. Each is a single HTML
file. Your model stays in your browser.

| Tool | What it makes | Run it |
|---|---|---|
| **Kirigami object maker** (`object.html`) | A fold-up net of the whole object: one piece that you cut, crease and fold shut, held by locking tabs or glue flaps. | <https://bits-to-atoms.com/kirigami-object-maker/> |
| **Kirigami pop-up maker** (`index.html`) | A 90° pop-up card (origamic architecture): the model stands up when the card is half open. | <https://bits-to-atoms.com/kirigami-popup-maker/> |

Both are part of the [Bits to Atoms experimental tools](https://bits-to-atoms.com/experimental-tools/),
next to [hatchlab](https://github.com/duanntopology/hatchlab). A model open in one can be handed to
the others from the "Other tools" section.

## Output

- SVG, LightBurn project (`.lbrn2`) or DXF.
- Laser lines and pen lines on separate layers: fold lines (dotted cuts by default, or a score),
  slots, the outline cut last, and pen layers for edge numbers and contour lines.
- Sizes are in millimetres at true scale.

## Sending straight to LightBurn

A web page cannot start an app on your computer. `kirigami_helper.py` is a small local helper that
does that part:

```
python3 kirigami_helper.py
```

It serves both pages at <http://localhost:8112> and adds a working "Send to LightBurn" button. It
only listens on this computer. Python 3, no packages to install.

## Status

Experimental. The geometry is checked in software; the tab and slot sizes of the object maker have
not been tuned on real card yet.

Duann Scott, Bits to Atoms

## Licence

MIT. See [LICENSE](LICENSE).
