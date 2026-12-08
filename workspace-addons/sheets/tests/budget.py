"""The travel budget of the approved draft (ORCH-3163) as a real .xlsx: 5 countries, 13 weeks, formulas, 2 sheets."""

from __future__ import annotations

from pathlib import Path

ROWS = [
    # country, weeks, currency, 1 CHF =, lodging, food, transport, activities (per week, two people, local money)
    ("Colombia", 4, "COP", 4700, 840000, 560000, 280000, 420000),
    ("Peru", 4, "PEN", 4.3, 770, 600, 390, 650),
    ("Bolivia", 2, "BOB", 8.0, 1100, 700, 500, 1400),
    ("Chile", 2, "CLP", 1100, 420000, 260000, 180000, 200000),
    ("Argentina", 1, "ARS", 1200, 330000, 240000, 180000, 120000),
]
HEAD = [
    "Country",
    "Weeks",
    "Currency",
    "1 CHF =",
    "Lodging / wk",
    "Food / wk",
    "Transport / wk",
    "Activities / wk",
    "Total CHF",
]


def make(path: Path) -> Path:
    import ironcalc

    m = ironcalc.create("Budget", "en", "UTC")
    m.rename_sheet(0, "Budget")
    m.new_sheet()
    m.rename_sheet(1, "Rates")

    def bold(sheet, r, c):
        st = m.get_cell_style(sheet, r, c)
        st.setdefault("font", {})["b"] = True
        m.set_cell_style(sheet, r, c, st)

    for c, h in enumerate(HEAD, 1):
        m.set_user_input(0, 1, c, h)
        bold(0, 1, c)
    for i, row in enumerate(ROWS):
        r = i + 2
        for c, v in enumerate(row, 1):
            m.set_user_input(0, r, c, str(v))
        m.set_user_input(0, r, 9, f"=ROUND(SUM(E{r}:H{r})*B{r}/D{r},0)")
    last = len(ROWS) + 1
    t = last + 1
    m.set_user_input(0, t, 1, "Total")
    m.set_user_input(0, t, 2, f"=SUM(B2:B{last})")
    m.set_user_input(0, t, 9, f"=SUM(I2:I{last})")
    for c in (1, 2, 9):
        bold(0, t, c)
    m.set_user_input(0, t + 1, 1, "Budget")
    m.set_user_input(0, t + 1, 9, "8000")
    m.set_user_input(0, t + 2, 1, "Left")
    m.set_user_input(0, t + 2, 9, f"=I{t + 1}-I{t}")
    m.set_user_input(1, 1, 1, "Currency")
    m.set_user_input(1, 1, 2, "1 CHF =")
    for i, row in enumerate(ROWS):
        m.set_user_input(1, i + 2, 1, row[2])
        m.set_user_input(1, i + 2, 2, str(row[3]))
    for r in range(2, t + 3):
        for c in (5, 6, 7, 8, 9):
            st = m.get_cell_style(0, r, c)
            st["num_fmt"] = "#,##0"
            m.set_cell_style(0, r, c, st)
    m.evaluate()
    path.parent.mkdir(parents=True, exist_ok=True)
    m.save_to_xlsx(str(path))
    return path


if __name__ == "__main__":
    import sys

    print(make(Path(sys.argv[1])))
