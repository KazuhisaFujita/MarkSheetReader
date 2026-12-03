from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
import qrcode
import shutil
import subprocess

from .utils import ensure_dir, read_yaml, write_json, utc_now_iso, sha256_file


@dataclass
class LayoutSpec:
    margin_mm: float
    marker_size_mm: float
    marker_offset_mm: float
    header_height_mm: float
    bubble_size_mm: float
    bubble_gap_mm: float
    digit_gap_mm: float
    student_id_origin_mm: Tuple[float, float]
    student_id_writein_height_mm: float
    student_id_writein_gap_mm: float
    name_box_mm: Tuple[float, float, float, float]
    question_origin_mm: Tuple[float, float]
    question_row_gap_mm: float
    question_col_gap_mm: float
    question_column_count: int
    question_rows_per_column: int
    instruction_origin_mm: Tuple[float, float]


def _mm_to_pt(value_mm: float) -> float:
    return value_mm * mm


def _aruco_marker_image(marker_id: int, size_px: int, dictionary_name: str) -> np.ndarray:
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary_name))
    return cv2.aruco.generateImageMarker(dictionary, marker_id, size_px)


def _save_marker_png(path: Path, marker: np.ndarray) -> None:
    cv2.imwrite(str(path), marker)


def _draw_square(canvas_obj: canvas.Canvas, x: float, y: float, size: float, stroke_color) -> None:
    if isinstance(stroke_color, (list, tuple)) and len(stroke_color) == 3:
        canvas_obj.setStrokeColorRGB(stroke_color[0], stroke_color[1], stroke_color[2])
    else:
        canvas_obj.setStrokeColor(stroke_color)
    canvas_obj.rect(x, y, size, size, stroke=1, fill=0)


def _norm_rect(x_pt: float, y_pt: float, w_pt: float, h_pt: float, page_w: float, page_h: float) -> Dict[str, float]:
    # Normalize with top-left origin in [0,1].
    return {
        "x": x_pt / page_w,
        "y": y_pt / page_h,
        "w": w_pt / page_w,
        "h": h_pt / page_h,
    }


def _pt_from_top_left(x_mm: float, y_mm: float, page_h: float) -> Tuple[float, float]:
    # reportlab uses bottom-left origin.
    x_pt = _mm_to_pt(x_mm)
    y_pt = page_h - _mm_to_pt(y_mm)
    return x_pt, y_pt


def _latex_escape(text: str) -> str:
    if text is None:
        return ""
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(ch, ch) for ch in str(text))


def _latex_font_setup(font_name: str, font_path: str | None) -> List[str]:
    if font_path:
        font_path_obj = Path(font_path)
        font_dir = str(font_path_obj.parent) + "/"
        base = font_path_obj.stem
        ext = font_path_obj.suffix.replace(".", "")
        return [rf"\setmainjfont[Path={font_dir},Extension=.{ext}]{{{base}}}"]
    return [rf"\setmainjfont{{{font_name}}}"]


def _latex_preamble(orientation: str, engine: str) -> List[str]:
    if engine in {"platex", "uplatex"}:
        doc = r"\documentclass[a4paper]{jsarticle}"
        if orientation == "landscape":
            doc = r"\documentclass[a4paper,landscape]{jsarticle}"
        return [
            doc,
            r"\usepackage[dvipdfmx,margin=0mm]{geometry}",
            r"\usepackage[dvipdfmx]{graphicx}",
            r"\usepackage[dvipdfmx]{xcolor}",
            r"\usepackage{tikz}",
            r"\pagestyle{empty}",
        ]
    doc = r"\documentclass[a4paper]{article}"
    if orientation == "landscape":
        doc = r"\documentclass[a4paper,landscape]{article}"
    return [
        doc,
        r"\usepackage[margin=0mm]{geometry}",
        r"\usepackage{graphicx}",
        r"\usepackage{xcolor}",
        r"\usepackage{tikz}",
        r"\usepackage{luatexja}",
        r"\usepackage{luatexja-fontspec}",
        r"\pagestyle{empty}",
    ]


def _color_rgb_255(color: object, default: Tuple[int, int, int] = (0, 255, 255)) -> Tuple[int, int, int]:
    if isinstance(color, (list, tuple)) and len(color) == 3:
        if max(color) <= 1:
            return tuple(int(c * 255) for c in color)
        return tuple(int(c) for c in color)
    return default


def _get_text_rgb(layout: Dict[str, object]) -> Tuple[int, int, int]:
    return _color_rgb_255(layout.get("text_color", layout.get("bubble_stroke_color", [0, 255, 255])))


def generate_marksheet(exam_spec_path: Path, layout_config_path: Path, out_dir: Path) -> None:
    ensure_dir(out_dir)

    exam_spec = read_yaml(exam_spec_path)
    layout = read_yaml(layout_config_path)

    spec = LayoutSpec(
        margin_mm=layout["margin_mm"],
        marker_size_mm=layout["marker_size_mm"],
        marker_offset_mm=layout["marker_offset_mm"],
        header_height_mm=layout["header_height_mm"],
        bubble_size_mm=layout["bubble_size_mm"],
        bubble_gap_mm=layout["bubble_gap_mm"],
        digit_gap_mm=layout["digit_gap_mm"],
        student_id_origin_mm=tuple(layout["student_id_origin_mm"]),
        student_id_writein_height_mm=layout.get("student_id_writein_height_mm", 6),
        student_id_writein_gap_mm=layout.get("student_id_writein_gap_mm", 3),
        name_box_mm=tuple(layout["name_box_mm"]),
        question_origin_mm=tuple(layout["question_origin_mm"]),
        question_row_gap_mm=layout["question_row_gap_mm"],
        question_col_gap_mm=layout["question_col_gap_mm"],
        question_column_count=layout["question_column_count"],
        question_rows_per_column=layout["question_rows_per_column"],
        instruction_origin_mm=tuple(layout["instruction_origin_mm"]),
    )

    orientation = layout.get("page_orientation", "portrait")
    page_w, page_h = landscape(A4) if orientation == "landscape" else A4
    question_count = int(exam_spec.get("question_count", 40))

    marksheet_path = out_dir / "marksheet.pdf"
    template_path = out_dir / "template.json"
    meta_path = out_dir / "exam_meta.json"

    engine = layout.get("render_engine", "latex")

    font_name = layout.get("font_name", "HeiseiKakuGo-W5")
    font_path = layout.get("font_path")

    pdf = None
    if engine != "latex":
        pdf = canvas.Canvas(str(marksheet_path), pagesize=(page_w, page_h))
        if font_path:
            pdfmetrics.registerFont(TTFont(font_name, font_path))
        else:
            pdfmetrics.registerFont(UnicodeCIDFont(font_name))

    # Draw ArUco markers
    marker_size_pt = _mm_to_pt(spec.marker_size_mm)
    marker_offset_pt = _mm_to_pt(spec.marker_offset_mm)

    aruco_ids = {"tl": 0, "tr": 1, "br": 2, "bl": 3}
    marker_positions = {
        "tl": (marker_offset_pt, page_h - marker_offset_pt - marker_size_pt),
        "tr": (page_w - marker_offset_pt - marker_size_pt, page_h - marker_offset_pt - marker_size_pt),
        "br": (page_w - marker_offset_pt - marker_size_pt, marker_offset_pt),
        "bl": (marker_offset_pt, marker_offset_pt),
    }

    marker_files: List[Path] = []
    for key, marker_id in aruco_ids.items():
        marker_img = _aruco_marker_image(marker_id, 300, layout["aruco_dictionary"])
        marker_path = out_dir / f"aruco_{marker_id}.png"
        _save_marker_png(marker_path, marker_img)
        marker_files.append(marker_path)
        if pdf is not None:
            x_pt, y_pt = marker_positions[key]
            pdf.drawImage(str(marker_path), x_pt, y_pt, marker_size_pt, marker_size_pt, mask="auto")

    # Student ID grid
    student_id_regions: List[List[Dict[str, float]]] = []
    bubble_size_pt = _mm_to_pt(spec.bubble_size_mm)
    bubble_gap_pt = _mm_to_pt(spec.bubble_gap_mm)
    digit_gap_pt = _mm_to_pt(spec.digit_gap_mm)
    writein_height_pt = _mm_to_pt(spec.student_id_writein_height_mm)
    writein_gap_pt = _mm_to_pt(spec.student_id_writein_gap_mm)
    digit_pitch_pt = bubble_size_pt + digit_gap_pt
    column_frame_width_pt = digit_pitch_pt
    grid_height_pt = 10 * bubble_size_pt + 9 * bubble_gap_pt

    sid_origin_x_mm, sid_origin_y_mm = spec.student_id_origin_mm
    sid_origin_x_pt, sid_origin_y_pt = _pt_from_top_left(sid_origin_x_mm, sid_origin_y_mm, page_h)

    if pdf is not None:
        text_rgb = _get_text_rgb(layout)
        pdf.setFillColorRGB(text_rgb[0] / 255, text_rgb[1] / 255, text_rgb[2] / 255)
        pdf.setFont(font_name, 8)
        header_bottom = sid_origin_y_pt + writein_gap_pt + writein_height_pt
        header_height = _mm_to_pt(6)
        pdf.drawCentredString(sid_origin_x_pt + 4 * digit_pitch_pt, header_bottom + (header_height - 8) / 2 + 1, "学籍番号")
        stroke_color = layout["bubble_stroke_color"]
        if isinstance(stroke_color, (list, tuple)) and len(stroke_color) == 3:
            pdf.setStrokeColorRGB(stroke_color[0], stroke_color[1], stroke_color[2])
        else:
            pdf.setStrokeColor(stroke_color)
        pdf.rect(sid_origin_x_pt, header_bottom, 8 * digit_pitch_pt, header_height, stroke=1, fill=0)
    for digit_index in range(8):
        frame_x = sid_origin_x_pt + digit_index * digit_pitch_pt
        bubble_x = frame_x + (column_frame_width_pt - bubble_size_pt) / 2
        writein_y = sid_origin_y_pt + writein_gap_pt
        frame_bottom_y = sid_origin_y_pt - grid_height_pt
        frame_height_pt = grid_height_pt + writein_gap_pt + writein_height_pt
        if pdf is not None:
            pdf.rect(frame_x, frame_bottom_y, column_frame_width_pt, frame_height_pt, stroke=1, fill=0)
            pdf.rect(frame_x, writein_y, column_frame_width_pt, writein_height_pt, stroke=1, fill=0)
        digit_regions: List[Dict[str, float]] = []
        for choice in range(10):
            row_y = sid_origin_y_pt - choice * (bubble_size_pt + bubble_gap_pt) - bubble_size_pt
            if pdf is not None:
                _draw_square(pdf, bubble_x, row_y, bubble_size_pt, stroke_color=layout["bubble_stroke_color"])
                pdf.setFont(font_name, 6)
                pdf.drawCentredString(bubble_x + bubble_size_pt / 2, row_y + bubble_size_pt / 2 - 2, str(choice))
            digit_regions.append(
                _norm_rect(bubble_x, page_h - (row_y + bubble_size_pt), bubble_size_pt, bubble_size_pt, page_w, page_h)
            )
        student_id_regions.append(digit_regions)

    # Name box
    name_x_mm, name_y_mm, name_w_mm, name_h_mm = spec.name_box_mm
    name_x_pt, name_y_pt = _pt_from_top_left(name_x_mm, name_y_mm, page_h)
    name_w_pt = _mm_to_pt(name_w_mm)
    name_h_pt = _mm_to_pt(name_h_mm)
    if pdf is not None:
        text_rgb = _get_text_rgb(layout)
        pdf.setFillColorRGB(text_rgb[0] / 255, text_rgb[1] / 255, text_rgb[2] / 255)
        stroke_color = layout["bubble_stroke_color"]
        if isinstance(stroke_color, (list, tuple)) and len(stroke_color) == 3:
            pdf.setStrokeColorRGB(stroke_color[0], stroke_color[1], stroke_color[2])
        else:
            pdf.setStrokeColor(stroke_color)
        pdf.setFont(font_name, 8)
        pdf.drawString(name_x_pt, name_y_pt + 4, "氏名")
        pdf.rect(name_x_pt, name_y_pt - name_h_pt, name_w_pt, name_h_pt, stroke=1, fill=0)

    # Instructions
    instr_x_mm, instr_y_mm = spec.instruction_origin_mm
    instr_x_pt, instr_y_pt = _pt_from_top_left(instr_x_mm, instr_y_mm, page_h)
    instructions = [
        "HB〜2Bの鉛筆で濃く塗りつぶして下さい。",
        "×印・チェックではなく塗りつぶしで記入。",
        "修正は消しゴムで完全に消して下さい。",
        "青・緑などのペンは使用しないで下さい。",
    ]
    if pdf is not None:
        text_rgb = _get_text_rgb(layout)
        pdf.setFillColorRGB(text_rgb[0] / 255, text_rgb[1] / 255, text_rgb[2] / 255)
        pdf.setFont(font_name, 8)
        for i, line in enumerate(instructions):
            pdf.drawString(instr_x_pt, instr_y_pt - i * 10, line)

    # Question grid
    question_regions: List[List[Dict[str, float]]] = []
    q_origin_x_mm, q_origin_y_mm = spec.question_origin_mm
    q_origin_x_pt, q_origin_y_pt = _pt_from_top_left(q_origin_x_mm, q_origin_y_mm, page_h)
    row_gap_pt = _mm_to_pt(spec.question_row_gap_mm)
    col_gap_pt = _mm_to_pt(spec.question_col_gap_mm)
    question_label_width_pt = _mm_to_pt(18)
    question_frame_left_pad_pt = _mm_to_pt(2)
    question_frame_right_pad_pt = _mm_to_pt(2)
    question_frame_vertical_pad_pt = _mm_to_pt(1)
    option_span_width_pt = 6 * bubble_size_pt + 5 * bubble_gap_pt
    question_frame_width_pt = (
        question_label_width_pt
        + question_frame_left_pad_pt
        + option_span_width_pt
        + question_frame_right_pad_pt
    )
    question_index = 0
    for col in range(spec.question_column_count):
        col_x = q_origin_x_pt + col * col_gap_pt
        for row in range(spec.question_rows_per_column):
            if question_index >= question_count:
                break
            row_y = q_origin_y_pt - row * row_gap_pt
            if pdf is not None:
                frame_x = col_x - question_label_width_pt - question_frame_left_pad_pt
                frame_y = row_y - bubble_size_pt - question_frame_vertical_pad_pt
                frame_height_pt = bubble_size_pt + 2 * question_frame_vertical_pad_pt
                stroke_color = layout["bubble_stroke_color"]
                if isinstance(stroke_color, (list, tuple)) and len(stroke_color) == 3:
                    pdf.setStrokeColorRGB(stroke_color[0], stroke_color[1], stroke_color[2])
                else:
                    pdf.setStrokeColor(stroke_color)
                pdf.rect(frame_x, frame_y, question_frame_width_pt, frame_height_pt, stroke=1, fill=0)
                text_rgb = _get_text_rgb(layout)
                pdf.setFillColorRGB(text_rgb[0] / 255, text_rgb[1] / 255, text_rgb[2] / 255)
                pdf.setFont(font_name, 8)
                pdf.drawString(col_x - 20, row_y - bubble_size_pt + 2, f"問{question_index + 1}")

            option_regions: List[Dict[str, float]] = []
            for opt in range(6):
                opt_x = col_x + opt * (bubble_size_pt + bubble_gap_pt)
                opt_y = row_y - bubble_size_pt
                if pdf is not None:
                    _draw_square(pdf, opt_x, opt_y, bubble_size_pt, stroke_color=layout["bubble_stroke_color"])
                    pdf.setFont(font_name, 6)
                    pdf.drawCentredString(opt_x + bubble_size_pt / 2, opt_y + bubble_size_pt / 2 - 2, str(opt + 1))
                option_regions.append(
                    _norm_rect(opt_x, page_h - (opt_y + bubble_size_pt), bubble_size_pt, bubble_size_pt, page_w, page_h)
                )
            question_regions.append(option_regions)
            question_index += 1

    # Optional QR
    qr_region = None
    if layout.get("qr_enabled", False):
        qr_text = f"{exam_spec.get('exam_id', '')}|{exam_spec.get('version', '')}|{layout.get('qr_salt', '')}"
        qr_img = qrcode.make(qr_text)
        qr_path = out_dir / "qr.png"
        qr_img.save(qr_path)
        qr_size_pt = _mm_to_pt(layout["qr_size_mm"])
        qr_x_pt, qr_y_pt = _pt_from_top_left(layout["qr_origin_mm"][0], layout["qr_origin_mm"][1], page_h)
        if pdf is not None:
            pdf.drawImage(str(qr_path), qr_x_pt, qr_y_pt - qr_size_pt, qr_size_pt, qr_size_pt, mask="auto")
        qr_region = _norm_rect(qr_x_pt, page_h - qr_y_pt, qr_size_pt, qr_size_pt, page_w, page_h)

    if pdf is not None:
        pdf.showPage()
        pdf.save()

    template = {
        "schema_version": "1.0",
        "page_size": {"width_pt": page_w, "height_pt": page_h},
        "coordinate_system": "normalized_0_1",
        "aruco": {
            "dictionary": layout["aruco_dictionary"],
            "corner_ids": aruco_ids,
            "regions": {
                key: _norm_rect(x, page_h - (y + marker_size_pt), marker_size_pt, marker_size_pt, page_w, page_h)
                for key, (x, y) in marker_positions.items()
            },
        },
        "student_id_regions": student_id_regions,
        "name_box_region": _norm_rect(name_x_pt, page_h - (name_y_pt), name_w_pt, name_h_pt, page_w, page_h),
        "question_regions": question_regions,
        "question_count": question_count,
        "qr_region": qr_region,
    }

    write_json(template_path, template)

    meta = {
        "exam_id": exam_spec.get("exam_id"),
        "version": exam_spec.get("version"),
        "generated_at": utc_now_iso(),
        "exam_spec_hash": sha256_file(exam_spec_path),
        "layout_config_hash": sha256_file(layout_config_path),
        "template_path": str(template_path),
        "marksheet_path": str(marksheet_path),
    }
    write_json(meta_path, meta)

    if engine == "latex":
        _generate_latex(
            out_dir,
            layout,
            exam_spec,
            spec,
            page_w,
            page_h,
            question_count,
            marker_positions,
            marker_files,
        )
    else:
        # Cleanup marker files
        for marker_path in marker_files:
            try:
                marker_path.unlink()
            except OSError:
                pass


def _generate_latex(
    out_dir: Path,
    layout: Dict[str, object],
    exam_spec: Dict[str, object],
    spec: LayoutSpec,
    page_w_pt: float,
    page_h_pt: float,
    question_count: int,
    marker_positions: Dict[str, Tuple[float, float]],
    marker_files: List[Path],
) -> None:
    page_w_mm = page_w_pt / mm
    page_h_mm = page_h_pt / mm

    font_name = str(layout.get("font_name", "HeiseiKakuGo-W5"))
    font_path = layout.get("font_path")
    bubble_rgb = _color_rgb_255(layout.get("bubble_stroke_color", [0, 255, 255]))
    text_rgb = _get_text_rgb(layout)

    tex_path = out_dir / "marksheet.tex"
    job_stem = tex_path.stem
    lines: List[str] = []

    orientation = layout.get("page_orientation", "portrait")
    engine = str(layout.get("latex_engine", "platex"))
    lines.extend(_latex_preamble(orientation, engine))
    if engine not in {"platex", "uplatex"}:
        lines.extend(_latex_font_setup(font_name, str(font_path) if font_path else None))
    lines.append(r"\graphicspath{{./}}")
    lines.append(r"\begin{document}")
    lines.append(r"\noindent\begin{tikzpicture}[x=1mm,y=-1mm]")
    lines.append(rf"\useasboundingbox (0,0) rectangle ({page_w_mm:.2f},{page_h_mm:.2f});")
    lines.append(rf"\definecolor{{bubble}}{{RGB}}{{{bubble_rgb[0]},{bubble_rgb[1]},{bubble_rgb[2]}}}")
    lines.append(rf"\definecolor{{textc}}{{RGB}}{{{text_rgb[0]},{text_rgb[1]},{text_rgb[2]}}}")

    # ArUco markers
    marker_size_mm = spec.marker_size_mm
    for key, marker_id in {"tl": 0, "tr": 1, "br": 2, "bl": 3}.items():
        x_pt, y_pt = marker_positions[key]
        x_mm = x_pt / mm
        y_mm = (page_h_pt - (y_pt + _mm_to_pt(marker_size_mm))) / mm
        marker_file = out_dir / f"aruco_{marker_id}.png"
        lines.append(
            rf"\node[anchor=north west] at ({x_mm:.2f},{y_mm:.2f}) {{\includegraphics[width={marker_size_mm:.2f}mm]{{{marker_file.name}}}}};"
        )

    # Name box
    name_x_mm, name_y_mm, name_w_mm, name_h_mm = spec.name_box_mm
    lines.append(
        rf"\node[anchor=west,text=textc] at ({name_x_mm:.2f},{name_y_mm - 2:.2f}) {{\fontsize{{8}}{{8}}\selectfont 氏名}};"
    )
    lines.append(
        rf"\draw[color=bubble,line width=0.2mm] ({name_x_mm:.2f},{name_y_mm:.2f}) rectangle ++({name_w_mm:.2f},{name_h_mm:.2f});"
    )

    # Instructions
    instr_x_mm, instr_y_mm = spec.instruction_origin_mm
    instructions = [
        "HB〜2Bの鉛筆で濃く塗りつぶして下さい。",
        "×印・チェックではなく塗りつぶしで記入。",
        "修正は消しゴムで完全に消して下さい。",
        "青・緑などのペンは使用しないで下さい。",
    ]
    for i, line in enumerate(instructions):
        lines.append(
            rf"\node[anchor=west,text=textc] at ({instr_x_mm:.2f},{instr_y_mm + i * 4.5:.2f}) {{\fontsize{{8}}{{8}}\selectfont {_latex_escape(line)}}};"
        )

    # Student ID grid
    sid_origin_x_mm, sid_origin_y_mm = spec.student_id_origin_mm
    digit_pitch_mm = spec.bubble_size_mm + spec.digit_gap_mm
    column_frame_width_mm = digit_pitch_mm
    grid_height_mm = 10 * spec.bubble_size_mm + 9 * spec.bubble_gap_mm
    writein_height_mm = spec.student_id_writein_height_mm
    writein_gap_mm = spec.student_id_writein_gap_mm
    header_y = sid_origin_y_mm - writein_gap_mm - writein_height_mm - 6
    lines.append(
        rf"\draw[color=bubble,line width=0.2mm] ({sid_origin_x_mm:.2f},{header_y:.2f}) rectangle ++({8 * digit_pitch_mm:.2f},6.00);"
    )
    lines.append(
        rf"\node[text=textc] at ({sid_origin_x_mm + 4 * digit_pitch_mm:.2f},{header_y + 3:.2f}) {{\fontsize{{8}}{{8}}\selectfont 学籍番号}};"
    )
    for digit_index in range(8):
        frame_x = sid_origin_x_mm + digit_index * digit_pitch_mm
        bubble_x = frame_x + (column_frame_width_mm - spec.bubble_size_mm) / 2
        frame_y = sid_origin_y_mm - writein_gap_mm - writein_height_mm
        frame_height_mm = grid_height_mm + writein_gap_mm + writein_height_mm
        lines.append(
            rf"\draw[color=bubble,line width=0.2mm] ({frame_x:.2f},{frame_y:.2f}) rectangle ++({column_frame_width_mm:.2f},{frame_height_mm:.2f});"
        )
        lines.append(
            rf"\draw[color=bubble,line width=0.2mm] ({frame_x:.2f},{frame_y:.2f}) rectangle ++({column_frame_width_mm:.2f},{writein_height_mm:.2f});"
        )
        for choice in range(10):
            row_y = sid_origin_y_mm + choice * (spec.bubble_size_mm + spec.bubble_gap_mm)
            lines.append(
                rf"\draw[color=bubble,line width=0.2mm] ({bubble_x:.2f},{row_y:.2f}) rectangle ++({spec.bubble_size_mm:.2f},{spec.bubble_size_mm:.2f});"
            )
            lines.append(
                rf"\node[anchor=center,text=textc] at ({bubble_x + spec.bubble_size_mm / 2:.2f},{row_y + spec.bubble_size_mm / 2:.2f}) {{\fontsize{{6}}{{6}}\selectfont {choice}}};"
            )

    # Questions
    q_origin_x_mm, q_origin_y_mm = spec.question_origin_mm
    question_label_width_mm = 18
    question_frame_left_pad_mm = 2
    question_frame_right_pad_mm = 2
    question_frame_vertical_pad_mm = 1
    option_span_width_mm = 6 * spec.bubble_size_mm + 5 * spec.bubble_gap_mm
    question_frame_width_mm = (
        question_label_width_mm
        + question_frame_left_pad_mm
        + option_span_width_mm
        + question_frame_right_pad_mm
    )
    question_index = 0
    for col in range(spec.question_column_count):
        col_x = q_origin_x_mm + col * spec.question_col_gap_mm
        for row in range(spec.question_rows_per_column):
            if question_index >= question_count:
                break
            row_y = q_origin_y_mm + row * spec.question_row_gap_mm
            frame_x = col_x - question_label_width_mm - question_frame_left_pad_mm
            frame_y = row_y - question_frame_vertical_pad_mm
            frame_height_mm = spec.bubble_size_mm + 2 * question_frame_vertical_pad_mm
            lines.append(
                rf"\draw[color=bubble,line width=0.2mm] ({frame_x:.2f},{frame_y:.2f}) rectangle ++({question_frame_width_mm:.2f},{frame_height_mm:.2f});"
            )
            lines.append(
                rf"\node[anchor=east,text=textc] at ({col_x - 5:.2f},{row_y + spec.bubble_size_mm / 2:.2f}) {{\fontsize{{8}}{{8}}\selectfont 問{question_index + 1}}};"
            )
            for opt in range(6):
                opt_x = col_x + opt * (spec.bubble_size_mm + spec.bubble_gap_mm)
                opt_y = row_y
                lines.append(
                    rf"\draw[color=bubble,line width=0.2mm] ({opt_x:.2f},{opt_y:.2f}) rectangle ++({spec.bubble_size_mm:.2f},{spec.bubble_size_mm:.2f});"
                )
                lines.append(
                    rf"\node[anchor=center,text=textc] at ({opt_x + spec.bubble_size_mm / 2:.2f},{opt_y + spec.bubble_size_mm / 2:.2f}) {{\fontsize{{6}}{{6}}\selectfont {opt + 1}}};"
                )
            question_index += 1

    if layout.get("qr_enabled", False):
        qr_path = out_dir / "qr.png"
        qr_origin = layout["qr_origin_mm"]
        qr_size_mm = float(layout["qr_size_mm"])
        lines.append(
            rf"\node[anchor=north west] at ({float(qr_origin[0]):.2f},{float(qr_origin[1]):.2f}) {{\includegraphics[width={qr_size_mm:.2f}mm]{{{qr_path.name}}}}};"
        )

    lines.append(r"\end{tikzpicture}")
    lines.append(r"\end{document}")

    tex_path.write_text("\n".join(lines), encoding="utf-8")

    if layout.get("latex_compile", True):
        _cleanup_latex_outputs(out_dir, job_stem)
        engine = layout.get("latex_engine", "platex")
        tex_arg = tex_path.name
        if engine in {"platex", "uplatex"}:
            latex_bin = "platex" if engine == "platex" else "uplatex"
            if shutil.which(latex_bin):
                first_pass = subprocess.run(
                    [latex_bin, "-interaction=nonstopmode", "-halt-on-error", tex_arg],
                    cwd=out_dir,
                    check=False,
                )
                second_pass = subprocess.run(
                    [latex_bin, "-interaction=nonstopmode", "-halt-on-error", tex_arg],
                    cwd=out_dir,
                    check=False,
                )
                if first_pass.returncode != 0 or second_pass.returncode != 0:
                    raise RuntimeError(f"{latex_bin} failed while compiling {tex_arg}")
                dvi_path = tex_path.with_suffix(".dvi").name
                if shutil.which("dvipdfmx"):
                    pdf_pass = subprocess.run(
                        ["dvipdfmx", "-o", "marksheet.pdf", str(dvi_path)],
                        cwd=out_dir,
                        check=False,
                    )
                    if pdf_pass.returncode != 0:
                        raise RuntimeError(f"dvipdfmx failed while converting {dvi_path} to PDF")
                else:
                    raise RuntimeError("dvipdfmx is required for platex/uplatex PDF generation")
            else:
                raise RuntimeError(f"{latex_bin} is required for render_engine=latex")
        elif engine == "pdflatex" and shutil.which("pdflatex"):
            pdf_pass = subprocess.run(
                ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex_arg],
                cwd=out_dir,
                check=False,
            )
            if pdf_pass.returncode != 0:
                raise RuntimeError(f"pdflatex failed while compiling {tex_arg}")
        elif engine == "pdflatex":
            raise RuntimeError("pdflatex is required for latex_engine=pdflatex")
        else:
            raise RuntimeError(f"Unsupported latex_engine: {engine}")


def _cleanup_latex_outputs(out_dir: Path, job_stem: str) -> None:
    for ext in (".log", ".aux", ".dvi", ".pdf"):
        path = out_dir / f"{job_stem}{ext}"
        if path.exists() and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
