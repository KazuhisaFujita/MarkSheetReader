from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List

import json

from .utils import ensure_dir, read_yaml, write_csv, write_json, utc_now_iso


def _load_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def _choice_to_index(choice: str) -> int:
    text = str(choice).strip()
    if text.isdigit():
        return int(text) - 1
    return ord(text.upper()) - ord("A")


def _normalize_answers(
    answer_key_count: int,
    extracted_answers: Any,
    flags: List[str],
) -> List[Dict[str, Any]]:
    if not isinstance(extracted_answers, list):
        flags.append("ANSWERS_INVALID")
        extracted_answers = []

    extracted_count = len(extracted_answers)
    if extracted_count == answer_key_count:
        return extracted_answers

    flags.append(f"QUESTION_COUNT_MISMATCH_{extracted_count}_OF_{answer_key_count}")

    if extracted_count > answer_key_count:
        return extracted_answers[:answer_key_count]

    missing = answer_key_count - extracted_count
    return extracted_answers + [{"scores": [], "status": "MISSING", "choice": None} for _ in range(missing)]


def score_marks(extracted_path: Path, answer_key_path: Path, config_path: Path, out_dir: Path) -> None:
    ensure_dir(out_dir)

    answer_key = read_yaml(answer_key_path)
    score_cfg = read_yaml(config_path)

    questions = answer_key["questions"]
    correct_indices = [_choice_to_index(q["correct"]) for q in questions]
    points = [q["points"] for q in questions]

    scores_rows: List[List[Any]] = []
    per_q_rows: List[List[Any]] = []

    totals: List[float] = []
    flagged = 0

    for record in _load_jsonl(extracted_path):
        total_score = 0.0
        flags = list(record.get("flags") or [])
        answers = _normalize_answers(len(questions), record.get("answers", []), flags)

        for idx, ans in enumerate(answers):
            status = ans.get("status")
            choice = ans.get("choice")
            correct_idx = correct_indices[idx]
            question_points = float(points[idx])
            awarded = 0.0
            per_flags = ""

            if status == "OK" and choice is not None:
                if int(choice) == int(correct_idx):
                    awarded = question_points
            elif status == "BLANK":
                awarded = float(score_cfg.get("blank_points", 0))
            elif status == "MULTI":
                awarded = float(score_cfg.get("multi_points", 0))
                per_flags = "MULTI"
            elif status == "UNCERTAIN":
                if score_cfg.get("uncertain_policy", "review") == "zero":
                    awarded = 0.0
                else:
                    per_flags = "UNCERTAIN"
            else:
                per_flags = "INVALID"

            total_score += awarded
            choice_display = choice + 1 if choice is not None else None
            correct_display = correct_idx + 1
            per_q_rows.append(
                [
                    record.get("image_path"),
                    record.get("page_index"),
                    record.get("student_id"),
                    idx + 1,
                    status,
                    choice_display,
                    correct_display,
                    awarded,
                    per_flags,
                ]
            )

        if flags:
            flagged += 1

        totals.append(total_score)
        scores_rows.append(
            [
                record.get("image_path"),
                record.get("page_index"),
                record.get("exam_id"),
                record.get("version"),
                record.get("student_id"),
                total_score,
                ";".join(flags),
            ]
        )

    scores_csv = out_dir / "scores.csv"
    per_q_csv = out_dir / "per_question.csv"
    report_txt = out_dir / "score_report.txt"

    write_csv(
        scores_csv,
        ["image_path", "page_index", "exam_id", "version", "student_id", "total_score", "flags"],
        scores_rows,
    )
    write_csv(
        per_q_csv,
        ["image_path", "page_index", "student_id", "question", "status", "choice", "correct", "points", "flags"],
        per_q_rows,
    )

    if totals:
        avg = sum(totals) / len(totals)
        variance = sum((t - avg) ** 2 for t in totals) / len(totals)
    else:
        avg = 0.0
        variance = 0.0

    report = {
        "generated_at": utc_now_iso(),
        "count": len(totals),
        "average": avg,
        "variance": variance,
        "flagged": flagged,
    }

    write_json(out_dir / "score_report.json", report)
    with report_txt.open("w", encoding="utf-8") as f:
        f.write(f"count: {report['count']}\n")
        f.write(f"average: {report['average']}\n")
        f.write(f"variance: {report['variance']}\n")
        f.write(f"flagged: {report['flagged']}\n")
