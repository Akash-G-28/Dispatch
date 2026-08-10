import asyncio
import json
from pathlib import Path

from app.eval.rubric import score
from app.orchestration.planner import RuleBasedClassifier


def load_cases(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path.name} line {number} is not valid JSON: {exc}") from exc
    return rows


async def main() -> None:
    path = Path(__file__).with_name("sample_requests.jsonl")
    rows = load_cases(path)
    classifier = RuleBasedClassifier()
    results = [score(await classifier.classify(row["request"]), row) for row in rows]
    passed = sum(all(item.values()) for item in results)
    print(json.dumps({"cases": len(rows), "fully_passing": passed, "results": results}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
