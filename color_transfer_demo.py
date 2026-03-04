#!/usr/bin/env python3
"""Color transfer demo in correlated RGB color space."""

from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import cv2
import numpy as np

CHANNELS = ("b", "g", "r")


def color_transfer_ccs(source: np.ndarray, target: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """Transfer source colors to match target color statistics in correlated RGB space."""
    if source.ndim != 3 or target.ndim != 3 or source.shape[2] != 3 or target.shape[2] != 3:
        raise ValueError("source and target must be HxWx3 images")
    if eps <= 0:
        raise ValueError("eps must be > 0")

    rgb_s = np.reshape(source, (-1, 3)).T.astype(np.float64)
    rgb_t = np.reshape(target, (-1, 3)).T.astype(np.float64)

    mean_s = np.mean(rgb_s, axis=1)
    mean_t = np.mean(rgb_t, axis=1)

    cov_s = np.cov(rgb_s)
    cov_t = np.cov(rgb_t)

    u_s, a_s, _ = np.linalg.svd(cov_s)
    u_t, a_t, _ = np.linalg.svd(cov_t)

    # Regularize eigenvalues to avoid instability in inverse square root scaling.
    a_s = np.maximum(a_s, eps)
    a_t = np.maximum(a_t, eps)

    rgbh_s = np.vstack((rgb_s, np.ones((1, rgb_s.shape[1]), dtype=np.float64)))

    t_t = np.eye(4, dtype=np.float64)
    t_t[:3, 3] = mean_t
    t_s = np.eye(4, dtype=np.float64)
    t_s[:3, 3] = -mean_s

    r_t = np.block([[u_t, np.zeros((3, 1), dtype=np.float64)], [np.zeros((1, 3), dtype=np.float64), 1]])
    r_s = np.block([[np.linalg.inv(u_s), np.zeros((3, 1), dtype=np.float64)], [np.zeros((1, 3), dtype=np.float64), 1]])

    s_t = np.diag(np.sqrt(a_t).tolist() + [1])
    s_s = np.diag(np.power(a_s, -0.5).tolist() + [1])

    rgbh_e = t_t @ r_t @ s_t @ s_s @ r_s @ t_s @ rgbh_s
    rgb_e = rgbh_e[:3, :]
    return np.reshape(rgb_e.T, source.shape)


def histogram_match_channel(source_channel: np.ndarray, target_channel: np.ndarray) -> np.ndarray:
    """Match one channel histogram using cumulative distribution mapping."""
    _s_values, bin_idx, s_counts = np.unique(source_channel, return_inverse=True, return_counts=True)
    t_values, t_counts = np.unique(target_channel, return_counts=True)

    s_quantiles = np.cumsum(s_counts).astype(np.float64)
    s_quantiles /= s_quantiles[-1]
    t_quantiles = np.cumsum(t_counts).astype(np.float64)
    t_quantiles /= t_quantiles[-1]

    mapped_values = np.interp(s_quantiles, t_quantiles, t_values)
    return mapped_values[bin_idx].reshape(source_channel.shape)


def color_transfer_histogram(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Per-channel histogram matching baseline."""
    if source.ndim != 3 or target.ndim != 3 or source.shape[2] != 3 or target.shape[2] != 3:
        raise ValueError("source and target must be HxWx3 images")

    source_u8 = source.astype(np.uint8)
    target_u8 = target.astype(np.uint8)
    matched = np.empty_like(source_u8, dtype=np.float64)
    for ch in range(3):
        matched[..., ch] = histogram_match_channel(source_u8[..., ch], target_u8[..., ch])
    return matched


def postprocess_to_uint8(
    image: np.ndarray,
    mode: str = "minmax",
    percentile_low: float = 1.0,
    percentile_high: float = 99.0,
) -> np.ndarray:
    """Convert float result to uint8 with selectable post-processing."""
    img = image.astype(np.float64)

    if mode == "clip":
        return np.clip(img, 0, 255).astype(np.uint8)

    if mode == "minmax":
        lo = float(np.min(img))
        hi = float(np.max(img))
    elif mode == "percentile":
        if not (0.0 <= percentile_low < percentile_high <= 100.0):
            raise ValueError("percentile bounds must satisfy 0 <= low < high <= 100")
        lo = float(np.percentile(img, percentile_low))
        hi = float(np.percentile(img, percentile_high))
    else:
        raise ValueError(f"Unsupported postprocess mode: {mode}")

    if hi <= lo:
        return np.zeros_like(img, dtype=np.uint8)

    img = (img - lo) / (hi - lo)
    return (img * 255).clip(0, 255).astype(np.uint8)


def resize_to_height(image: np.ndarray, target_height: int) -> np.ndarray:
    """Resize image to target height while preserving aspect ratio."""
    h, w = image.shape[:2]
    if h == target_height:
        return image
    scale = target_height / float(h)
    target_width = max(1, int(round(w * scale)))
    return cv2.resize(image, (target_width, target_height), interpolation=cv2.INTER_AREA)


def build_preview_grid(source: np.ndarray, target: np.ndarray, result: np.ndarray) -> np.ndarray:
    """Build a side-by-side preview image for source, target, and result."""
    preview_height = min(source.shape[0], target.shape[0], result.shape[0])
    source_preview = resize_to_height(source, preview_height)
    target_preview = resize_to_height(target, preview_height)
    result_preview = resize_to_height(result, preview_height)
    return np.hstack([source_preview, target_preview, result_preview])


def image_channel_stats(image: np.ndarray, prefix: str) -> dict[str, float]:
    """Compute per-channel mean/std stats for BGR image."""
    reshaped = image.reshape(-1, 3).astype(np.float64)
    means = np.mean(reshaped, axis=0)
    stds = np.std(reshaped, axis=0)
    stats: dict[str, float] = {}
    for i, name in enumerate(CHANNELS):
        stats[f"{prefix}_mean_{name}"] = float(means[i])
        stats[f"{prefix}_std_{name}"] = float(stds[i])
    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Color transfer demo runner.")
    parser.add_argument(
        "--method",
        choices=["ccs", "histogram"],
        default="ccs",
        help="Color transfer method: correlated color space (ccs) or per-channel histogram matching.",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path("files."),
        help="Directory containing source*.jpg and target*.jpg pairs (default: files.)",
    )
    parser.add_argument(
        "--pairs",
        type=int,
        default=4,
        help="Number of pairs to process in pair mode: source.jpg/target.jpg plus _1.._(pairs-1).",
    )
    parser.add_argument("--source", type=Path, default=None, help="Single source image path.")
    parser.add_argument("--target", type=Path, default=None, help="Single target image path.")
    parser.add_argument(
        "--save-dir",
        "--save",
        dest="save_dir",
        type=Path,
        default=None,
        help="Optional output directory. Saves as result.jpg, result_1.jpg, ...",
    )
    parser.add_argument(
        "--save-preview-grid",
        type=Path,
        default=None,
        help="Optional output directory for side-by-side preview grids (preview*.jpg).",
    )
    parser.add_argument(
        "--postprocess",
        choices=["minmax", "clip", "percentile"],
        default="minmax",
        help="Result post-processing mode before uint8 conversion.",
    )
    parser.add_argument(
        "--percentile-low",
        type=float,
        default=1.0,
        help="Low percentile for percentile postprocess mode.",
    )
    parser.add_argument(
        "--percentile-high",
        type=float,
        default=99.0,
        help="High percentile for percentile postprocess mode.",
    )
    parser.add_argument("--eps", type=float, default=1e-6, help="Eigenvalue regularization epsilon.")
    parser.add_argument(
        "--metrics-file",
        type=Path,
        default=None,
        help="Optional metrics output path (.json or .csv).",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Display side-by-side source/target/result windows with OpenCV.",
    )
    return parser.parse_args()


def build_suffix(index: int) -> str:
    return "" if index == 0 else f"_{index}"


def resolve_pairs(args: argparse.Namespace) -> list[tuple[Path, Path, str]]:
    """Return list of (source_path, target_path, suffix) pairs to process."""
    using_single_pair = args.source is not None or args.target is not None
    if using_single_pair:
        if args.source is None or args.target is None:
            raise ValueError("--source and --target must be provided together")
        return [(args.source, args.target, "")]

    if args.pairs < 1:
        raise ValueError("--pairs must be >= 1")

    pairs: list[tuple[Path, Path, str]] = []
    for i in range(args.pairs):
        suffix = build_suffix(i)
        pairs.append((args.base_dir / f"source{suffix}.jpg", args.base_dir / f"target{suffix}.jpg", suffix))
    return pairs


def write_metrics(rows: list[dict[str, float | int | str]], output_path: Path) -> None:
    """Write metrics rows to JSON or CSV."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = output_path.suffix.lower()

    if suffix == ".json":
        output_path.write_text(json.dumps(rows, indent=2))
        return

    if suffix == ".csv":
        fieldnames: list[str] = []
        seen: set[str] = set()
        for row in rows:
            for key in row.keys():
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)

        with output_path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return

    raise ValueError("metrics file extension must be .json or .csv")


def main() -> None:
    args = parse_args()
    pairs = resolve_pairs(args)

    if args.save_dir is not None:
        args.save_dir.mkdir(parents=True, exist_ok=True)
    if args.save_preview_grid is not None:
        args.save_preview_grid.mkdir(parents=True, exist_ok=True)

    metric_rows: list[dict[str, float | int | str]] = []

    for idx, (source_path, target_path, suffix) in enumerate(pairs, start=1):
        source_image = cv2.imread(str(source_path))
        target_image = cv2.imread(str(target_path))
        if source_image is None or target_image is None:
            raise FileNotFoundError(f"Missing input image(s): {source_path} or {target_path}")

        start = time.perf_counter()
        if args.method == "ccs":
            result_float = color_transfer_ccs(source_image, target_image, eps=args.eps)
        else:
            result_float = color_transfer_histogram(source_image, target_image)
        runtime_ms = (time.perf_counter() - start) * 1000.0

        result_image = postprocess_to_uint8(
            result_float,
            mode=args.postprocess,
            percentile_low=args.percentile_low,
            percentile_high=args.percentile_high,
        )

        print(f"Processed pair {idx}/{len(pairs)}: {source_path.name} + {target_path.name} ({runtime_ms:.2f} ms)")

        if args.save_dir is not None:
            output_path = args.save_dir / f"result{suffix}.jpg"
            ok = cv2.imwrite(str(output_path), result_image)
            if not ok:
                raise RuntimeError(f"Failed to write output file: {output_path}")
            print(f"Saved: {output_path}")

        preview = build_preview_grid(source_image, target_image, result_image)

        if args.save_preview_grid is not None:
            preview_path = args.save_preview_grid / f"preview{suffix}.jpg"
            ok = cv2.imwrite(str(preview_path), preview)
            if not ok:
                raise RuntimeError(f"Failed to write preview grid: {preview_path}")
            print(f"Saved preview: {preview_path}")

        if args.show:
            cv2.imshow(f"Color Transfer {suffix or 'single'}", preview)

        row: dict[str, float | int | str] = {
            "index": idx,
            "source": str(source_path),
            "target": str(target_path),
            "source_height": int(source_image.shape[0]),
            "source_width": int(source_image.shape[1]),
            "target_height": int(target_image.shape[0]),
            "target_width": int(target_image.shape[1]),
            "runtime_ms": round(runtime_ms, 4),
            "method": args.method,
            "postprocess": args.postprocess,
            "eps": args.eps,
        }
        row.update(image_channel_stats(source_image, "source"))
        row.update(image_channel_stats(target_image, "target"))
        row.update(image_channel_stats(result_image, "result"))
        metric_rows.append(row)

    if args.metrics_file is not None:
        write_metrics(metric_rows, args.metrics_file)
        print(f"Saved metrics: {args.metrics_file}")

    if args.show:
        print("Press any key in an image window to close.")
        cv2.waitKey(0)
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
