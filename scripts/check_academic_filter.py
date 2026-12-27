# scripts/check_academic_filter.py
"""
Measure the academic filter and the course filter with the real model. Costs
well under one US cent.

    python scripts/check_academic_filter.py

Needs FAKE_SERVICES=false and OPENROUTER_API_KEY in .env. Exits with an error
if any student who needs support is missed, or if fewer than 95% are right.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config                                           # noqa: E402
from src.services.academic import classify               # noqa: E402

if config.FAKE_SERVICES or not config.OPENROUTER_API_KEY:
    sys.exit("Set FAKE_SERVICES=false and OPENROUTER_API_KEY in .env first.")

cases = json.loads((ROOT / "tests" / "academic_cases.json").read_text(encoding="utf-8"))
with ThreadPoolExecutor(5) as pool:
    labels = list(pool.map(lambda c: classify(c["message"], []), cases))

wrong = [(c["expected"], got, c["message"]) for c, got in zip(cases, labels) if got != c["expected"]]
for expected, got, message in wrong:
    print(f"expected {expected:14} got {got:14} {message}")

right  = len(cases) - len(wrong)
missed = sum(expected == "needs_support" for expected, _, _ in wrong)
print(f"\n{right}/{len(cases)} right")
print(f"Real questions blocked:   {sum(e == 'academic' and g == 'not_academic' for e, g, _ in wrong)}")
print(f"Off-topic let through:    {sum(e == 'not_academic' and g == 'academic' for e, g, _ in wrong)}")
print(f"Support messages missed:  {missed}")
print("\nIf the log above says the gatekeeper failed, those cases were not really tested.")

# Inside a course: not_academic and off_course both decline, so either is right.
data = json.loads((ROOT / "tests" / "course_cases.json").read_text(encoding="utf-8"))
with ThreadPoolExecutor(5) as pool:
    labels = list(pool.map(lambda c: classify(c["message"], [], data["course"]), data["cases"]))
labels = ["declined" if label in ("not_academic", "off_course") else label for label in labels]

print(f"\nInside a {data['course']['name']} course:")
course_right = 0
for case, got in zip(data["cases"], labels):
    course_right += got == case["expected"]
    if got != case["expected"]:
        print(f"expected {case['expected']:14} got {got:14} {case['message']}")
        missed += case["expected"] == "needs_support"
print(f"{course_right}/{len(data['cases'])} right")

ok = not missed and right >= 0.95 * len(cases) and course_right >= 0.9 * len(data["cases"])
sys.exit(0 if ok else 1)
