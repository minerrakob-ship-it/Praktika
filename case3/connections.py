from pathlib import Path
import sys
import pandas as pd

base = Path(sys.argv[1])
out = Path(__file__).resolve().parent

def fields(table):
    path = base / "db_structure" / (table + ".csv")
    return path.read_text(encoding="utf-8-sig").splitlines()[0].split(";")

def read(table, columns):
    return pd.read_csv(base / (table + ".csv"), sep=";", names=fields(table),
                       usecols=columns, dtype=str, na_values=["\\N"])

times = ["created_at", "accepted_at", "used_at", "expires_at"]
codes = read("device_code", ["id", "accepted_by_user_id"] + times)
assert codes.id.is_unique
for name in times:
    codes[name] = pd.to_datetime(codes[name], format="mixed")
codes = codes[codes.expires_at < "2026-09-29"]
assert (codes.expires_at - codes.created_at).eq(pd.Timedelta(minutes=5)).all()
assert codes.loc[codes.accepted_at.isna(), "used_at"].isna().all()
accepted = codes.dropna(subset=["accepted_at"]).copy()
accepted["delay"] = (accepted.used_at - accepted.accepted_at).dt.total_seconds()
assert accepted.delay.dropna().ge(0).all()
assert (accepted.used_at.dropna() <= accepted.loc[accepted.used_at.notna(), "expires_at"]).all()
assert accepted.accepted_by_user_id.notna().all()
print("Выдано, принято, использовано:", len(codes), len(accepted), accepted.delay.count())
print("Медиана задержки, с:", accepted.delay.median())
accepted["Группа"] = pd.cut(accepted.delay, [-1, 5, 15, 300],
                           labels=["До 5 с", "Свыше 5 до 15 с", "Свыше 15 с"])
accepted["Группа"] = accepted["Группа"].cat.add_categories("Нет отметки").fillna("Нет отметки")
summary = accepted.groupby("Группа", observed=True).agg(
    Кодов=("id", "size"), Аккаунтов=("accepted_by_user_id", "nunique"))
summary.to_csv(out / "codes.csv")
print(summary)
accounts = set(accepted.accepted_by_user_id)
print("Аккаунты с принятыми кодами:", len(accounts))
metrics = []
for m in ("02", "05"):
    path = base / f"user_connection_logs_{m}_26.csv"
    events = pd.read_csv(path, sep=";", dtype=str)
    assert list(events.columns) == fields("user_connection_logs")
    assert events.id.is_unique
    assert events[["user_id", "node_id", "created_at"]].notna().all().all()
    events["time"] = pd.to_datetime(events.created_at, format="mixed")
    assert events.time.dt.month.eq(int(m)).all() and events.time.dt.year.eq(2026).all()
    events = events.sort_values(["user_id", "time"])
    assert not events.duplicated(["user_id", "time"]).any()
    users = events.user_id
    accounts.update(users.unique())
    by_user = events.groupby("user_id")
    gap = by_user.time.diff().dt.total_seconds()
    same = events.node_id.eq(by_user.node_id.shift())
    back = events.node_id.eq(by_user.node_id.shift(2))
    print("Месяц, записей, аккаунтов, узлов:", m, len(events), users.nunique(), events.node_id.nunique())
    for limit in [30, 60, 120]:
        short = gap.le(limit)
        repeat = short & same
        switch = short & ~same
        triple = repeat & repeat.shift(1, fill_value=False)
        aba = switch & switch.shift(1, fill_value=False) & back
        for label, mask in [("A-A", repeat), ("A-B", switch), ("A-A-A", triple), ("A-B-A", aba)]:
            metrics.append([f"2026-{m}", limit, label, mask.sum(), users[mask].nunique(), users.nunique()])
table = pd.DataFrame(metrics, columns=["Месяц", "Порог_сек", "Путь", "Фрагменты", "Аккаунты", "Всего_аккаунтов"])
table["Доля_аккаунтов_проц"] = (100 * table.Аккаунты / table.Всего_аккаунтов).round(2)
print(table.to_string(index=False))
ids = read("users", ["id"])
print("Аккаунты в трёх выборках без повторов:", len(accounts))
assert ids.id.is_unique and not accounts.difference(ids.id)
table.to_csv(out / "sequences.csv", index=False)
