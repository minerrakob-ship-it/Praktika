from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import csv
import sys

out = Path(__file__).resolve().parent
stories = defaultdict(list)
ids = set()
with open(sys.argv[1], encoding="utf-8-sig", newline="") as source:
    for row in csv.DictReader(source):
        assert row["EventId"] not in ids
        ids.add(row["EventId"])
        stories[row["ProcessInstanceId"]].append(row)

paths = Counter()
edges = Counter()
endings = Counter()
examples = {}
decisions = Counter()
returns = Counter()
extra = "Дополнительное согласование"
rework = "Доработка заявки"

for case, events in stories.items():
    events.sort(key=lambda e: int(e["EventIndex"]))
    assert all(int(e["EventIndex"]) == n for n, e in enumerate(events, 1))
    assert events[0]["EventType"] == "process_started" and events[-1]["EventType"] == "process_completed"
    assert all(e["EventType"] == "task_completed" for e in events[1:-1])
    path = tuple(e["ActivityName"] for e in events)
    paths[path] += 1
    examples[path] = case
    endings[path[-1]] += 1
    returns[path.count(rework), extra in path, events[-1]["Result"]] += 1
    for current, following in zip(events, events[1:]):
        assert datetime.fromisoformat(current["Timestamp"]) <= datetime.fromisoformat(following["Timestamp"])
        a, b = current["ActivityName"], following["ActivityName"]
        edges[a, b] += 1
        decisions[a, current["Result"], b] += 1

assert sum(edges.values()) == len(ids) - len(stories)
print("События, заявки, пары:", len(ids), len(stories), sum(edges.values()))
print("Окончания:", endings)
print("Доработки, доп. согласование, результат:", returns)
for key, n in decisions.most_common():
    print(*key, n)

def order(path):
    return path[-1], path.count(rework), extra in path, path

with (out / "variants.csv").open("w", newline="", encoding="utf-8") as file:
    writer = csv.writer(file)
    writer.writerow(["Variant", "Route", "NumberOfCases", "Share"])
    for n, path in enumerate(sorted(paths, key=order), 1):
        variant = f"P{n}"
        writer.writerow([variant, " > ".join(path), paths[path], paths[path] / len(stories)])
        print(variant, paths[path], examples[path], path[-1], path.count(rework), extra in path)

with (out / "student_transitions.csv").open("w", newline="", encoding="utf-8") as file:
    writer = csv.writer(file)
    writer.writerow(["SourceActivity", "TargetActivity"])
    writer.writerows(edges)

start = "Регистрация заявки"
review = "Первичная проверка"
manager = "Согласование руководителем"
budget = "Проверка бюджета"
purchase = "Исполнение закупки"
reject = "Заявка отклонена"
cancel = "Заявка отменена"
success = "Заявка выполнена"
diagram = {start: [review], review: [manager, reject], manager: [rework, reject, cancel, budget],
           rework: [review], budget: [extra, purchase], extra: [purchase], purchase: [success]}
expected = {(a, b) for a, targets in diagram.items() for b in targets}
assert set(edges) == expected
assert all(path[0] == start and path[-1] in (success, reject, cancel) for path in paths)
print("Все наблюдаемые переходы совпали со схемой.")
