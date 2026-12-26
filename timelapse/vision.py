"""Finds moving people and vehicles in a series of pictures from one camera.

1. Compare with the last pictures: did anything move inside the zone? Usually not, and it stops here.
2. Cut out the part that moved and ask the AI model what it is. The cut-out keeps small, distant
   people large enough to recognise, which a shrunken full picture would not.
3. Report it when it is seen in 2 of the last 3 pictures, or once without any doubt.

Needs Pillow, numpy and onnxruntime. The model is YOLOX (Megvii, Apache 2.0 licence).
"""
from collections import deque

import numpy as np
from PIL import Image, ImageFilter, ImageOps

KINDS = {0: "person", 2: "vehicle", 3: "vehicle", 5: "vehicle", 7: "vehicle"}  # COCO: car, motorcycle, bus, truck
MOTION_WIDTH = 256   # movement is measured on a small grey copy
CHANGE = 14          # brightness steps, out of 255
CELL = 8             # neighbouring changes are grouped in cells of 8x8 small pixels
REACH = range(-3, 4)  # cells this close belong together: a car often moves in separate patches
MIN_CHANGED = 4      # changed pixels that make a cell count
DARK = 75            # average brightness, 0 to 255
NIGHT_SURE = 0.35    # people look vaguer in the dark
CERTAIN = 0.8        # one sighting is enough
NIGHT_BLUR = 1.2      # pixels
MOVED_PART = 0.08    # part of a found object that must have moved: ignores parked cars


class Model:
    def __init__(self, path, threads=2):
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads  # leaves room for taking and sending photos
        options.log_severity_level = 3
        self.session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.size = self.session.get_inputs()[0].shape[2]
        grids, strides = [], []
        for stride in (8, 16, 32):
            n = self.size // stride
            y, x = np.mgrid[:n, :n]
            grids.append(np.stack((x, y), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), stride))
        self.grid, self.stride = np.concatenate(grids), np.concatenate(strides)

    def find(self, img, least=0.3):
        """[(kind, score, (x0, y0, x1, y1))], best first."""
        scale = self.size / max(img.size)
        small = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.Resampling.BILINEAR)
        canvas = np.full((self.size, self.size, 3), 114, np.float32)
        canvas[:small.height, :small.width] = np.asarray(small)[:, :, ::-1]  # the model expects BGR
        out = self.session.run(None, {self.input: canvas.transpose(2, 0, 1)[None]})[0][0]
        centre = (out[:, :2] + self.grid) * self.stride
        half = np.exp(out[:, 2:4]) * self.stride / 2
        scores = out[:, 4:5] * out[:, 5:]
        found = []
        for kind in ("person", "vehicle"):
            score = scores[:, [c for c, k in KINDS.items() if k == kind]].max(1)
            keep = np.flatnonzero(score >= least)
            boxes = np.concatenate((centre[keep] - half[keep], centre[keep] + half[keep]), 1) / scale
            score = score[keep]
            order = score.argsort()[::-1]
            while len(order):  # drop boxes that cover the same object
                best, rest = order[0], order[1:]
                box = np.clip(boxes[best], 0, (img.width, img.height) * 2)
                found.append((kind, float(score[best]), tuple(float(v) for v in box)))
                low = np.maximum(boxes[best, :2], boxes[rest, :2])
                high = np.minimum(boxes[best, 2:], boxes[rest, 2:])
                shared = np.clip(high - low, 0, None).prod(1)
                area = (boxes[:, 2:] - boxes[:, :2]).prod(1)
                order = rest[shared / (area[best] + area[rest] - shared) < 0.5]
        return sorted(found, key=lambda f: -f[1])


class Scene:
    """Remembers what the camera saw, and says when a person or vehicle appears."""

    def __init__(self, model, zone=(0, 0, 1, 1), sure=0.45):
        self.model, self.zone, self.sure = model, tuple(zone), sure
        self.background = None
        self.recent = deque(maxlen=3)
        self.looks = 0  # how often the AI was needed

    def changed(self, img):
        """Small map of what moved since the last pictures."""
        height = max(CELL, round(MOTION_WIDTH * img.height / img.width))
        grey = np.asarray(img.convert("L").resize((MOTION_WIDTH, height), Image.Resampling.BOX), np.float32)
        if self.background is None or self.background.shape != grey.shape:
            self.background = grey
            return np.zeros(grey.shape, bool)
        change = grey - self.background
        change -= np.median(change)  # a cloud or the camera's exposure changes everything at once
        moved = np.abs(change) > CHANGE
        if moved.mean() > 0.6:  # the camera switched to night mode, or was turned
            self.background = grey
            return np.zeros(grey.shape, bool)
        self.background = self.background + 0.15 * (grey - self.background)
        return moved

    def areas(self, moved):
        """Up to 3 groups of moving cells that touch the zone, largest first, as small-map boxes."""
        rows, cols = -(-moved.shape[0] // CELL), -(-moved.shape[1] // CELL)
        padded = np.zeros((rows * CELL, cols * CELL), bool)
        padded[:moved.shape[0], :moved.shape[1]] = moved
        count = padded.reshape(rows, CELL, cols, CELL).sum((1, 3))
        waiting = {(int(r), int(c)) for r, c in np.argwhere(count >= MIN_CHANGED)}
        x0, y0, x1, y1 = self.zone
        groups = []
        while waiting:
            group, edge = [], [waiting.pop()]
            while edge:
                r, c = edge.pop()
                group.append((r, c))
                near = {(r + a, c + b) for a in REACH for b in REACH} & waiting
                waiting -= near
                edge += near
            box = (min(c for _, c in group) * CELL, min(r for r, _ in group) * CELL,
                   (max(c for _, c in group) + 1) * CELL, (max(r for r, _ in group) + 1) * CELL)
            if (box[2] > x0 * moved.shape[1] and box[0] < x1 * moved.shape[1]
                    and box[3] > y0 * moved.shape[0] and box[1] < y1 * moved.shape[0]):
                groups.append((sum(int(count[g]) for g in group), box))
        return [box for _, box in sorted(groups, reverse=True)[:3]]

    def look(self, img):
        """Moving people and vehicles in this picture that stand in the zone."""
        moved = self.changed(img)
        scale = img.width / moved.shape[1]
        dark = self.background.mean() < DARK
        found = []
        for box in self.areas(moved):
            # A square around the movement, never smaller than what the model looks at.
            side = min(max(1.8 * scale * max(box[2] - box[0], box[3] - box[1]), self.model.size), max(img.size))
            cx, cy = scale * (box[0] + box[2]) / 2, scale * (box[1] + box[3]) / 2
            left = int(min(max(cx - side / 2, 0), max(img.width - side, 0)))
            top = int(min(max(cy - side / 2, 0), max(img.height - side, 0)))
            crop = img.crop((left, top, int(min(left + side, img.width)), int(min(top + side, img.height))))
            if dark:  # by day this would only invent things in flat areas
                crop = crop.filter(ImageFilter.GaussianBlur(NIGHT_BLUR))  # speckle hides people from the model
                crop = ImageOps.autocontrast(crop, cutoff=(1, 0.2), preserve_tone=True)
            self.looks += 1
            for kind, score, (a, b, c, d) in self.model.find(crop, min(self.sure, NIGHT_SURE) if dark else self.sure):
                place = (a + left, b + top, c + left, d + top)
                if self._in_zone(place, img.size) and self._moving(place, moved, scale):
                    found.append((kind, score, place))
        return self._once(found)

    @staticmethod
    def _once(found):
        """Two cut-outs can show the same object: keep the best box."""
        kept = []
        for kind, score, box in sorted(found, key=lambda f: -f[1]):
            def covered(other):
                w = min(box[2], other[2]) - max(box[0], other[0])
                h = min(box[3], other[3]) - max(box[1], other[1])
                size = min((b[2] - b[0]) * (b[3] - b[1]) for b in (box, other))
                return w > 0 and h > 0 and w * h > 0.6 * size
            if not any(kind == k and covered(b) for k, _, b in kept):
                kept.append((kind, score, box))
        return kept

    def _in_zone(self, box, size):
        x, y = (box[0] + box[2]) / 2 / size[0], box[3] / size[1]  # where it touches the ground
        return self.zone[0] <= x <= self.zone[2] and self.zone[1] <= min(y, 0.999) <= self.zone[3]

    @staticmethod
    def _moving(box, moved, scale):
        a, b, c, d = (v / scale for v in box)
        part = moved[int(b):int(d) + 1, int(a):int(c) + 1]
        return part.size > 0 and part.mean() >= MOVED_PART

    def confirmed(self, img):
        """What is certain, or was also in one of the two pictures before."""
        found = self.look(img)
        kinds = {kind for kind, _, _ in found}
        sure = {k for k in kinds if any(k in earlier for earlier in list(self.recent)[-2:])}
        self.recent.append(kinds)
        sure |= {kind for kind, score, _ in found if score >= CERTAIN}
        return [f for f in found if f[0] in sure]
