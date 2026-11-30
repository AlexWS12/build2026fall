"""Effects: each one hides its rectangle, even at strength 0, and leaves the rest alone."""

import numpy as np
import pytest

from vibe.contract import Effect
from vibe.render.effects import (
    PIXELATE_BLOCKS,
    _blur,
    _upsample_bilinear,
    apply_effect,
    blur_factor,
)

MAD_LIMIT = 1.0
"""Mean absolute difference, in 0-255 levels, between the reduced and the full-resolution blur
of the smooth test picture. Measured on the dev machine (Windows, Intel i5-12450H): 0.10 to 0.76
across strengths 0, 0.5 and 1 (largest pixel difference 4 levels)."""

RECT = (40, 30, 200, 150)  # 160 × 120 px


def noise(height: int = 240, width: int = 320, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (height, width, 3), dtype=np.uint8)


def detail(image: np.ndarray) -> float:
    """Mean difference between neighbouring pixels: high for texture, low once blurred."""
    a = image.astype(np.float64)
    return float(np.abs(np.diff(a, axis=0)).mean() + np.abs(np.diff(a, axis=1)).mean())


def inside(image: np.ndarray) -> np.ndarray:
    x1, y1, x2, y2 = RECT
    return image[y1:y2, x1:x2]


def outside_mask(image: np.ndarray) -> np.ndarray:
    mask = np.ones(image.shape[:2], dtype=bool)
    x1, y1, x2, y2 = RECT
    mask[y1:y2, x1:x2] = False
    return mask


def apply(effect: Effect, image: np.ndarray) -> np.ndarray:
    out = image.copy()
    apply_effect(out, RECT, effect)
    return out


@pytest.mark.parametrize("kind", ["blur", "pixelate", "box"])
def test_only_the_rectangle_changes(kind: str) -> None:
    image = noise()
    out = apply(Effect(type=kind), image)
    keep = outside_mask(image)
    assert np.array_equal(out[keep], image[keep])
    assert not np.array_equal(inside(out), inside(image))


def test_box_is_solid_black() -> None:
    assert not inside(apply(Effect(type="box"), noise())).any()


@pytest.mark.parametrize("strength", [0.0, None, 1.0])
def test_blur_removes_detail_even_at_strength_0(strength: float | None) -> None:
    image = noise()
    out = apply(Effect(type="blur", strength=strength), image)
    assert detail(inside(out)) < 0.1 * detail(inside(image))


def test_stronger_blur_removes_more() -> None:
    image = noise()
    light = detail(inside(apply(Effect(type="blur", strength=0.0), image)))
    strong = detail(inside(apply(Effect(type="blur", strength=1.0), image)))
    assert strong < light


@pytest.mark.parametrize("strength", [0.0, None, 1.0])
def test_pixelate_makes_flat_blocks(strength: float | None) -> None:
    out = inside(apply(Effect(type="pixelate", strength=strength), noise()))
    # Count runs of equal colour along the shorter side (120 px): at most PIXELATE_BLOCKS[0].
    column = out[:, 0, 0]
    runs = 1 + int(np.count_nonzero(np.diff(column.astype(int))))
    assert 2 <= runs <= PIXELATE_BLOCKS[0]
    # Inside a block every pixel has the same colour.
    assert len(np.unique(out[:5, :5].reshape(-1, 3), axis=0)) == 1


def test_stronger_pixelate_has_bigger_blocks() -> None:
    def blocks(strength: float) -> int:
        column = inside(apply(Effect(type="pixelate", strength=strength), noise()))[:, 0, 0]
        return 1 + int(np.count_nonzero(np.diff(column.astype(int))))

    assert blocks(1.0) < blocks(0.0)


def test_flat_colour_stays_the_same_colour() -> None:
    image = np.full((240, 320, 3), 77, dtype=np.uint8)
    for kind in ("blur", "pixelate"):
        assert np.array_equal(apply(Effect(type=kind), image), image)


@pytest.mark.parametrize("kind", ["blur", "pixelate", "box"])
def test_effects_are_deterministic(kind: str) -> None:
    image = noise(seed=3)
    assert np.array_equal(apply(Effect(type=kind), image), apply(Effect(type=kind), image))


@pytest.mark.parametrize("rect", [(5, 5, 5, 50), (5, 5, 50, 5)])
def test_empty_rectangle_changes_nothing(rect: tuple[int, int, int, int]) -> None:
    image = noise()
    out = image.copy()
    apply_effect(out, rect, Effect(type="box"))
    assert np.array_equal(out, image)


@pytest.mark.parametrize("kind", ["blur", "pixelate"])
def test_tiny_rectangles_work(kind: str) -> None:
    image = noise()
    out = image.copy()
    apply_effect(out, (10, 10, 11, 12), Effect(type=kind))  # 1 × 2 px
    assert out.shape == image.shape


# --- the reduced-resolution blur (F-53) ----------------------------------------------------


def old_blur(region: np.ndarray, strength: float) -> np.ndarray:
    """The blur before F-53: three separable box blurs in float64 at full resolution. Kept here
    as the reference the new blur is measured against."""

    def box_rows(a: np.ndarray, radius: int) -> np.ndarray:
        padded = np.pad(a, ((radius + 1, radius), (0, 0), (0, 0)), mode="edge")
        sums = np.cumsum(padded, axis=0)
        width = 2 * radius + 1
        return (sums[width:] - sums[:-width]) / width

    h, w = region.shape[:2]
    radius = max(2, round(min(h, w) * (0.2 + 0.3 * strength)))
    out = region.astype(np.float64)
    for _ in range(3):
        out = box_rows(out, radius)
        out = box_rows(out.transpose(1, 0, 2), radius).transpose(1, 0, 2)
    return np.clip(np.rint(out), 0, 255).astype(region.dtype)


def smooth(height: int = 540, width: int = 960) -> np.ndarray:
    """A picture with broad shapes and gentle gradients: what a blur should barely change."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    r = 128 + 60 * np.sin(x / 70) * np.cos(y / 55) + 30 * np.sin((x + y) / 110)
    image = np.stack([r, 0.8 * r + 20, 255 - r], axis=-1)
    return np.clip(image, 0, 255).astype(np.uint8)


@pytest.mark.parametrize("strength", [0.0, 0.5, 1.0])
def test_reduced_blur_is_close_to_the_full_resolution_blur(strength: float) -> None:
    image = smooth()
    region = image[100:500, 100:700]  # 400 × 600 px: blurred at 1/8 scale
    new = _blur(region, strength)
    mad = np.abs(new.astype(np.float64) - old_blur(region, strength)).mean()
    assert mad < MAD_LIMIT, f"mean absolute difference {mad:.3f}"


def test_blur_factor_keeps_large_regions_near_the_small_side() -> None:
    assert blur_factor(40) == 1  # small regions stay at full resolution
    assert blur_factor(70) == 1
    assert blur_factor(200) == 4  # a 720p person box is blurred as 50 px
    assert 32 <= 200 // blur_factor(200) <= 64
    assert 32 <= 400 // blur_factor(400) <= 64


@pytest.mark.parametrize("strength", [0.0, 1.0])
def test_reduced_blur_output_is_uint8_and_the_region_shape(strength: float) -> None:
    region = smooth()[:300, :420]  # 300 × 420, the reduced path
    out = _blur(region, strength)
    assert out.shape == region.shape
    assert out.dtype == np.uint8


def test_upsampling_a_constant_image_gives_the_same_constant() -> None:
    small = np.full((5, 7, 3), 99.0, dtype=np.float32)
    out = _upsample_bilinear(small, 33, 50, 7)
    assert out.shape == (33, 50, 3)
    assert np.allclose(out, 99.0)


def test_upsampling_is_a_linear_ramp_between_block_centres() -> None:
    # Two blocks of width 4 side by side, values 0 and 100. Block centres sit at pixels 1.5 and
    # 5.5, so pixel 2 is an eighth of the way from the first to the second: 100 / 8 = 12.5.
    small = np.array([[[0.0, 0, 0], [100.0, 100, 100]]], dtype=np.float32)
    out = _upsample_bilinear(small, 1, 8, 4)
    assert out[0, 2, 0] == pytest.approx(12.5)
    assert out[0, 0, 0] == 0.0  # held at the first block, not extrapolated
    assert out[0, 7, 0] == 100.0  # and at the last


def test_reduced_blur_uses_only_pixels_inside_the_region() -> None:
    image = noise(360, 480, seed=5)
    rect = (100, 60, 400, 300)  # 300 × 240: reduced path
    x1, y1, x2, y2 = rect
    changed = image.copy()
    outside = np.ones(image.shape[:2], dtype=bool)
    outside[y1:y2, x1:x2] = False
    changed[outside] = 255 - changed[outside]  # change only what is outside the rectangle
    a, b = image.copy(), changed
    apply_effect(a, rect, Effect(type="blur"))
    apply_effect(b, rect, Effect(type="blur"))
    assert np.array_equal(a[y1:y2, x1:x2], b[y1:y2, x1:x2])


def test_large_region_blur_is_deterministic() -> None:
    region = noise(300, 420, seed=9)
    assert np.array_equal(_blur(region, 0.3), _blur(region, 0.3))


@pytest.mark.parametrize("strength", [0.0, 0.5, 1.0])
def test_reduced_blur_removes_at_least_as_much_detail_as_the_full_resolution_blur(
    strength: float,
) -> None:
    # On noise the reduced blur averages blocks first, so it leaves less detail than the full
    # blur, never more. The bound is the direction that matters: fail closed, not soft.
    region = noise(300, 420, seed=11)  # textured, on the reduced path
    reduced, full = detail(_blur(region, strength)), detail(old_blur(region, strength))
    assert reduced <= full, f"detail {reduced:.4f} vs full-resolution {full:.4f}"
