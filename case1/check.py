from pathlib import Path
import sys
import numpy as np
import pandas as pd

out = Path(__file__).resolve().parent
pid = "ProcessInstanceId"
cut = pd.Timestamp("2026-07-01 00:00:00+03:00")
log = pd.read_csv(sys.argv[1], parse_dates=["Timestamp"]).sort_values([pid, "EventIndex"])
assert log.EventId.is_unique
assert log.EventIndex.eq(log.groupby(pid).cumcount() + 1).all()
assert log.groupby(pid).Timestamp.diff().dropna().ge(pd.Timedelta(0)).all()
late = log[log.Timestamp > cut]
print("После среза:", len(late), "событий по", late[pid].nunique(), "заявкам")
log = log[log.Timestamp <= cut]
print("События:", len(log), "заявки:", log[pid].nunique())
print(log.groupby(pid).tail(1).EventType.value_counts())
print(log.drop_duplicates(pid).RequestType.value_counts())

def work_clock(stamps):
    local = stamps.dt.tz_localize(None)
    day = local.values.astype("datetime64[D]")
    past = np.busday_count("2026-01-01", day) * 9 * 3600
    today = (local - local.dt.normalize()).dt.total_seconds() - 9 * 3600
    return past + np.is_busday(day) * today.clip(0, 9 * 3600)

issued = log[log.EventType == "task_created"].set_index("TaskId")
done = log[log.EventType == "task_completed"].set_index("TaskId")
assert issued.index.is_unique and done.index.is_unique
assert issued.index.notna().all() and done.index.isin(issued.index).all()
for field in [pid, "ActivityId"]:
    assert done[field].eq(issued.loc[done.index, field]).all()
tasks = issued[[pid, "ActivityName", "RequestType", "EventIndex"]].copy()
end = done.Timestamp.reindex(issued.index).fillna(cut)
tasks["closed"] = tasks.index.isin(done.index)
tasks["seconds"] = work_clock(end) - work_clock(issued.Timestamp)
tasks["elapsed"] = (end - issued.Timestamp).dt.total_seconds()
assert tasks.elapsed.ge(tasks.seconds).all() and tasks.seconds.gt(0).all()
print("Выдано и закрыто заданий:", len(tasks), len(done))

groups = ["RequestType", "ActivityName"]
reference = tasks[tasks.closed].groupby(groups)
stats = reference.agg(N=("seconds", "size"), WorkMedianSec=("seconds", "median"),
                      CalendarMedianSec=("elapsed", "median"))
stats["Q1"] = reference.seconds.quantile(0.25)
stats["Q3"] = reference.seconds.quantile(0.75)
ratio = (stats.Q3 / stats.Q1).where(stats.N >= 20)
stats["LowSec"] = stats.Q1 / ratio ** 3
stats["HighSec"] = stats.Q3 * ratio ** 3
stats.to_csv(out / "times.csv", float_format="%.4f")
tasks = tasks.join(stats, on=groups)
findings = []

for key, part in tasks.groupby(pid):
    quick = part[part.closed & (part.elapsed < part.LowSec)]
    if not quick.empty:
        details = [f"{t.ActivityName} (шаг {t.EventIndex}): {t.elapsed:.0f} с при нижней границе {t.LowSec:.2f} с"
                   for t in quick.itertuples()]
        findings.append((key, "Короткие задания в одной заявке", part.RequestType.iloc[0] + ". " + ". ".join(details)))
    for t in part[part.seconds > part.HighSec].itertuples():
        label = "Долгое выполнение" if t.closed else "Ожидание решения на дату среза"
        duration = "прошло" if t.closed else "прошло не менее"
        findings.append((key, label, f"{t.RequestType}, {t.ActivityName}, шаг {t.EventIndex}. "
                         f"С момента выдачи {duration} {t.seconds / 3600:.2f} рабочих ч "
                         f"({t.elapsed / 3600:.2f} календарных ч). Верхняя граница {t.HighSec / 3600:.2f} рабочих ч."))

roles = {"Проверка заявки": "specialist", "Доработка заявки": "requester",
         "Согласование руководителем": "manager", "Согласование бюджета": "finance",
         "Проверка договора": "legal", "Исполнение заявки": "procurement",
         "Внеплановая проверка": "auditor"}
print(pd.crosstab(done.ActivityName, done.Role).to_string())
print("Число возвратов:", log.Result.eq("return").groupby(log[pid]).sum().value_counts().to_dict())
print("Частые маршруты по типам:")
routes = log[log.EventType.str.endswith("_completed")].groupby(["RequestType", pid]).ActivityName.agg(" / ".join)
print(routes.groupby(level=0).value_counts().groupby(level=0).head(1).to_string())

for key, events in log.groupby(pid):
    kind = events.RequestType.iloc[0]
    completed = events[events.EventType == "task_completed"]
    required = ["Проверка заявки", "Согласование руководителем", "Согласование бюджета"]
    if kind == "contract":
        required.append("Проверка договора")
    if events.Result.iloc[-1] == "fulfilled":
        for step in required + ["Исполнение заявки"]:
            if step not in completed.ActivityName.values:
                findings.append((key, "Отсутствует решение", f"{kind}. Заявка выполнена, но нет закрытия этапа «{step}». "
                                 + "Порядок закрытий: " + " → ".join(completed.ActivityName)))
    orders = events[(events.EventType == "task_created") & (events.ActivityName == "Исполнение заявки")]
    for index in orders.EventIndex:
        pending = completed[completed.ActivityName.isin(required) & (completed.EventIndex > index)]
        if len(pending):
            steps = [f"{r.ActivityName} (шаг {r.EventIndex})" for r in pending.itertuples()]
            findings.append((key, "Преждевременная выдача задания", f"{kind}. Закупщик получил задание на шаге "
                             f"{index}. Позже закрыты: " + ", ".join(steps)))
    previous = None
    for t in completed.itertuples():
        expected = roles[t.ActivityName]
        if t.Role != expected:
            same = "совпадает" if t.UserId == events.UserId.iloc[0] else "не совпадает"
            findings.append((key, "Решение сотрудника другой роли",
                             f"Шаг {t.EventIndex}, {t.ActivityName}. Вместо {expected} решение {t.Result} принял "
                             f"{t.Role}. UserId исполнителя {same} с инициатором."))
        if previous and t.ActivityName == previous.ActivityName:
            findings.append((key, "Две проверки подряд", f"{t.ActivityName}, шаги {previous.EventIndex} и "
                             f"{t.EventIndex}. Разные TaskId, между проверками нет возврата на доработку."))
        previous = t
    returns = completed[completed.Result == "return"]
    if len(returns) > 1:
        findings.append((key, "Несколько циклов доработки",
                         f"Возвратов {len(returns)}, обычно 0 или 1. Номера решений: " + ", ".join(returns.EventIndex.astype(str))))
    audit = completed[completed.Role == "auditor"]
    if len(audit):
        budget = completed.loc[completed.ActivityName == "Согласование бюджета", "EventIndex"].tolist()
        findings.append((key, "Проверить основание контроля", f"Сотрудник auditor закрыл задания на шагах "
                         f"{audit.EventIndex.tolist()}. Согласование бюджета на шаге {budget[0]}. Уточнить причину контроля."))

report = pd.DataFrame(findings, columns=[pid, "AnomalyType", "Explanation"]).sort_values(["AnomalyType", pid])
assert not report.duplicated().any() and report[pid].isin(log[pid]).all()
report.to_csv(out / "anomalies.csv", index=False)
print(report.AnomalyType.value_counts())
print("Строк:", len(report), "заявок:", report[pid].nunique())
