"""Create two standalone relevance review forms for a private pilot directory."""
import json
from pathlib import Path
import sys

from backend.evaluation import blind
from backend.evaluation.calibrate import verify_privacy


def make_forms(directory):
    source = blind.read(directory / "source.json")
    verify_privacy(source)
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    for round_id in (1, 2):
        form, _ = blind.prepare(source, round_id)
        blind.check(form["rows"] and all(row.get("evidence") for row in form["rows"]),
                    "this form only supports relevance tasks with evidence")
        data = json.dumps(form, ensure_ascii=False).replace("<", r"\u003c")
        with (directory / f"review-{round_id}.html").open("x", encoding="utf-8") as out:
            out.write(template.replace("__FORM_DATA__", data))
        print(f"review-{round_id}.html: {len(form['rows'])} tasks, {form['fingerprint']}")


if __name__ == "__main__":
    make_forms(Path(sys.argv[1]))
