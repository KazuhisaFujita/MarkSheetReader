from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import cv2
import pymupdf
import numpy as np
from pdf2image import convert_from_path
from pdf2image.exceptions import PDFInfoNotInstalledError

from .utils import append_jsonl, ensure_dir, read_yaml, sha256_file, utc_now_iso, write_csv, write_json


@dataclass
class ExtractConfig:
    warp_size: Tuple[int, int]
    threshold_method: str
    threshold_value: int
    adaptive_block_size: int
    adaptive_c: int
    morphology_enable: bool
    morphology_kernel: int
    morphology_iterations: int
    min_fill: float
    min_diff: float
    multi_min_fill: float
    id_min_fill: float
    id_min_diff: float
    id_multi_min_fill: float
    alignment_error_max: float
    reference_diff_threshold: int


def _load_config(path: Path) -> ExtractConfig:
    cfg = read_yaml(path)
    return ExtractConfig(
        warp_size=tuple(cfg["warp_size"]),
        threshold_method=cfg["threshold_method"],
        threshold_value=cfg["threshold_value"],
        adaptive_block_size=cfg["adaptive_block_size"],
        adaptive_c=cfg["adaptive_c"],
        morphology_enable=cfg["morphology"]["enable"],
        morphology_kernel=cfg["morphology"]["kernel_size"],
        morphology_iterations=cfg["morphology"]["iterations"],
        min_fill=cfg["decision"]["min_fill"],
        min_diff=cfg["decision"]["min_diff"],
        multi_min_fill=cfg["decision"]["multi_min_fill"],
        id_min_fill=cfg["id_decision"]["min_fill"],
        id_min_diff=cfg["id_decision"]["min_diff"],
        id_multi_min_fill=cfg["id_decision"]["multi_min_fill"],
        alignment_error_max=cfg["alignment_error_max"],
        reference_diff_threshold=cfg.get("reference_diff_threshold", 24),
    )


def _load_reference_blue(template_path: Path, warp_size: Tuple[int, int]) -> Optional[np.ndarray]:
    reference_pdf = template_path.with_name("marksheet.pdf")
    if not reference_pdf.exists():
        return None

    warp_w, warp_h = warp_size
    with pymupdf.open(reference_pdf) as document:
        if len(document) == 0:
            return None
        page = document[0]
        scale_x = warp_w / page.rect.width
        scale_y = warp_h / page.rect.height
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale_x, scale_y), alpha=False)
        samples = np.frombuffer(pixmap.samples, dtype=np.uint8)
        image = samples.reshape(pixmap.height, pixmap.width, pixmap.n)

    if pixmap.n == 1:
        bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    else:
        bgr = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)

    if bgr.shape[:2] != (warp_h, warp_w):
        bgr = cv2.resize(bgr, (warp_w, warp_h), interpolation=cv2.INTER_LINEAR)
    return bgr[:, :, 0]


def _iter_input_pages(input_path: Path) -> Iterable[Tuple[np.ndarray, str, Optional[int]]]:
    if input_path.is_dir():
        for path in sorted(input_path.iterdir()):
            if path.suffix.lower() == ".pdf":
                yield from _iter_pdf_pages_with_fallback(path)
            elif path.suffix.lower() in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
                img = cv2.imread(str(path))
                if img is not None:
                    yield img, str(path), None
    else:
        if input_path.suffix.lower() == ".pdf":
            yield from _iter_pdf_pages_with_fallback(input_path)
        else:
            img = cv2.imread(str(input_path))
            if img is not None:
                yield img, str(input_path), None


def _iter_pdf_pages(pdf_path: Path, dpi: int = 300) -> Iterable[Tuple[np.ndarray, str, int]]:
    zoom = dpi / 72.0
    matrix = pymupdf.Matrix(zoom, zoom)

    with pymupdf.open(pdf_path) as document:
        for idx, page in enumerate(document):
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            samples = np.frombuffer(pixmap.samples, dtype=np.uint8)
            image = samples.reshape(pixmap.height, pixmap.width, pixmap.n)

            if pixmap.n == 1:
                bgr = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
            else:
                bgr = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)

            yield bgr, str(pdf_path), idx


def _iter_pdf_pages_with_fallback(pdf_path: Path, dpi: int = 300) -> Iterable[Tuple[np.ndarray, str, int]]:
    try:
        yield from _iter_pdf_pages(pdf_path, dpi=dpi)
        return
    except Exception:
        pass

    try:
        for idx, page in enumerate(convert_from_path(str(pdf_path), dpi=dpi)):
            bgr = cv2.cvtColor(np.array(page), cv2.COLOR_RGB2BGR)
            yield bgr, str(pdf_path), idx
    except PDFInfoNotInstalledError as exc:
        raise RuntimeError(
            "PDF input could not be rendered. Install PyMuPDF from requirements.txt or install Poppler for pdf2image."
        ) from exc


def _detect_aruco(image: np.ndarray, dictionary_name: str) -> Tuple[np.ndarray, np.ndarray]:
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary_name))
    detector = cv2.aruco.ArucoDetector(dictionary)

    candidates = [image]
    if image.ndim == 3 and image.shape[2] >= 3:
        candidates.append(image[:, :, 0])

    best_corners: Any = []
    best_ids: Optional[np.ndarray] = None
    best_count = -1
    for candidate in candidates:
        corners, ids, _ = detector.detectMarkers(candidate)
        count = 0 if ids is None else len(set(int(found_id) for found_id in ids.flatten()))
        if count > best_count:
            best_corners = corners
            best_ids = ids
            best_count = count

    if best_ids is None:
        return np.array([]), np.array([])
    return np.array(best_corners), best_ids.flatten()


def _marker_corners_by_id(corners: np.ndarray, ids: np.ndarray, marker_id: int) -> Optional[np.ndarray]:
    for idx, found_id in enumerate(ids):
        if int(found_id) == marker_id:
            return corners[idx].reshape(4, 2)
    return None


def _compute_homography(
    image: np.ndarray,
    template: Dict[str, Any],
    cfg: ExtractConfig,
) -> Tuple[Optional[np.ndarray], float, List[str]]:
    flags: List[str] = []
    corners, ids = _detect_aruco(image, template["aruco"]["dictionary"])
    if ids.size == 0:
        return None, 1.0, ["ARUCO_MISSING"]

    corner_ids = template["aruco"]["corner_ids"]
    dst_points: List[np.ndarray] = []
    src_points: List[np.ndarray] = []

    warp_w, warp_h = cfg.warp_size

    for key, marker_id in corner_ids.items():
        marker_corners = _marker_corners_by_id(corners, ids, marker_id)
        if marker_corners is None:
            flags.append(f"ARUCO_MISSING_{key.upper()}")
            continue
        region = template["aruco"]["regions"][key]
        x = region["x"] * warp_w
        y = region["y"] * warp_h
        w = region["w"] * warp_w
        h = region["h"] * warp_h
        dst = np.array([
            [x, y],
            [x + w, y],
            [x + w, y + h],
            [x, y + h],
        ])
        src_points.append(marker_corners)
        dst_points.append(dst)

    if len(src_points) < 4:
        return None, 1.0, ["ARUCO_INCOMPLETE"]

    src_all = np.concatenate(src_points, axis=0)
    dst_all = np.concatenate(dst_points, axis=0)

    homography, _ = cv2.findHomography(src_all, dst_all, method=0)
    if homography is None:
        return None, 1.0, ["HOMOGRAPHY_FAIL"]

    projected = cv2.perspectiveTransform(src_all.reshape(-1, 1, 2), homography).reshape(-1, 2)
    error = float(np.mean(np.linalg.norm(projected - dst_all, axis=1)))
    if error > cfg.alignment_error_max:
        flags.append("ALIGNMENT_LOW")
    return homography, error, flags


def _apply_dropout(image: np.ndarray, cfg: ExtractConfig, reference_blue: Optional[np.ndarray] = None) -> np.ndarray:
    blue = image[:, :, 0]
    if reference_blue is not None and reference_blue.shape == blue.shape:
        diff = cv2.subtract(reference_blue, blue)
        thresh = np.where(diff >= cfg.reference_diff_threshold, 0, 255).astype(np.uint8)
    elif cfg.threshold_method == "adaptive":
        block = max(3, cfg.adaptive_block_size | 1)
        thresh = cv2.adaptiveThreshold(
            blue, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, cfg.adaptive_c
        )
    else:
        _, thresh = cv2.threshold(blue, cfg.threshold_value, 255, cv2.THRESH_BINARY)

    if cfg.morphology_enable:
        kernel = np.ones((cfg.morphology_kernel, cfg.morphology_kernel), np.uint8)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel, iterations=cfg.morphology_iterations)
    return thresh


def _fill_score(binary_roi: np.ndarray) -> float:
    # White is 255, filled marks are dark (0). Higher score = more filled.
    return 1.0 - float(np.mean(binary_roi) / 255.0)


def _classify(scores: List[float], min_fill: float, min_diff: float, multi_min_fill: float) -> Tuple[str, Optional[int]]:
    if not scores:
        return "EMPTY", None
    order = np.argsort(scores)[::-1]
    top = scores[order[0]]
    second = scores[order[1]] if len(scores) > 1 else 0.0

    if top < min_fill:
        return "BLANK", None
    if second >= multi_min_fill:
        return "MULTI", None
    if (top - second) < min_diff:
        return "UNCERTAIN", None
    return "OK", int(order[0])


def _extract_region_scores(binary: np.ndarray, regions: List[Dict[str, float]], warp_size: Tuple[int, int]) -> List[float]:
    scores: List[float] = []
    warp_w, warp_h = warp_size
    for region in regions:
        x = int(region["x"] * warp_w)
        y = int(region["y"] * warp_h)
        w = int(region["w"] * warp_w)
        h = int(region["h"] * warp_h)
        roi = binary[y : y + h, x : x + w]
        if roi.size == 0:
            scores.append(0.0)
        else:
            scores.append(_fill_score(roi))
    return scores


def _annotate(image: np.ndarray, regions: List[Tuple[Dict[str, float], str]], warp_size: Tuple[int, int]) -> np.ndarray:
    annotated = image.copy()
    warp_w, warp_h = warp_size
    for region, label in regions:
        x = int(region["x"] * warp_w)
        y = int(region["y"] * warp_h)
        w = int(region["w"] * warp_w)
        h = int(region["h"] * warp_h)
        cv2.rectangle(annotated, (x, y), (x + w, y + h), (0, 0, 255), 2)
        cv2.putText(annotated, label, (x, max(10, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
    return annotated


def _flatten_extract_record(record: Dict[str, Any], question_count: int) -> List[Any]:
    row: List[Any] = [
        record.get("image_path"),
        record.get("page_index"),
        record.get("student_id"),
        ";".join(record.get("flags", [])),
    ]

    student_id_digits = record.get("student_id_digits", [])
    for digit in student_id_digits:
        row.append(digit.get("choice"))
        row.append(digit.get("status"))

    if len(student_id_digits) < 8:
        for _ in range(8 - len(student_id_digits)):
            row.extend(["", ""])

    answers = record.get("answers", [])
    for answer in answers[:question_count]:
        choice = answer.get("choice")
        row.append("" if choice is None else int(choice) + 1)
        row.append(answer.get("status"))

    if len(answers) < question_count:
        for _ in range(question_count - len(answers)):
            row.extend(["", ""])

    return row


def extract_marks(input_path: Path, template_path: Path, config_path: Path, out_dir: Path) -> None:
    ensure_dir(out_dir)
    review_dir = out_dir / "review_images"
    ensure_dir(review_dir)

    if template_path.suffix.lower() in {".yaml", ".yml"}:
        template = read_yaml(template_path)
    else:
        template = json_load(template_path)
    cfg = _load_config(config_path)
    reference_blue = _load_reference_blue(template_path, cfg.warp_size)

    extracted_path = out_dir / "extracted.jsonl"
    extracted_csv_path = out_dir / "extracted.csv"
    review_path = out_dir / "review.csv"
    run_log_path = out_dir / "run_log.json"

    for output_path in (extracted_path, extracted_csv_path, review_path, run_log_path):
        if output_path.exists():
            output_path.unlink()

    for review_image in review_dir.iterdir():
        if review_image.is_file():
            review_image.unlink()

    config_hash = sha256_file(config_path)

    review_rows: List[List[Any]] = []
    extracted_rows: List[List[Any]] = []
    total_pages = 0
    flagged_pages = 0
    question_count = int(template.get("question_count", len(template.get("question_regions", []))))

    for image, image_path, page_index in _iter_input_pages(input_path):
        total_pages += 1
        homography, alignment_error, flags = _compute_homography(image, template, cfg)
        record: Dict[str, Any] = {
            "schema_version": "1.0",
            "image_path": image_path,
            "page_index": page_index,
            "exam_id": None,
            "version": None,
            "student_id": None,
            "student_id_digits": [],
            "answers": [],
            "flags": [],
            "alignment_quality": alignment_error,
            "extract_config_hash": config_hash,
        }

        if homography is None:
            record["flags"] = flags
            append_jsonl(extracted_path, record)
            extracted_rows.append(_flatten_extract_record(record, question_count))
            review_rows.append([image_path, page_index, "ARUCO_FAIL", None, None, None])
            flagged_pages += 1
            continue

        warp_w, warp_h = cfg.warp_size
        warped = cv2.warpPerspective(image, homography, (warp_w, warp_h))
        binary = _apply_dropout(warped, cfg, reference_blue=reference_blue)

        # Student ID
        sid_digits: List[Dict[str, Any]] = []
        sid_values: List[Optional[int]] = []
        sid_flags = []
        for digit_regions in template["student_id_regions"]:
            scores = _extract_region_scores(binary, digit_regions, cfg.warp_size)
            status, choice = _classify(scores, cfg.id_min_fill, cfg.id_min_diff, cfg.id_multi_min_fill)
            sid_digits.append({"scores": scores, "status": status, "choice": choice})
            sid_values.append(choice)
            if status != "OK":
                sid_flags.append(f"ID_{status}")

        student_id = None
        if all(v is not None for v in sid_values):
            student_id = "".join(str(v) for v in sid_values)

        # Questions
        answers: List[Dict[str, Any]] = []
        question_flags = []
        for idx, q_regions in enumerate(template["question_regions"], start=1):
            scores = _extract_region_scores(binary, q_regions, cfg.warp_size)
            status, choice = _classify(scores, cfg.min_fill, cfg.min_diff, cfg.multi_min_fill)
            answers.append({"scores": scores, "status": status, "choice": choice})
            if status in {"MULTI", "UNCERTAIN"}:
                question_flags.append(f"Q{idx}_{status}")

        record["student_id_digits"] = sid_digits
        record["student_id"] = student_id
        record["answers"] = answers
        record["flags"] = flags + sid_flags + question_flags

        append_jsonl(extracted_path, record)
        extracted_rows.append(_flatten_extract_record(record, question_count))

        needs_review = bool(flags or sid_flags or question_flags)
        if needs_review:
            flagged_pages += 1
            review_rows.append([image_path, page_index, ";".join(record["flags"]), None, None, student_id])

            regions_to_mark: List[Tuple[Dict[str, float], str]] = []
            if sid_flags:
                for digit_regions in template["student_id_regions"]:
                    for region in digit_regions:
                        regions_to_mark.append((region, "ID"))
            for idx, q in enumerate(answers, start=1):
                if q["status"] in {"MULTI", "UNCERTAIN"}:
                    regions_to_mark.append((template["question_regions"][idx - 1][0], f"Q{idx}"))

            annotated = _annotate(warped, regions_to_mark, cfg.warp_size)
            review_image_path = review_dir / f"review_{total_pages:04d}.png"
            cv2.imwrite(str(review_image_path), annotated)

    extracted_header = ["image_path", "page_index", "student_id", "flags"]
    for digit_index in range(8):
        extracted_header.extend([f"id_digit_{digit_index + 1}", f"id_digit_{digit_index + 1}_status"])
    for question_index in range(question_count):
        extracted_header.extend([f"q{question_index + 1}", f"q{question_index + 1}_status"])

    write_csv(extracted_csv_path, extracted_header, extracted_rows)
    write_csv(review_path, ["image_path", "page_index", "reason", "exam_id", "version", "student_id"], review_rows)

    run_log = {
        "run_at": utc_now_iso(),
        "input_path": str(input_path),
        "template_path": str(template_path),
        "config_path": str(config_path),
        "config_hash": config_hash,
        "total_pages": total_pages,
        "flagged_pages": flagged_pages,
    }
    write_json(run_log_path, run_log)


def json_load(path: Path) -> Dict[str, Any]:
    import json

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
