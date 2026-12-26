"""Looks at one photo: thumbnail, sky colour, and whether it is usable. Needs Pillow."""
from PIL import Image, ImageStat

TOO_DARK = 45  # average brightness, 0 to 255
THUMB = (480, 480)


def sky_color(img):
    """Average colour of the top third: shows the light at that moment."""
    top = img.crop((0, 0, img.width, max(1, img.height // 3)))
    return "#%02x%02x%02x" % tuple(round(v) for v in ImageStat.Stat(top).mean[:3])


def inspect(source):
    """(size, brightness, flag, sky colour, thumbnail) of a path or open file."""
    try:
        with Image.open(source) as img:
            size = img.size
            img.draft("RGB", (960, 960))
            img = img.convert("RGB")
            img.thumbnail(THUMB)
        brightness = ImageStat.Stat(img.convert("L")).mean[0]
        return size, brightness, "dark" if brightness < TOO_DARK else None, sky_color(img), img
    except Exception:  # damaged file: list it, but keep it out of videos
        return (None, None), None, "unreadable", None, None
