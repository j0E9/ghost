"""The part of a Tk canvas that Ghost draws with, for systems where Tk cannot be see-through."""


class Item:
    def __init__(self, kind, xy, options):
        self.kind, self.xy = kind, [float(v) for v in xy]
        self.fill = options.get("fill") or ""
        self.outline = options.get("outline") or ""
        self.width = float(options.get("width", 1))
        self.text = options.get("text", "")
        self.tag = options.get("tags", "")
        size = options["font"][1] if options.get("font") else -14
        self.size = -size if size < 0 else size * 4 / 3  # pixels

    def box(self):
        """(left, top, right, bottom) that the item can touch."""
        if self.kind == "text":  # centred on its point
            w, h = len(self.text) * self.size * .9 + 8, self.size * 1.6 + 8
            x, y = self.xy
            return x - w / 2, y - h / 2, x + w / 2, y + h / 2
        pad = self.width / 2 + 2
        return (min(self.xy[0::2]) - pad, min(self.xy[1::2]) - pad,
                max(self.xy[0::2]) + pad, max(self.xy[1::2]) + pad)


class InkCanvas:
    """Subclasses implement repaint(box), which redraws `self.items` inside the box."""

    def __init__(self):
        self.items = []

    def _add(self, kind, xy, options):
        item = Item(kind, xy, options)
        self.items.append(item)
        self.repaint(item.box())

    def create_line(self, *xy, **options):
        self._add("line", xy, options)

    def create_oval(self, *xy, **options):
        self._add("oval", xy, options)

    def create_rectangle(self, *xy, **options):
        self._add("rectangle", xy, options)

    def create_text(self, *xy, **options):
        self._add("text", xy, options)

    def delete(self, tag):
        gone = [i for i in self.items if i.tag == tag]
        if gone:
            self.items = [i for i in self.items if i.tag != tag]
            boxes = [i.box() for i in gone]
            self.repaint((min(b[0] for b in boxes), min(b[1] for b in boxes),
                          max(b[2] for b in boxes), max(b[3] for b in boxes)))

    def repaint(self, box):
        raise NotImplementedError
