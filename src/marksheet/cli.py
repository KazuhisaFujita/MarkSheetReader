import argparse
from pathlib import Path

from .generate import generate_marksheet
from .extract import extract_marks
from .score import score_marks


def main() -> None:
    parser = argparse.ArgumentParser(prog="marksheet")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate marksheet PDF and template")
    gen.add_argument("--exam-spec", required=True)
    gen.add_argument("--layout-config", required=True)
    gen.add_argument("--out-dir", required=True)

    ext = sub.add_parser("extract", help="Extract marks from scans")
    ext.add_argument("--input", required=True)
    ext.add_argument("--template", required=True)
    ext.add_argument("--config", required=True)
    ext.add_argument("--out-dir", required=True)

    scr = sub.add_parser("score", help="Score extracted results")
    scr.add_argument("--extracted", required=True)
    scr.add_argument("--answer-key", required=True)
    scr.add_argument("--config", required=True)
    scr.add_argument("--out-dir", required=True)

    args = parser.parse_args()

    if args.command == "generate":
        generate_marksheet(Path(args.exam_spec), Path(args.layout_config), Path(args.out_dir))
    elif args.command == "extract":
        extract_marks(Path(args.input), Path(args.template), Path(args.config), Path(args.out_dir))
    elif args.command == "score":
        score_marks(Path(args.extracted), Path(args.answer_key), Path(args.config), Path(args.out_dir))
