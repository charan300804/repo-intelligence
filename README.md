<div align="center">

# 🧠 repo-intelligence

### Understand the project before touching the code.

An agent skill that maps a codebase, traces what a change will affect,<br>and gets a plan approved **before** anything is edited.

![Agent skill](https://img.shields.io/badge/agent-skill-7c3aed?style=for-the-badge)
![Python 3.9+](https://img.shields.io/badge/python-3.9+-3776ab?style=for-the-badge&logo=python&logoColor=white)
![No dependencies](https://img.shields.io/badge/dependencies-none-16a34a?style=for-the-badge)
![Read-only scanner](https://img.shields.io/badge/scanner-read--only-0891b2?style=for-the-badge)

[Install](#-install) · [Use](#-use) · [What it finds](#-what-it-finds) · [Safety](#-safety) · [Limits](#-limits)

</div>

---

## 💥 The problem

AI agents start editing projects they have not understood, and break things they never looked at.
This skill makes the agent do its homework first, then show you the plan.

## 🔄 How it works

```mermaid
flowchart LR
    A[Scan] --> B[Read]
    B --> C[Explain]
    C --> D[Trace impact]
    D --> E[Plan]
    E --> F{You approve?}
    F -- Yes --> G[Write code]
    F -- No --> E
```

| Step | What happens |
|---|---|
| **Scan** | A read-only script collects facts, each with its location |
| **Read** | The agent opens the code behind those facts to confirm them |
| **Explain** | Architecture, data model, API, auth and debt, citing `file:line` |
| **Trace impact** | Finds which files depend on the ones about to change |
| **Plan** | Files to change, ordered steps, tests, risks and rollback |
| **Approve** | The agent stops and waits for your yes |

## 🔍 What it finds

| Area | Detected |
|---|---|
| **Stack** | Languages, frameworks, and dependencies from npm, Python, Go, Rust, Java, Ruby, PHP and .NET manifests |
| **Database** | Prisma, SQL, Django, SQLAlchemy, SQLModel, TypeORM, JPA, Mongoose, Drizzle, migrations |
| **API** | Express-style, NestJS, Next.js, FastAPI, Flask, Django and Spring routes; OpenAPI, GraphQL and protobuf files |
| **Auth** | Auth libraries, and files that handle login, sessions, tokens or permissions |
| **Dependencies between files** | Most-imported files, import cycles, direct and indirect dependents |
| **Technical debt** | Oversized files, TODO and FIXME notes, missing tests, missing lockfiles |

## 📦 Install

Clone it into your Claude Code skills folder, then start a new session.

**Windows (PowerShell)**

```powershell
git clone https://github.com/charan300804/repo-intelligence.git "$HOME\.claude\skills\repo-intelligence"
```

**macOS / Linux**

```bash
git clone https://github.com/charan300804/repo-intelligence.git ~/.claude/skills/repo-intelligence
```

## 🚀 Use

Ask in plain words from inside any project:

> Explain how this codebase is structured.

> What breaks if I change `src/auth/session.ts`?

> Add an admin role. Plan it first.

Or call it by name with `/repo-intelligence`.

### Run the scanner on its own

No agent needed:

```bash
python scripts/scan.py path/to/project
```

```text
## Frameworks (2)
- Express
- Prisma

## Database schemas (2)
- prisma/schema.prisma:1 User
- prisma/schema.prisma:5 Order

## API routes (5)
- src/routes/login.ts:2 POST /login
- src/routes/orders.ts:3 GET /
- src/routes/orders.ts:4 POST /
- src/server.ts:3 MOUNT /api/orders
- src/server.ts:4 MOUNT /api/auth
```

Ask what depends on a file:

```bash
python scripts/scan.py path/to/project --impact src/auth/session.ts
```

```text
## Direct dependents (3)
- src/auth/session.test.ts (test)
- src/routes/login.ts
- src/routes/orders.ts

## Indirect dependents (1)
- src/server.ts, 2 steps away
```

<sub>Excerpts from a small demo project.</sub>

## 🔒 Safety

- **Never runs your project's code.** It only reads files.
- **Writes nothing.** The report and plan stay in the chat.
- **Never opens `.env` files.** They are listed by name only.
- **Says what it missed.** Skipped files and unresolved imports are printed at the end of every scan.

## ⚠️ Limits

- Dependents are traced through imports in **JavaScript/TypeScript and Python** only. For other languages the agent is told to search by name.
- Scan results are pattern matches: leads to confirm, not proof.
- The approval step is an instruction the agent follows, not a technical lock.
- Reading `pyproject.toml` and `Cargo.toml` needs Python 3.11 or newer.

## 🧪 Tests

```bash
python scripts/test_scan.py
```

## 📁 Layout

```text
repo-intelligence/
├── SKILL.md              the workflow the agent follows
└── scripts/
    ├── scan.py           read-only scanner
    └── test_scan.py      its tests
```

## 📄 License

[MIT](LICENSE)

---

<div align="center">

Built by [charan300804](https://github.com/charan300804)

</div>
