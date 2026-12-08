# Project 1 — Expense Tracker: Complete 0 → 100 Guide

> Indha guide project-la irukkura **ovvoru file, ovvoru tool, ovvoru library, ovvoru Python concept**-um
> enna, yen, enga use aagudhu-nu explain pannum. Code-ai pakkathula open panni vechu padi.
> Ovvoru section mudinjadhum, andha code-ai paakama explain panna try pannu.

## Ulladakkam (Contents)

0. [Eppadi padikkanum](#0-eppadi-padikkanum)
1. [Project enna pannudhu](#1-project-enna-pannudhu)
2. [Development tools (uv, pytest, Ruff, mypy, Git)](#2-development-tools)
3. ["Framework illaya?" — Standard library mattum yen](#3-framework-illaya)
4. [Standard library modules — ovvonnum detail-a](#4-standard-library-modules)
5. [Architecture — ovvoru file-oda responsibility](#5-architecture)
6. [Execution flow — 3 commands trace](#6-execution-flow)
7. [Python concepts — Level 1 to Level 5](#7-python-concepts-level-1-to-5)
8. [Money deep dive — Decimal & paise](#8-money-deep-dive)
9. [Database deep dive — SQLite](#9-database-deep-dive)
10. [Files deep dive — CSV, JSON, backup](#10-files-deep-dive)
11. [Error handling design](#11-error-handling-design)
12. [Logging](#12-logging)
13. [Testing deep dive](#13-testing-deep-dive)
14. [Roadmap requirements → code mapping](#14-roadmap-requirements--code-mapping)
15. [Completion gate — questions, debugging, rebuild exercises](#15-completion-gate)

---

## 0. Eppadi padikkanum

Indha order-la padi. Ovvoru step-layum code-ai open pannu.

| Day | Padikka vendiyadhu | File |
|---|---|---|
| 1 | Section 1, 2: run panni paaru, tools purinjukko | `pyproject.toml` |
| 2 | Section 8: money | `money.py` |
| 3 | Section 7 Level 1–3, models | `models.py`, `errors.py` |
| 4–5 | Section 9: database | `repository.py` |
| 6 | Pure functions, reports | `reports.py` |
| 7 | Service layer | `service.py` |
| 8 | Section 10: files | `transfer.py` |
| 9 | CLI, logging, config | `cli.py`, `config.py` |
| 10–11 | Section 13: tests | `tests/` |
| 12+ | Section 15: rebuild exercises, then the completion gate | blank files |

**Golden rule:** padichadhum adhe function-ai blank file-la thirumba ezhudhu. Ezhudha mudiyalana innum purinjukala-nu artham.

---

## 1. Project enna pannudhu

Terminal-la run aagura personal finance tracker.

```bash
cd "/home/blackman/Python projects/expense-tracker"
uv run expense-tracker add income 50000 salary --date 2026-12-01
uv run expense-tracker add expense 120.50 food --note lunch
uv run expense-tracker budget food 3000
uv run expense-tracker summary
```

| Feature | Command |
|---|---|
| Add income/expense | `add KIND AMOUNT CATEGORY [--date] [--note]` |
| List + filter | `list [--month] [--from --to] [--kind] [--category]` |
| Edit (only given fields) | `edit ID --amount 150` |
| Delete | `delete ID` |
| Month report + budgets | `summary [--month]` |
| Month-by-month table | `monthly [--year]` |
| Monthly category budget | `budget CATEGORY AMOUNT [--month]` |
| CSV export/import | `export FILE`, `import FILE` |
| JSON backup/restore | `backup FILE`, `restore FILE --yes` |

Data `~/.local/share/expense-tracker/expenses.db`-la save aagum. App close panni thirumba open pannalum data irukkum.

---

## 2. Development tools

Ivai **development time**-la mattum use aagum. App run aaga ivai thevai illa (runtime dependencies = **zero**).

### 2.1 Python 3.14
- **Enna:** Interpreter. Un `.py` code-ai bytecode-a compile panni execute pannum.
- **Yen 3.14:** Un system-la already irundhudhu. Roadmap 3.13 sonnadhu, but Project 1 standard library mattum use pannudhu, so compatibility risk illa.
- **Gavanikka vendiyadhu:** `cli.py`-la Ruff formatter `except (A, B):`-ai `except A, B:`-nu maathum. Idhu 3.14-oda pudhu syntax (PEP 758), 3.13-la work aagadhu. Indha project-la ippo andha line illa, but Ruff adha seiyum-nu theriyanum.

### 2.2 uv: package & project manager
- **Enna:** Python version, virtual environment, dependencies ellathaiyum manage pannura oru tool (Rust-la ezhudhunadhu, romba fast).
- **Enna pannudhu indha project-la:**
  - `uv init --package`: `src/` layout-oda project create pannidhu
  - `uv add --dev pytest ruff mypy`: dev dependencies add pannidhu
  - `uv run <cmd>`: `.venv`-kulla command run pannum (activate panna thevai illa)
  - `uv sync`: `uv.lock` padi exact versions install pannum
- **Alternatives:** `pip` + `venv` (manual, lockfile illa), Poetry, PDM, Conda.
- **Yen uv:** Oru tool-la ellam varudhu, lockfile kidaikudhu, fast.

### 2.3 Project files

| File | Enna | Note |
|---|---|---|
| `pyproject.toml` | Project metadata, dependencies, tool settings (PEP 621 standard) | Human-edited |
| `uv.lock` | Ovvoru package-oda exact resolved version + hash | **Git-la commit pannu, manual-a edit pannadha** |
| `.python-version` | `3.14`: uv indha interpreter use pannum | |
| `.venv/` | Virtual environment: indha project-oda private Python + packages | Git-la poga koodadhu (`.gitignore`) |
| `.gitignore` | Git ignore panna vendiya files | `*.db`, logs, `.venv` |
| `CLAUDE.md` | Claude Code-kku project rules | |

**`pyproject.toml`-la mukkiyamana parts:**
```toml
[project.scripts]
expense-tracker = "expense_tracker:main"
```
Idhu dhaan `expense-tracker` command-ai create pannudhu. uv install pannumbodhu `.venv/bin/expense-tracker`-nu oru chinna script create aagum. Adhu `from expense_tracker import main; sys.exit(main())` run pannum. `main()` return panra `int` dhaan **exit code** aagum.

```toml
[dependency-groups]
dev = ["mypy", "pytest", "ruff"]     # development-ku mattum
```

### 2.4 `src/` layout: yen?
```
src/expense_tracker/...   ← package
tests/...
```
Project root-la package irundha, tests **install aagadha** local folder-ai import pannidum. `src/` layout-la installed package-ai test pannuvom, adhanaala packaging bugs seekiram theriyum. uv package-ai `.venv`-la "editable" mode-la install pannum. So code maathina udane effect varum.

### 2.5 pytest: testing framework
- **Enna:** `test_*.py` files-la irukkura `test_*` functions-ai kandupidichu run pannum. Plain `assert` use pannalam.
- **Alternative:** stdlib `unittest` (class-based, verbose).
- **Yen pytest:** Fixtures, parametrize, readable failure messages. Section 13-la detail.
- Command: `uv run pytest` (`-q` quiet, `-x` first fail-la stop, `-k name` filter, `-v` verbose)

### 2.6 Ruff: linter + formatter
- **Linter** (`ruff check`): bugs and bad patterns kandupidikkum. Indha project-la enabled rules (`pyproject.toml`):
  - `E`, `F`: pycodestyle errors, Pyflakes (unused import, undefined name)
  - `I`: import sorting
  - `B`: Bugbear (common bugs, e.g. mutable default args)
  - `UP`: pyupgrade (pudhu Python syntax use pannu)
  - `SIM`: simplify (e.g. nested `with` → single `with`)
- **Formatter** (`ruff format`): code style auto-fix (Black-compatible).
- **Alternatives:** flake8 + isort + black (3 tools), pylint.

### 2.7 mypy: static type checker
- **Enna:** Code-ai **run pannama** type hints vechu type errors kandupidikkum.
- `strict = true`: ella functions-um fully typed-a irukkanum.
- **Real example (indha project build pannumbodhu nadandhadhu):** `service.py`-la `replace(current, **changes)`-la `changes: dict[str, object]` irundhudhu. mypy sonnadhu: "`kind` expects `Kind`, but you gave `object`". Adhanaala ovvoru field-um explicit-a pass panra maadhiri code-ai maathinen. Ippo mypy ovvoru field type-um check pannum.
- **Alternatives:** pyright, ty (Astral, Ruff makers).
- Runtime-la type hints enforce **aagadhu**. Adhanaala dhaan `Transaction.__post_init__` runtime-la check pannudhu.

### 2.8 Git
`uv init` already `git init` pannidichu. Commit innum pannala. Nee review pannitu pannu:
```bash
git add . && git commit -m "Expense tracker: models, SQLite, reports, CSV/JSON, CLI, tests"
```

---

## 3. Framework illaya?

**Project 1-la framework or third-party runtime library edhuvum illa.** Idhu roadmap-oda deliberate decision:

> "Framework overhead illama Python core + built-in modules understand panna"

| Normally use pannuvom | Indha project-la badhila | Yen |
|---|---|---|
| Click / Typer (CLI framework) | `argparse` | Typer `@app.command` decorator ulla enna nadakkudhu-nu purinjukka |
| SQLAlchemy (ORM) | `sqlite3` + raw SQL | SQL, transactions, constraints direct-a kathukka. Project 3-la SQLAlchemy varum |
| Pydantic (validation) | `dataclass` + `__post_init__` | Validation concept-ai purinjukka. Project 3-la Pydantic varum |
| pandas (reports) | `defaultdict`, loops, comprehensions | Grouping/aggregation logic manually ezhudha |
| loguru | `logging` | Standard logging architecture |

Project 3-la FastAPI + SQLAlchemy + Pydantic use pannumbodhu, "idhu ulla enna pannudhu"-nu unakku theriyum. Adhudhaan goal.

---

## 4. Standard library modules

Ovvoru module-kum: **Enna**, **Enga use aagudhu**, **Tiny example**, **Alternative**.

### 4.1 `argparse`: command-line parsing
- **Enna:** `sys.argv` (terminal words list)-ai parse panni, validate panni, `--help` generate pannum.
- **Enga:** `cli.py` → `build_parser()`
- **Key features used:**
  ```python
  parser.add_argument("--db", type=Path)              # type= converts text to Path
  commands = parser.add_subparsers(dest="command", required=True)  # git-style subcommands
  p.add_argument("kind", type=str.lower, choices=KIND_CHOICES)     # lowercase, then must be in list
  p.add_argument("--from", dest="start")              # 'from' is a Python keyword, so store as args.start
  p.add_argument("--yes", action="store_true")        # flag: present = True
  group = p.add_mutually_exclusive_group()            # --month OR --from, not both
  sub.set_defaults(handler=cmd_add)                   # attach a function to the subcommand
  ```
- **Dispatch pattern:** ovvoru subcommand-um `set_defaults(handler=...)` vechu oru function attach pannudhu. `main()` just `args.handler(service, args)` call pannum. `if command == "add": ... elif ...` chain thevai illa.
- Bad syntax kudutha argparse usage print panni `SystemExit(2)` raise pannum (test: `test_bad_syntax_exits_with_code_2`).
- **Alternatives:** Click, Typer (Typer = type hints-la irundhu argparse-maadhiri parser build pannum).

### 4.2 `sqlite3`: database
Section 9-la full detail. Short-a:
```python
conn = sqlite3.connect("file.db")
conn.row_factory = sqlite3.Row
row = conn.execute("SELECT * FROM transactions WHERE id = ?", (5,)).fetchone()
row["kind"]
with conn:   # commit or rollback
    conn.execute("INSERT ...", params)
```

### 4.3 `decimal`: exact decimal arithmetic
- **Enga:** `money.py` → `parse_amount()`
- Section 8-la detail. `Decimal("0.1") + Decimal("0.2") == Decimal("0.3")` → `True`. float-la `False`.

### 4.4 `datetime`: dates
- **Enga:** `models.py` (`parse_date`, `parse_month`, `month_key`), `transfer.py` (`datetime.now(UTC)`)
  ```python
  date.fromisoformat("2026-12-05")      # -> date(2026, 12, 5); invalid -> ValueError
  date(2026, 12, 5).isoformat()         # -> "2026-12-05"
  datetime.strptime("2026-1", "%Y-%m")  # parse with a format
  datetime.now(UTC)                     # timezone-aware current time
  ```
- `date` vs `datetime`: `date`-la time illa. Transaction-ku day mattum podhum.
- **Naive vs aware:** `datetime.now()` timezone illama (naive). `datetime.now(UTC)` aware. Backup timestamp-ku aware use pannirukom.

### 4.5 `calendar`: month lengths
- **Enga:** `reports.py` → `month_bounds()`
  ```python
  calendar.monthrange(2028, 2)   # -> (weekday_of_1st, 29)  leap year!
  ```
- Feb-la 28-a 29-a? Leap year rules (4, 100, 400) nee ezhudha vendam.

### 4.6 `enum`: fixed set of values
- **Enga:** `models.py` → `Kind`, `Category`
  ```python
  class Kind(StrEnum):
      INCOME = "income"
      EXPENSE = "expense"

  Kind("income")          # -> Kind.INCOME   (lookup by value)
  Kind("loan")            # -> ValueError
  Kind.INCOME == "income" # True: StrEnum members ARE strings
  list(Kind)              # iterate all members
  ```
- **Yen plain string illa:** `"expnese"` typo-ai Python catch pannadhu. `Kind.EXPNESE`-ku AttributeError varum, mypy-um catch pannum.
- **Yen `StrEnum`:** f-strings, SQL parameters, CSV writer ellam string-a direct-a use pannalam.

### 4.7 `dataclasses`: data classes
- **Enga:** `Transaction`, `Budget`, `Summary`, `BudgetStatus`, `MonthReport`, `TransactionFilter`, `ImportResult`
  ```python
  @dataclass(frozen=True, slots=True)
  class Budget:
      category: Category
      month: str
      limit_paise: int
  ```
  `@dataclass` automatic-a `__init__`, `__repr__`, `__eq__` generate pannum.
- `frozen=True`: create aana appuram maatha mudiyadhu (`FrozenInstanceError`). Maathanumna `dataclasses.replace(obj, field=new)`. Adhu **pudhu object** create pannum, `__post_init__` thirumba run aagum.
- `slots=True`: `__dict__` illa, fixed attributes, less memory.
- `field(default_factory=list)`: `transfer.py` → `ImportResult.errors`. Section 7.4-la "mutable default trap" paaru.
- `__post_init__`: generated `__init__` mudinjadhum run aagum. Validation-ku perfect place.
- **Alternatives:** plain class (boilerplate), `NamedTuple`, `attrs`, Pydantic (Project 3).

### 4.8 `typing`: type hints
| Used | Enga | Meaning |
|---|---|---|
| `int \| None` | everywhere | int or None (union) |
| `list[Transaction]`, `dict[Category, int]`, `tuple[date, date]` | everywhere | generic containers |
| `Self` | `Transaction.from_input`, `SQLiteRepository.__enter__` | "this class" (subclass-la subclass) |
| `Protocol` | `repository.py` → `TransactionRepository` | structural interface (Section 7.5) |
| `Any` | `transfer.py` JSON dicts | type unknown (JSON-la edhuvum varalam) |
| `def f[E: StrEnum](...)` | `models.py` → `parse_choice` | generic function, PEP 695 |

### 4.9 `collections`: `defaultdict`
- **Enga:** `reports.py` → `by_category`, `by_month`, `budget_status`
  ```python
  totals = defaultdict(int)
  totals["food"] += 100   # missing key auto-starts at int() == 0
  groups = defaultdict(list)
  groups["2026-12"].append(tx)  # missing key auto-starts at []
  ```
  Normal dict-la `if key not in d: d[key] = 0` check ovvoru dhadavaiyum ezhudhanum.

### 4.10 `collections.abc`: abstract types for hints
`Callable`, `Iterable`, `Iterator`, `Sequence`, `Mapping`:
- `Iterable[Transaction]` (`reports.py`): list, tuple, generator, edhu vena kudukkalam, loop panna mudinja podhum.
- `Callable[[], date]` (`service.py` `today`): "argument illama call panna date return pannum function".
- `Mapping[str, str]` (`config.py`): `os.environ` or a plain dict. Tests dict pass pannudhu.
- `Sequence[str] | None` (`cli.main`): argv list.
- Rule: **parameters-ku wide type** (Iterable, Mapping), **return-ku specific type** (list, dict).

### 4.11 `contextlib`: `@contextmanager`
- **Enga:** `repository.py` → `atomic()`
  ```python
  @contextmanager
  def atomic(self):
      ...setup...
      yield           # the body of the `with` block runs here
      ...cleanup...
  ```
  Generator function-ai `with`-statement object-a maathum. Section 7.5 paaru.

### 4.12 `csv`
- **Enga:** `transfer.py` → `export_csv`, `_read_csv_rows`
  ```python
  with path.open("w", encoding="utf-8", newline="") as f:
      writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
      writer.writeheader(); writer.writerow({...})
  reader = csv.DictReader(f)   # each row -> dict keyed by header
  reader.line_num              # current line number (for error messages)
  ```
- **Yen `split(",")` illa:** note-la comma (`"lunch, tea"`) irundha quoting handle aaganum. csv module adha seiyum.
- `newline=""` mandatory (csv module docs). Illana Windows-la blank lines varum.

### 4.13 `json`
- **Enga:** `transfer.py` → `backup_json`, `restore_json`
  ```python
  text = json.dumps(obj, ensure_ascii=False, indent=2)  # Python -> JSON text
  obj = json.loads(text)                                 # JSON text -> Python
  ```
- JSON types: object→`dict`, array→`list`, string→`str`, number→`int/float`, true→`True`, null→`None`. **`date`, `Decimal`, Enum JSON-la illa.** Adhanaala `_transaction_to_dict` manual-a convert pannudhu (date → ISO string, enum → `.value`).
- `ensure_ascii=False`: `₹` and Tamil text `₹` aagama readable-a irukkum.

### 4.14 `pathlib`
- **Enga:** everywhere for files
  ```python
  p = Path.home() / ".local" / "share"   # / joins paths (OS-correct)
  p.parent.mkdir(parents=True, exist_ok=True)
  p.read_text(encoding="utf-8"); p.write_text(...)
  p.with_name(p.name + ".tmp"); tmp.replace(p)   # atomic rename
  ```
- **Alternative:** `os.path.join` strings (old style).

### 4.15 `os` and `sys`
- `os.environ` (`config.py`): environment variables (`EXPENSE_TRACKER_DB`, `XDG_DATA_HOME`).
- `sys.stderr` (`cli.py`): errors stderr-ku poganum, normal output stdout-ku. Output-ai `> file` redirect pannumbodhu errors screen-la theriyum.

### 4.16 `logging`
Section 12-la detail.

---

## 5. Architecture

```
            ┌──────────────────────────────────────────┐
 terminal → │ cli.py      argparse, print, exit codes  │  ← "outside world"
            └───────────────┬──────────────────────────┘
                            ↓ raw strings
            ┌──────────────────────────────────────────┐
            │ service.py  use cases (add, edit, report)│
            └───┬──────────────────┬──────────────┬────┘
                ↓                  ↓              ↓
     ┌──────────────────┐ ┌────────────────┐ ┌─────────────────┐
     │ repository.py    │ │ reports.py     │ │ transfer.py     │
     │ SQL, transactions│ │ pure maths     │ │ CSV / JSON files│
     └────────┬─────────┘ └────────────────┘ └─────────────────┘
              ↓
         SQLite file

  Shared by everyone: models.py (Transaction, Budget, Kind, Category)
                      money.py  (Decimal ↔ paise)
                      errors.py (exception hierarchy)
                      config.py (paths, logging setup)
```

**Dependency direction:** arrows keezha mattum dhaan pogum. `models.py` `cli.py`-ai import pannadhu. `reports.py` database-ai theriyadhu. Idhanaala:
- `reports.py`-ai database illama test pannalam
- Project 3-la `cli.py`-ku badhila FastAPI router vechaalum `service.py` maaradhu
- SQLite-ku badhila PostgreSQL vandha `repository.py` mattum maarum

### File-by-file

| File | Responsibility | Ivanga mattum dhaan... |
|---|---|---|
| `errors.py` | Exception classes | |
| `money.py` | text ↔ paise ↔ display | Decimal use pannuvaanga |
| `models.py` | Domain types + validation | "valid transaction"-na enna-nu define pannuvaanga |
| `repository.py` | Database access | SQL ezhudhuvaanga |
| `reports.py` | Calculations | (pure: I/O illa) |
| `service.py` | Use cases, glue | logging of business events |
| `transfer.py` | CSV/JSON | file formats theriyum |
| `config.py` | Paths, logging setup | environment variables padippaanga |
| `cli.py` | User interface | `print()` pannuvaanga |
| `__init__.py` | Package marker, exposes `main` | |
| `__main__.py` | `python -m expense_tracker` support | |

**Design principles used:**
- **Separation of concerns / Single Responsibility (SOLID "S")**: ovvoru module-kum oru job.
- **Dependency Inversion (SOLID "D")**: `ExpenseService` `TransactionRepository` *Protocol*-ai depend pannudhu, concrete `SQLiteRepository`-ai illa.
- **Dependency Injection**: `ExpenseService(repository, today=...)`: dependencies outside-la irundhu varudhu.
- **Repository pattern**: storage details oru class-kulla hide aagudhu.
- **Functional core, imperative shell**: `reports.py` pure. I/O (DB, files, print) edges-la mattum.

---

## 6. Execution flow

### 6.1 `expense-tracker add expense 120.50 food --note lunch`

```
1. .venv/bin/expense-tracker  →  expense_tracker.main()   (__init__.py re-exports cli.main)
2. cli.main(argv=None)
   ├─ build_parser().parse_args()   → Namespace(kind='expense', amount='120.50',
   │                                    category='food', date='', note='lunch',
   │                                    handler=cmd_add, db=None, verbose=False)
   ├─ default_db_path()             → ~/.local/share/expense-tracker/expenses.db
   ├─ mkdir parent; configure_logging(expenses.db.log)
   └─ with SQLiteRepository(db_path) as repository:      ← __enter__
        │   __init__: connect, row_factory, PRAGMA foreign_keys, _migrate()
        ├─ ExpenseService(repository)
        └─ args.handler(service, args)  → cmd_add
             └─ service.add('expense','120.50','food','','lunch')
                  ├─ Transaction.from_input(...)
                  │    ├─ parse_choice(Kind,'expense')     → Kind.EXPENSE
                  │    ├─ parse_amount('120.50')           → 12050
                  │    ├─ parse_choice(Category,'food')    → Category.FOOD
                  │    ├─ parse_date('', today)            → date.today()
                  │    └─ Transaction(...) → __post_init__ validates
                  ├─ repository.add(tx)
                  │    └─ with self.atomic(): INSERT ... VALUES (?,?,?,?,?,?)  → COMMIT
                  │       return replace(tx, id=cursor.lastrowid)
                  └─ logger.info("Added transaction id=...")  → log file
             print("Saved: #2 ...")
      ← __exit__ → connection.close()
3. return 0  → process exit code 0
```

**Error path:** `parse_amount("abc")` → `ValidationError` raise → `service.add` stop → `cmd_add` stop → `with` block `__exit__` connection close pannum → `main()`-la `except ExpenseTrackerError` → stderr-la `Error: 'abc' is not a valid amount` → `return 1`. Database-ku edhuvum pogala.

### 6.2 `expense-tracker import bank.csv`

```
cmd_import → transfer.import_csv(repository, path)
  ├─ _read_csv_rows(path)          ← phase 1: read & validate, NO database
  │    open(encoding="utf-8-sig") → DictReader → header check (missing columns → DataFileError)
  │    for row: Transaction.from_input(...) → valid list  /  (line, message) errors list
  └─ with repository.atomic():     ← phase 2: one DB transaction
       for tx in valid:
           exists(tx)? → duplicates += 1
           else add(tx) → imported += 1      (add's own atomic() JOINS the outer one)
     COMMIT once at the end. Exception half-way → ROLLBACK everything.
```

### 6.3 `expense-tracker summary --month 2026-12`

```
service.month_report("2026-12")
  ├─ parse_month → "2026-12"
  ├─ transactions(month=...) → reports.month_bounds → (2026-12-01, 2026-12-31)
  │      → repository.find(TransactionFilter(start, end))  → SQL WHERE occurred_on >= ? AND <= ?
  ├─ reports.summarize(txs)           → Summary(income, expense)
  ├─ reports.by_category(txs)         → {RENT: 1500000, FOOD: 432050}
  └─ reports.budget_status(repository.find_budgets("2026-12"), txs)
→ MonthReport → cmd_summary prints it
```

---

## 7. Python concepts: Level 1 to 5

### Level 1: Basics

| Concept | Enga | Explain |
|---|---|---|
| Variables = names bound to objects | everywhere | `x = 5`: `x` is a *name* pointing to an int object. Box illa, label. |
| `int`, `str`, `bool`, `None` | everywhere | `amount_paise: int`, `note: str`, `verbose: bool`, `id: int \| None` |
| `bool` is a subclass of `int` | `models._check_positive_int` | `True == 1`! Adhanaala `isinstance(True, int)` → True. Separately reject pannirukom. |
| f-strings | `money.format_paise`, `cli.format_transaction` | `f"{rupees:,}"` → `1,234`. `f"{rest:02d}"` → `05`. `f"{x:<13}"` left-align width 13. `f"{x:>14}"` right-align. `{x!r}` → repr. |
| `if/elif/else` | everywhere | |
| `for` loop | `reports.summarize` | |
| `while` | (M1 menu; now argparse) | |
| Truthiness | `if not txs:`, `if clauses:` | empty list/str/dict/0/None = False |
| Chained comparison | `service.monthly_overview` | `1 <= year <= 9999` |
| `divmod` | `money.format_paise` | `divmod(12550, 100)` → `(125, 50)` |
| String methods | `.strip()`, `.lower()`, `.replace()`, `.split()`, `", ".join()` | |

### Level 2: Data structures & functions

| Structure | Enga | Yen idhu |
|---|---|---|
| `list` | `find()` results, `clauses`, `errors` | ordered, mutable, duplicates OK |
| `tuple` | `CSV_FIELDS`, SQL params `(tx_id,)`, `month_bounds` return | fixed, immutable, can be dict key. **Note:** `(x,)` comma needed for 1-tuple! |
| `dict` | `by_category` result, CSV rows, JSON | key → value lookup |
| `set` / `frozenset` | `REQUIRED_CSV_FIELDS - columns` | fast membership, set maths (difference) |

**Functions:**
```python
def make_transaction(kind, amount, category, date_text="", note="", *, today=None): ...
#                    positional-or-keyword   defaults            ^ after * = keyword-only
```
- **Default values**: `date_text=""`
- **Keyword-only args** (`*`): `Transaction.from_input(..., *, today=...)`, `service.edit(tx_id, *, kind=...)`. Caller name kudukka vendiyadhu, so wrong order mistakes varadhu.
- **`*args`-style unpacking**: `main(["--db", str(db_path), *args])` (test_cli) list-ai unpack pannudhu. `__exit__(self, *exc_info)` ella extra args-aiyum vaangudhu.
- **Return multiple values** = return a tuple: `return valid, errors` → `transactions, errors = _read_csv_rows(path)` (tuple unpacking).
- **Pure function**: same input → same output, side effects illa. `reports.py` full-um pure.
- **Scope**: function-kulla create panna variable function-kku local.

**Comprehensions & generator expressions:**
```python
[c.value for c in Category]                                    # list comprehension
{name: (row.get(name) or "").strip() for name in CSV_FIELDS}   # dict comprehension
{month: summarize(groups[month]) for month in sorted(groups)}  # dict comprehension
sum(tx.amount_paise for tx in txs if tx.kind is Kind.INCOME)   # generator expression: no list built
(int(part) for part in month.split("-"))                       # unpacked: year, m = (...)
```

**`sorted` with `key` + `lambda`:**
```python
sorted(totals.items(), key=lambda item: item[1], reverse=True)   # sort by value, biggest first
```

### Level 3: Modules, exceptions, files

**Modules & packages:**
- `src/expense_tracker/` = package (folder + `__init__.py`)
- `from expense_tracker.models import Transaction`: absolute import
- `__init__.py` `main`-ai re-export pannudhu → `from expense_tracker import main` work aagum
- `__all__ = ["main"]`: `from expense_tracker import *` enna export pannum-nu sollum
- `__main__.py` + `if __name__ == "__main__":` → `python -m expense_tracker` support. `__name__` direct-a run aana file-la `"__main__"`, import aana `"expense_tracker.__main__"`.
- `logging.getLogger(__name__)` → logger name `"expense_tracker.service"` maadhiri module path aagum.

**Exceptions:**
```python
try:
    amount = Decimal(cleaned)
except InvalidOperation:
    raise ValidationError(f"'{text}' is not a valid amount") from None
```
- `try / except / else / finally`: `_read_csv_rows`-la `else:` irukku (exception **varalana** mattum run aagum). `atomic()`-la `finally:` irukku (eppovum run aagum).
- **Custom exceptions + hierarchy:** Section 11.
- `raise X from None`: original exception chain-ai hide pannum. User `InvalidOperation: [<class 'decimal.ConversionSyntax'>]` paaka vendam.
- `raise X from error`: chain-ai keep pannum (debug-ku useful).
- **Multiple exception types:** `except (KeyError, TypeError, ValueError, AttributeError) as error:`
- **Re-raise:** `except BaseException: self._conn.close(); raise` (`SQLiteRepository.__init__`): cleanup panni adhe exception-ai thirumba throw pannum.

**Files:**
- `with path.open(...) as f:`: block mudinjadhum file auto-close
- **Encoding eppovum explicit-a kudu:** `encoding="utf-8"`. Default OS-ku OS maarum.
- Text vs binary: `read_text` vs `read_bytes` (test-la binary garbage file create panni encoding error test pannirukom)

### Level 4: OOP

| Concept | Enga | Explain |
|---|---|---|
| Class, instance, attribute, method | `SQLiteRepository` | `self._conn` = instance attribute |
| `__init__` | `SQLiteRepository.__init__` | constructor-maadhiri: object setup |
| "Private" by convention `_name` | `_conn`, `_migrate`, `_today` | Python block pannadhu. "Touch pannadha"-nu artham. |
| `@property` | `Transaction.signed_paise`, `BudgetStatus.exceeded` | method-ai attribute maadhiri read pannalam: `status.exceeded` (no `()`) |
| `@classmethod` | `Transaction.from_input` | alternative constructor; `cls` = the class |
| `@staticmethod` | `SQLiteRepository._row_to_transaction` | class-kulla irukkura plain function (`self` illa) |
| Dunder methods | `__enter__`, `__exit__`, `__post_init__` | Python special hooks |
| Inheritance | `ValidationError(ExpenseTrackerError, ValueError)` | **multiple inheritance**: rendu parent-um |
| Composition | `ExpenseService` *has a* repository | "is-a" illa, "has-a". Inheritance-ai vida flexible. |
| Identity `is` vs equality `==` | `tx.kind is Kind.INCOME` | Enum members singletons, so `is` safe. `None`-ku eppovum `is None`. |

### Level 5: Advanced

**5.1 Context managers (`with`)**

`with X as y:` → `y = X.__enter__()`, block run aagum, then `X.__exit__(exc_type, exc, tb)` **eppovum** run aagum (exception vandhaalum).

Indha project-la 3 types:
```python
# 1. Built-in: file
with path.open("w") as f: ...

# 2. Class with __enter__/__exit__: SQLiteRepository
with SQLiteRepository(path) as repo: ...   # __exit__ closes the connection

# 3. Generator + @contextmanager: atomic()
@contextmanager
def atomic(self):
    if self._in_transaction:      # nested? just run the body inside the outer transaction
        yield
        return
    self._in_transaction = True
    try:
        with self._conn:          # sqlite3's own context manager: commit / rollback
            yield                 # <-- the caller's with-block body runs here
    finally:
        self._in_transaction = False
```
Body-la exception vandha, adhu `yield` point-la "throw" aagum. `with self._conn` adha paathu ROLLBACK pannum, `finally` flag-ai reset pannum, exception caller-ku pogum.

Test-la combined `with`: `with pytest.raises(RuntimeError), repo.atomic():`

**5.2 Protocol (structural typing / "duck typing with types")**
```python
class TransactionRepository(Protocol):
    def add(self, tx: Transaction) -> Transaction: ...
```
`SQLiteRepository` `TransactionRepository`-ai **inherit pannala**. Aanaa same methods irukku, so mypy adha accept pannum. "If it walks like a duck..." Compare: Java interfaces-la explicit `implements` venum. ABC (`abc.ABC`) use pannina inheritance venum.

**5.3 Generics (PEP 695)**
```python
def parse_choice[E: StrEnum](enum_cls: type[E], text: str, label: str) -> E:
```
`E` = type variable, StrEnum-a irukkanum. `parse_choice(Kind, ...)` → return type `Kind`. `parse_choice(Category, ...)` → `Category`. Oru function, rendu type-kum correct type info.

**5.4 Walrus operator `:=`**
```python
if missing := REQUIRED_CSV_FIELDS - columns:   # assign AND test
    raise DataFileError(...missing...)
```

**5.5 `match` / `case` (structural pattern matching)**
```python
match tx.kind:
    case Kind.INCOME: income += tx.amount_paise
    case Kind.EXPENSE: expense += tx.amount_paise
```
**Trap:** `case INCOME:` (bare name) ellathaiyum match panni `INCOME` variable-ku assign pannum! Dotted name (`Kind.INCOME`) dhaan value-a compare pannum.

**5.6 Closures & `nonlocal`**
`tests/test_transfer.py` → `flaky_add` outer function-oda `calls` variable-ai `nonlocal` vechu modify pannudhu. `test_cli.py` → `run` fixture `_run` closure return pannudhu, adhu `db_path`, `capsys`-ai "remember" pannum.

**5.7 Functions as values (first-class functions)**
- `type=str.lower` (argparse): method-ai value-a pass pannudhu
- `set_defaults(handler=cmd_add)`, `args.handler(...)`: function-ai store panni appuram call pannudhu
- `today: Callable[[], date] = date.today`: **call pannama** function-ai pass pannudhu (`date.today` not `date.today()`)
- Type alias: `Handler = Callable[[ExpenseService, argparse.Namespace], None]`

---

## 8. Money deep dive

**Problem:**
```python
>>> 0.1 + 0.2
0.30000000000000004
```
float binary-la store aagum. 0.1-ai binary-la exact-a ezhudha mudiyadhu (1/3-ai decimal-la ezhudha mudiyadha maadhiri). Money-la idhu paise errors-a varum.

**Solution: 2 steps:**
1. **Input → `Decimal`** (exact base-10): `Decimal("120.50")`. **Important:** string-la irundhu create pannu. `Decimal(120.50)` float-oda error-aiyum copy pannum.
2. **Store as `int` paise:** `12050`. Integers eppovum exact. SQLite INTEGER column. Adding = simple int addition.

`parse_amount` checks (order mukkiyam):
```python
cleaned = text.strip().replace(",", "")     # "1,250.75 " -> "1250.75"
Decimal(cleaned)                            # "abc" -> InvalidOperation
amount.is_finite()                          # Decimal("NaN"), Decimal("Infinity") are valid Decimals!
amount <= 0                                 # zero/negative rejected
amount.as_tuple().exponent < -2             # "10.123" -> exponent -3 -> 3 decimal places
paise > MAX_PAISE                           # "1e20" -> absurd
```
`exponent` NaN-ku `'n'` string-a irukkum. Adhanaala `isinstance(exponent, int)` check. mypy-um adha kettudhu.

Display: `format_paise(12550)`: `divmod` → `(125, 50)` → `"₹125.50"`. CSV-ku `paise_to_text` (symbol, comma illa) so `parse_amount` thirumba padikka mudiyum (round-trip test irukku).

Percent: `spent * 100 // limit` → integer division, float illa.

---

## 9. Database deep dive

### 9.1 SQLite enna
Server illa. Database = **oru file**. Python-la built-in. Real SQL, transactions, constraints ellam irukku. Phone apps, browsers ellam use pannudhu.

### 9.2 Schema (`repository.py` → `SCHEMA_V1`)

```sql
CREATE TABLE IF NOT EXISTS transactions (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL CHECK (kind IN ('income', 'expense')),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    category     TEXT    NOT NULL REFERENCES categories (name),
    occurred_on  TEXT    NOT NULL CHECK (date(occurred_on) IS occurred_on),
    note         TEXT    NOT NULL DEFAULT ''
) STRICT;
```

| Part | Meaning |
|---|---|
| `INTEGER PRIMARY KEY` | unique id; NULL insert panna SQLite next id kudukkum (rowid alias). `AUTOINCREMENT` illa, so deleted *highest* id reuse aagalam. |
| `NOT NULL` | value kandippa venum |
| `CHECK (...)` | rule false-na `IntegrityError` |
| `REFERENCES categories (name)` | **foreign key**: categories table-la illadha category store panna mudiyadhu |
| `date(x) IS x` | SQLite `date('2026-02-30')` → `'2026-03-02'` (≠ input → fail). `date('garbage')` → NULL. **Yen `IS`, `=` illa:** `NULL = 'x'` result NULL. CHECK NULL-ai **pass**-a eduthukkum! `IS` NULL-ai false-a treat pannum. |
| `STRICT` | type enforcement. `"five"` INTEGER column-la reject. **Note:** `"5"` lossless-a 5-a convert aagi accept aagum (test-la idha kandupidichom). |
| `DEFAULT ''` | value kudukkalana `''` |

Other tables:
- `categories (name PRIMARY KEY)`: Enum members startup-la `INSERT OR IGNORE` pannudhu
- `budgets`: **composite primary key** `(category, month)`: oru category-ku oru month-ku oru budget dhaan
- `CREATE INDEX ... ON transactions (occurred_on)`: date range queries fast-a irukka (book index maadhiri)

**Defense in depth:** models.py validate pannudhu, **adhukku mela** database-um validate pannudhu. Yaaravadhu `sqlite3` shell-la manual-a insert pannalum bad data poga mudiyadhu. Test: `test_database_constraints_block_bad_rows_even_without_models`.

### 9.3 Connection setup
```python
self._conn = sqlite3.connect(path)
self._conn.row_factory = sqlite3.Row     # row["kind"] instead of row[1]
self._conn.execute("PRAGMA foreign_keys = ON")   # OFF by default, per connection!
```

### 9.4 Parameterized queries (SQL injection prevention)
```python
# WRONG: never do this
conn.execute(f"SELECT * FROM transactions WHERE note = '{user_text}'")
# user_text = "x'; DROP TABLE transactions; --"  → disaster

# RIGHT
conn.execute("SELECT * FROM transactions WHERE note = ?", (user_text,))
```
`?` value-ai SQL code-a illama **data**-va anuppum. Test: `test_sql_injection_text_is_stored_as_plain_text`.

`find()`-la SQL string build pannudhu, aana **fixed text pieces mattum** (`"kind = ?"`). User values eppovum `params` list-la dhaan pogum.

### 9.5 Transactions: COMMIT / ROLLBACK
**Atomicity:** pala changes → ellam nadakkanum, illana edhuvum nadakka koodadhu.

Python `sqlite3` (default "legacy" mode) INSERT/UPDATE/DELETE-ku munnadi automatic-a `BEGIN` pannum. Nee commit pannanum.
```python
with conn:        # NOT closing the connection! Only:
    ...           #   success   -> conn.commit()
                  #   exception -> conn.rollback()
```

`atomic()` nesting support pannudhu:
```
import_csv:  with atomic():           ← outer: real BEGIN ... COMMIT
                 add(tx1)  → with atomic(): (nested → just yield)
                 add(tx2)  → with atomic(): (nested → just yield)
                 💥 error  → ROLLBACK → tx1 also gone
```
Test: `test_atomic_rolls_back_everything_on_error`, `test_import_failure_half_way_rolls_back`.

### 9.6 CRUD
| Operation | SQL | Method |
|---|---|---|
| Create | `INSERT INTO ... VALUES (?, ...)` → `cursor.lastrowid` | `add` |
| Read | `SELECT * ... WHERE id = ?` → `fetchone()` (None if missing) | `get`, `find` |
| Update | `UPDATE ... SET ... WHERE id = ?` → `cursor.rowcount` (0 = not found) | `update` |
| Delete | `DELETE ... WHERE id = ?` → `rowcount` | `delete` |
| Upsert | `INSERT ... ON CONFLICT (category, month) DO UPDATE SET limit_paise = excluded.limit_paise` | `set_budget` |

`excluded` = insert panna try panna new row.

### 9.7 Schema versioning (migrations)
`PRAGMA user_version`: SQLite file-la oru integer store pannalam. Pudhu DB = 0 → schema create → 1. Future v2 vandha: `if version < 2: ALTER TABLE ...; PRAGMA user_version = 2`. App-ai vida pudhu DB-ai open panna refuse pannum (`DataFileError`). Project 3-la idhukku Alembic tool use pannuvom.

### 9.8 Dates as TEXT
SQLite-la DATE type illa. ISO format `YYYY-MM-DD` text-a store pannom. ISO format alphabetical-a sort pannalum date order-la dhaan varum, so `occurred_on >= ?` correct-a work aagum.

---

## 10. Files deep dive

### 10.1 CSV import: 2 phases
1. **Read & validate** (DB touch pannama). Errors line number-oda collect aagum. Wrong header → full file reject.
2. **Write** in one transaction.

| Situation | Behaviour |
|---|---|
| Missing required column | `DataFileError`, nothing imported |
| Bad row (amount, date, category) | row skipped, `(line, message)` reported, other rows imported |
| Empty date | error "date is required" (manual add maadhiri today aagadhu) |
| Completely empty line | silently skipped |
| Short row (`2026-12-03,income`) | missing values → `None` → `or ""` → validation error |
| Excel BOM (`﻿` at start) | `utf-8-sig` encoding handle pannum |
| Binary/non-UTF-8 file | `DataFileError` |
| Same file twice | 2nd time ellam duplicates |

**Duplicate policy:** date+kind+category+amount+note ellam same-na duplicate. **Trade-off:** same naal, same amount-la rendu genuine lunch irundha, note different-a kudukkanum. Alternative: per-row import IDs or file hashes (Roadmap 1.9 "bank CSV adapters"-la explore pannalam).

### 10.2 JSON backup
```json
{
  "format": "expense-tracker-backup",
  "version": 1,
  "created_at": "2026-12-05T15:05:21+00:00",
  "transactions": [{"id": 1, "date": "2026-12-01", "kind": "income", ...}],
  "budgets": [...]
}
```
- `format` + `version` fields: future-la format maarina, pazhaya files-ai identify panna.
- **Atomic write:** `x.json.tmp`-la ezhudhi, appuram `replace()` rename. Write half-way-la crash aana pazhaya backup safe.

### 10.3 Restore safety
1. JSON parse → shape check → **ella records-um parse** (edhavadhu thappu-na stop, DB touch aagala)
2. Appuram mattum: `with atomic(): delete_all(); add all; set budgets`
3. CLI `--yes` illama restore pannadhu (destructive action-ku confirmation)

---

## 11. Error handling design

```
Exception
└── ExpenseTrackerError        ← cli.main catches this → "Error: ..." exit 1
    ├── ValidationError (also ValueError)
    ├── NotFoundError
    └── DataFileError
sqlite3.Error                  ← cli.main: logs full traceback to file, "Database error" exit 1
KeyboardInterrupt (Ctrl+C)     ← exit 130
anything else                  ← BUG → full traceback shown (on purpose!)
```

**Principles:**
- **Error boundary:** low-level code `raise` pannum, `cli.main` mattum catch panni user-friendly-a kaatum. Middle layers catch panni hide panna koodadhu.
- **Expected vs unexpected:** user typo = expected (friendly message). Bug = unexpected (traceback venum, adhanaala `except Exception` podala).
- **Translate low-level errors:** `InvalidOperation` → `ValidationError`, `FileNotFoundError` → `DataFileError`. Caller library details therinjukka thevai illa.
- `ValidationError` `ValueError`-aiyum inherit pannudhu, so generic `except ValueError` code-um adha catch pannum.

**Exit codes:** `0` OK · `1` our error · `2` bad command syntax (argparse) · `130` Ctrl+C. Shell scripts `$?` vechu check pannalam.

---

## 12. Logging

```python
# Every module:
logger = logging.getLogger(__name__)
logger.info("Added transaction id=%s kind=%s", saved.id, saved.kind)
```
- **`%s` style, f-string illa:** log level disabled-na formatting skip aagum. Log tools pattern-ai group pannalam.
- **Configure once, at the entry point** (`config.configure_logging`, called from `cli.main`). Library modules handlers add pannakoodadhu.
- **Handlers:**
  - File (`expenses.db.log`): INFO+, timestamp-oda. History/audit.
  - stderr: WARNING+ (or DEBUG+ with `-v`). Normal use-la screen clean-a irukkum.
- **Levels:** DEBUG < INFO < WARNING < ERROR < CRITICAL. `restore` WARNING log pannudhu (ella data-vum replace aagudhu).
- `logger.exception(...)` (`cli.main`, sqlite3 errors): message + full traceback.
- **Amounts/notes log pannala**: ids and field names mattum. Personal financial data logs-la poga koodadhu (privacy).
- Handlers remove panni reconfigure: tests `main()`-ai pala dhadavai call pannudhu, duplicate handlers aagama irukka.

---

## 13. Testing deep dive

`uv run pytest` → **81 tests**, < 1 second.

### 13.1 Files
| File | Tests | Type |
|---|---|---|
| `test_money.py` | parse/format/round-trip, float problem | unit |
| `test_models.py` | validation, immutability, enums, dates | unit |
| `test_reports.py` | sums, grouping, month boundary, leap year, budgets | unit (pure) |
| `test_repository.py` | CRUD, persistence, rollback, injection, DB constraints, upsert, schema version | integration (real SQLite) |
| `test_service.py` | use cases, edit, filters, month report | integration |
| `test_transfer.py` | CSV round-trip, bad rows, duplicates, BOM, rollback, backup/restore | integration |
| `test_cli.py` | full commands, exit codes, log file | end-to-end |
| `test_config.py` | path priority | unit |

### 13.2 pytest features used
```python
# Arrange-Act-Assert
def test_add_assigns_id_and_get_reads_it_back(repo):
    saved = repo.add(tx())            # Act (arrange done by the fixture)
    assert repo.get(1) == saved       # Assert

# Fixtures (conftest.py): reusable setup, injected by parameter NAME
@pytest.fixture
def repo(db_path):
    with SQLiteRepository(db_path) as r:
        yield r                        # teardown after yield (connection closed)

# Fixture chain: sample -> service -> repo -> db_path -> tmp_path (built-in)

# Parametrize: one test function, many inputs
@pytest.mark.parametrize("text", ["0", "-5", "abc", "NaN"])

# Expecting exceptions
with pytest.raises(ValidationError, match="Unknown category"): ...

# Built-in fixtures
tmp_path      # fresh temp folder per test → real files, no cleanup needed
capsys        # captures print() output
monkeypatch   # temporarily replace attributes (mocking), auto-undone after the test
```

### 13.3 Test design ideas
- **Dependency injection for determinism:** `ExpenseService(repo, today=lambda: FIXED_TODAY)`. Test naalaikku run pannalum same result.
- **Real SQLite in tests** (temp file): fast-a irukku, mock-ai vida real behaviour test pannum. Constraints, rollback ellam real-a verify aagudhu.
- **Mocking for failures that are hard to cause:** `test_import_failure_half_way_rolls_back` 2nd `add` call-la fake disk error raise pannudhu → rollback verify.
- **Test the boundaries:** month end (Jan 31 / Feb 1), leap day, zero, empty data, max values.
- Tests build pannumbodhu oru real lesson kidaichudhu: STRICT table `"5"`-ai accept pannudhu-nu nan expect pannala. Test fail aagi adha kaattudhu. **Tests un assumptions-aiyum test pannum.**

---

## 14. Roadmap requirements → code mapping

### 1.2 Functional requirements
| Requirement | Where |
|---|---|
| Add/view/edit/delete | `cli` add/list/edit/delete → `service` → `repository` |
| Category + date, positive amount | `models.Transaction`, `money.parse_amount`, DB CHECKs |
| Daily/monthly totals, category summary, date-range report | `list --from --to`, `summary`, `monthly`, `reports.py` |
| Monthly category budget, exceeded/remaining | `budget`, `reports.budget_status` |
| CSV export; validated import with duplicate detection | `transfer.export_csv`, `import_csv` |
| SQLite persistence | `repository.py`, `test_data_survives_closing_and_reopening` |
| Error messages, logs, backup/restore | `errors.py`, `cli.main`, `config.configure_logging`, `backup_json`/`restore_json` |

### 1.7 Testing scenarios
| Scenario | Test |
|---|---|
| Negative/zero amount rejected | `test_parse_amount_rejects_invalid`, `test_invalid_input_saves_nothing` |
| Invalid date / unknown category | `test_parse_date_rejects_invalid`, `test_unknown_category_lists_allowed_values` |
| Empty DB → zero totals | `test_empty_input_gives_zero_totals` |
| Month boundary, leap day | `test_by_month_splits_on_month_boundary`, `test_month_bounds_handles_leap_years` |
| CSV wrong columns / malformed rows | `test_import_wrong_columns_is_rejected`, `test_import_reports_bad_rows_and_keeps_good_ones` |
| No partial write on DB failure | `test_atomic_rolls_back_everything_on_error`, `test_import_failure_half_way_rolls_back` |
| Same CSV twice → duplicate policy | `test_importing_same_file_twice_skips_duplicates` |

### 1.4 Concepts checklist
Variables, data types, data structures, control flow, functions, arguments, comprehensions, modules/packages, exceptions, files/paths, OOP, dataclasses/Enum, SQLite/SQL, testing. **All covered** (Section 7–13).

---

## 15. Completion gate

Roadmap 1.8: *"CLI-ai paakama 5 core functions rebuild pannu. sqlite3 transaction explain pannu. Decimal vs float explain pannu. list/tuple/set/dict justify pannu. 20+ tests. Score 80/100."*

### 15.1 Oral questions
Mudhalla answer-ai paakama sollu. Appuram open panni check pannu.

1. `Transaction` frozen. Amount maathanumna eppadi? Andha pudhu object validate aagumaa?
2. `bool` `int`-oda subclass. Idhu `_check_positive_int`-la yen important?
3. `CHECK (date(occurred_on) IS occurred_on)`-la `=` pottaa enna bug varum?
4. `PRAGMA foreign_keys = ON` remove pannina enna nadakkum? Endha test fail aagum?
5. `atomic()` nested-a call aagumbodhu enna pannudhu? Yen adhu import-ku mukkiyam?
6. `with conn:` connection-ai close pannumaa?
7. `ExpenseService` `today` parameter-ai yen vaangudhu?
8. `Protocol` vs inheritance: `SQLiteRepository` `TransactionRepository`-ai inherit pannala. Appuram eppadi mypy accept pannudhu?
9. `ImportResult.errors = []` default-a pottaa enna bug?
10. `restore` yen ellathaiyum parse panni mudichittu dhaan delete pannudhu?
11. `logger.info("id=%s", x)` vs `logger.info(f"id={x}")`: difference?
12. `Decimal(120.50)` vs `Decimal("120.50")`: difference?
13. `case INCOME:` vs `case Kind.INCOME:`?
14. `cli.main()` `except Exception` yen podala?
15. `find()` SQL string-ai concatenate pannudhu. Adhu SQL injection risk illaya? Yen?

<details>
<summary>Answers (try first!)</summary>

1. `dataclasses.replace(tx, amount_paise=500)`. Pudhu object create aagum, `__post_init__` run aagum, so invalid value reject aagum.
2. `isinstance(True, int)` True. Check illana `Transaction(amount_paise=True)` 1 paise-a accept aagidum.
3. Invalid text-ku `date()` NULL return pannum. `NULL = x` → NULL. CHECK NULL-ai pass-a treat pannum, so garbage date store aagidum.
4. Unknown category-um store aagum. `test_database_constraints_block_bad_rows_even_without_models` fail aagum (crypto row).
5. Already transaction-kulla irundha, pudhu transaction start pannama `yield` mattum pannum. Adhanaala import-la ella `add`-um oru COMMIT/ROLLBACK-kulla irukkum, all-or-nothing.
6. Illa. Commit/rollback mattum. Close `SQLiteRepository.__exit__` pannudhu.
7. Determinism: tests fixed date kudukkalam. Illana "blank date = today" test naalukku naal maarum.
8. Structural typing: same method names + signatures irundha podhum.
9. Python default value **oru dhadavai** dhaan create pannum. Ella instances-um same list-ai share pannum, oru import errors innoru result-la theriyum. `field(default_factory=list)` ovvoru instance-kum pudhu list create pannum.
10. Validation half-way-la fail aana, data already delete aagirukkum. Parse-first + atomic = data loss illa.
11. `%s` lazy: level disabled-na format aagadhu. Message template constant-a irukkum (log aggregation). f-string eppovum evaluate aagum.
12. Float literal 120.50-oda binary error Decimal-kkulla varum (`120.5`-ku idhu exact, aana `0.1` maadhiri values-ku `0.1000000000000000055...`). String exact.
13. Bare name = capture pattern: ella value-um match aagum, `INCOME` variable-ku assign aagum. Dotted = value pattern.
14. Unexpected bugs-ai hide panna koodadhu. Traceback venum.
15. Concatenate pannradhu fixed code-la irukkura constant strings mattum (`"kind = ?"`). User values `params`-la dhaan pogudhu.
</details>

### 15.2 Debugging exercises
Ovvonnaiyum separate-a pannu: break pannu, `uv run pytest` run pannu, endha test fail aagudhu-nu predict pannu, appuram `git checkout -- .` vechu restore pannu.

1. `money.py`: `amount.is_finite()` check-ai remove pannu. Enna aagum?
2. `repository.py`: `atomic()`-la `if self._in_transaction:` block-ai remove pannu. Endha tests fail? Yen?
3. `reports.py` `by_category`: `reverse=True` remove pannu.
4. `transfer.py`: `encoding="utf-8-sig"`-ai `"utf-8"`-a maathu.
5. `models.py`: `Transaction` `frozen=True`-ai remove pannu. Endha test fail aagum?

### 15.3 Rebuild exercises (blank file, no peeking)
1. `parse_amount(text) -> int` with all 5 validations
2. `format_paise(paise) -> str`
3. `summarize(transactions) -> Summary` + `by_category` with `defaultdict`
4. A minimal `SQLiteRepository` with `add`, `get`, `find` and parameterized SQL
5. `atomic()` context manager with nesting
6. `import_csv` with `DictReader`, header check, error collection

Ovvonnukkum 2–3 tests-um ezhudhu.

### 15.4 Advanced extensions (roadmap 1.9)
- **Recurring transactions:** `recurring` table + "apply due" command
- **Bank CSV adapters:** `BankAdapter` Protocol: HDFC/SBI CSV → `Transaction`
- **Strategy pattern for reports:** text / CSV / JSON output formats
- **Schema v2 migration:** e.g. add `created_at` column using `user_version`
- **Performance:** 100,000 transactions generate panni `summary` time pannu; `EXPLAIN QUERY PLAN` vechu index use aagudhaa paaru
- **Custom categories:** Enum illama `categories` table-la user add pannalam. Trade-offs enna?

---

*Next: Project 2 (Web Scraper). Ange HTTP, HTTPX, BeautifulSoup, generators, async varum. Indha project-la kathukitta dataclasses, SQLite repository, error hierarchy, tests ellam reuse aagum.*
