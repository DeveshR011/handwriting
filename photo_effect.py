"""Make a rendered handwriting PDF look like phone-camera photos of the pages.

Each page is rasterised and then put through what a photo of a notebook page
goes through: the paper is not flat (a gentle bulge and a curl into the
binding), the phone is not square to it (a slight tilt and turn), the room
light is uneven and dimmer than a printer's white (a warm cast, one side
brighter, darker corners, the shadow of the gutter), the paper has grain, the
ink is not evenly dark, and the camera softens, sharpens, adds sensor noise
and saves a JPEG. The result is a PDF of page images, like a scanner app
makes: the text is no longer selectable.

Everything random comes from the seed, so the same seed gives the same photo.
"""
import io
import math
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

DPI = 150
JPEG_QUALITY = 80


def smooth_noise(rng, shape, cells):
    """Soft blotches in [-1, 1]: random values on a coarse grid, smoothly enlarged."""
    h, w = shape
    rows, cols = max(2, round(cells * h / w)), max(2, cells)
    grid = rng.uniform(-1, 1, (rows, cols)).astype(np.float32)
    image = Image.fromarray(grid).resize((w, h), Image.BICUBIC)
    return np.clip(np.asarray(image), -1, 1)


def homography(src, dst):
    """3x3 matrix mapping the four points src onto dst."""
    rows = []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    a = np.array(rows, dtype=np.float64)
    h = np.linalg.solve(a[:, :8], a[:, 8])
    return np.append(h, 1).reshape(3, 3)


def sample(image, sx, sy):
    """Bilinear sample of image (H x W x C) at source coordinates sx, sy."""
    h, w = image.shape[:2]
    sx = np.clip(sx, 0, w - 1.001)
    sy = np.clip(sy, 0, h - 1.001)
    x0, y0 = sx.astype(np.int32), sy.astype(np.int32)
    fx, fy = (sx - x0)[..., None], (sy - y0)[..., None]
    top = image[y0, x0] * (1 - fx) + image[y0, x0 + 1] * fx
    bottom = image[y0 + 1, x0] * (1 - fx) + image[y0 + 1, x0 + 1] * fx
    return top * (1 - fy) + bottom * fy


def photograph(page: Image.Image, seed: int) -> Image.Image:
    """One page image -> how a phone photo of that page looks."""
    rng = np.random.default_rng(seed)
    pick = lambda low, high: float(rng.uniform(low, high))
    img = np.asarray(page.convert('RGB'), dtype=np.float32) / 255
    h, w = img.shape[:2]

    # The ink: a pen does not lay down an even line. Darker overall than the
    # rendered colour, and a little uneven across the page.
    paper = np.percentile(img.reshape(-1, 3), 90, axis=0)
    darkness = np.clip(1 - img / paper, 0, 1)
    pressure = 1.05 + 0.10 * smooth_noise(rng, (h, w), 7)[..., None]
    img = paper * (1 - np.clip(darkness * pressure, 0, 1))
    # Ink soaks a little into the paper.
    soft = np.asarray(Image.fromarray((img * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(0.6)), dtype=np.float32) / 255
    img = np.minimum(img, 0.55 * img + 0.45 * soft)

    # Paper grain: faint blotches and fibres.
    grain = (0.018 * smooth_noise(rng, (h, w), 18) + 0.010 * smooth_noise(rng, (h, w), 160)
             + 0.008 * rng.standard_normal((h, w)).astype(np.float32))
    img = img * (1 + grain[..., None])

    # Where each pixel of the photo looks on the page: a slight tilt and turn
    # of the phone, a gentle bulge of the paper and a curl into the binding.
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = xs / w, ys / h
    # The photo is cropped a little inside the page, so the tilt never shows
    # past the paper's edge (the page's own margins are blank paper).
    half_w, half_h = w / 2 * 0.955, h / 2 * 0.955
    k = pick(-0.007, 0.007) * w   # the top of the page seen wider (or narrower) than the bottom
    s = pick(-0.005, 0.005) * h   # the left side seen taller (or shorter) than the right
    turn = math.radians(pick(-0.6, 0.6))
    cx, cy = w / 2 + pick(-0.006, 0.006) * w, h / 2 + pick(-0.006, 0.006) * h
    quad = [(cx + x * math.cos(turn) - y * math.sin(turn), cy + x * math.sin(turn) + y * math.cos(turn))
            for x, y in [(-half_w - k, -half_h - s), (half_w + k, -half_h + s),
                         (half_w - k, half_h - s), (-half_w + k, half_h + s)]]
    m = homography([(0, 0), (w, 0), (w, h), (0, h)], quad)
    d = m[2, 0] * xs + m[2, 1] * ys + m[2, 2]
    sx = (m[0, 0] * xs + m[0, 1] * ys + m[0, 2]) / d
    sy = (m[1, 0] * xs + m[1, 1] * ys + m[1, 2]) / d
    bow = float(rng.choice([-1, 1]))       # which way the paper bulges
    bulge = pick(0.003, 0.006) * h * (1 - (2 * u - 1) ** 2) * bow
    curl = np.exp(-u / 0.05)                # the page lifts into the binding on the left
    sy += bulge + 0.006 * h * curl * (v - 0.5)
    sx -= 0.012 * w * curl
    img = sample(img, sx, sy)

    # The light: dimmer and warmer than paper white, brighter towards one
    # side, darker in the corners, the gutter in shadow, and the bulge shaded
    # where it turns away from the light.
    angle = pick(0, 2 * math.pi)
    side = (u - 0.5) * math.cos(angle) + (v - 0.5) * math.sin(angle)
    light = pick(0.80, 0.86) * (1 + pick(0.10, 0.16) * side)
    light *= 1 - 0.22 * (((u - 0.5) ** 2 + (v - 0.5) ** 2) / 0.5) ** 1.3
    light *= 1 - 0.20 * np.exp(-u / 0.07) - 0.05 * np.exp(-(1 - u) / 0.03)
    light *= 1 + 0.04 * smooth_noise(rng, (h, w), 3)
    light *= 1 - 0.05 * (2 * u - 1) * bow
    warm = np.array([1.0, 0.965, 0.885], dtype=np.float32) * np.array(
        [1, 1, pick(0.97, 1.03)], dtype=np.float32)
    img = img * light[..., None] * warm

    # The camera: a slightly soft lens, then the phone's sharpening, a
    # contrast curve, sensor noise (more in the darker parts) and a JPEG.
    img = np.clip(img, 0, 1) ** 1.08
    picture = Image.fromarray((img * 255 + 0.5).astype(np.uint8))
    picture = picture.filter(ImageFilter.GaussianBlur(0.7))
    picture = picture.filter(ImageFilter.UnsharpMask(radius=2, percent=70, threshold=2))
    img = np.asarray(picture, dtype=np.float32) / 255
    luma = img.mean(axis=2, keepdims=True)
    noise = rng.standard_normal((h, w, 1)).astype(np.float32) * 0.011
    noise = noise + rng.standard_normal((h, w, 3)).astype(np.float32) * 0.004
    img = img + noise * (1.4 - luma)
    return Image.fromarray((np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8))


def photograph_pdf(source, output, seed=1, dpi=DPI, quality=JPEG_QUALITY):
    """Write output: the pages of source as phone photos (output may be source)."""
    with pymupdf.open(source) as doc:
        rects = [page.rect for page in doc]
        images = []
        for page in doc:
            pixmap = page.get_pixmap(dpi=dpi, alpha=False)
            images.append(Image.frombytes('RGB', (pixmap.width, pixmap.height), pixmap.samples))

    def shoot(number):
        buffer = io.BytesIO()
        photograph(images[number], seed * 1009 + number).save(
            buffer, 'JPEG', quality=quality, optimize=True)
        return buffer.getvalue()

    # numpy and Pillow do the work outside the GIL, so pages develop in
    # parallel; a few at a time keeps the memory use modest.
    with ThreadPoolExecutor(max_workers=min(3, os.cpu_count() or 1)) as pool:
        jpegs = list(pool.map(shoot, range(len(images))))
    result = pymupdf.open()
    for rect, jpeg in zip(rects, jpegs):
        result.new_page(width=rect.width, height=rect.height).insert_image(
            pymupdf.Rect(0, 0, rect.width, rect.height), stream=jpeg)
    output = Path(output)
    with tempfile.NamedTemporaryFile(suffix='.pdf', dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        result.save(temporary, garbage=3, deflate=True)
        result.close()
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
