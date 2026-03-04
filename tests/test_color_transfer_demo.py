from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from color_transfer_demo import build_preview_grid, color_transfer_ccs, color_transfer_histogram, postprocess_to_uint8


def test_color_transfer_preserves_shape_and_finite_values() -> None:
    rng = np.random.default_rng(42)
    source = rng.integers(0, 256, size=(32, 48, 3), dtype=np.uint8)
    target = rng.integers(0, 256, size=(24, 40, 3), dtype=np.uint8)

    result = color_transfer_ccs(source, target, eps=1e-6)

    assert result.shape == source.shape
    assert np.isfinite(result).all()

    uint8_result = postprocess_to_uint8(result, mode="clip")
    assert uint8_result.dtype == np.uint8
    assert uint8_result.shape == source.shape


def test_color_transfer_is_deterministic_for_same_inputs() -> None:
    rng = np.random.default_rng(7)
    source = rng.integers(0, 256, size=(16, 20, 3), dtype=np.uint8)
    target = rng.integers(0, 256, size=(18, 14, 3), dtype=np.uint8)

    out_a = color_transfer_ccs(source, target, eps=1e-6)
    out_b = color_transfer_ccs(source, target, eps=1e-6)

    np.testing.assert_allclose(out_a, out_b, rtol=0.0, atol=0.0)


def test_degenerate_target_and_mismatched_sizes_do_not_crash() -> None:
    rng = np.random.default_rng(123)
    source = rng.integers(0, 256, size=(30, 44, 3), dtype=np.uint8)
    target = np.full((12, 19, 3), 128, dtype=np.uint8)

    result = color_transfer_ccs(source, target, eps=1e-6)
    result_uint8 = postprocess_to_uint8(result, mode="percentile", percentile_low=1.0, percentile_high=99.0)
    preview = build_preview_grid(source, target, result_uint8)

    assert result_uint8.shape == source.shape
    assert preview.ndim == 3 and preview.shape[2] == 3
    assert np.isfinite(result).all()


def test_histogram_method_preserves_shape_and_finite_values() -> None:
    rng = np.random.default_rng(99)
    source = rng.integers(0, 256, size=(21, 37, 3), dtype=np.uint8)
    target = rng.integers(0, 256, size=(12, 16, 3), dtype=np.uint8)

    result = color_transfer_histogram(source, target)
    result_u8 = postprocess_to_uint8(result, mode="clip")

    assert result.shape == source.shape
    assert result_u8.shape == source.shape
    assert result_u8.dtype == np.uint8
    assert np.isfinite(result).all()
