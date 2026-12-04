# DeltaCATAgentMemory (dcam)

Persistent agent memory that survives across chat sessions. Works with **Claude Code** and **Kiro**, backed by **DeltaCAT** and **Beads**.

## Problem

AI chat sessions are ephemeral — when you close a chat, all context is lost. You start over every time, re-explaining your project, re-reading files, and losing track of what was done.

## Solution

`dcam` persists everything locally:
- **Claude Code integration** — auto-syncs every Claude Code session to a queryable store via a `SessionEnd` hook; loads structured per-session summaries into the next session via `dcam claude context`
- **Kiro integration** — pre-tool hook + AGENTS.md instructions so Kiro agents use compaction instead of reading whole files
- **Chat history** — every message stored and searchable (BM25 ranked) across sessions
- **Project memory** — named, cross-session facts recalled by name from any conversation
- **Long-term memory** — key facts extracted and recalled with Ebbinghaus decay
- **Code index** — files summarized into compact chunks, fetched on demand instead of loading full files into context
- **Decisions, lessons, and critical points** — first-class records for architectural decisions (with supersession audit trail), cross-session learnings, and forward-looking invariants, all rendered as managed sections of `CLAUDE.md`/`AGENTS.md`
- **Multi-agent over tmux** — manager / dev / long-running reviewer workflow with pull-based review requests, structured handoffs, peer-to-peer messaging, decision asks, dep tracking, and a digest view ([TMUX.md](TMUX.md))
- **Hybrid local-manager + remote-workers** — recommended architecture for cloud-desk users: manager runs on the local Mac, dev + reviewer run on the remote dev desk, communication via SSH + a long-running event stream ([TMUX.md § Architectures](TMUX.md#architectures-all-in-one-vs-hybrid))
- **Live event stream** — `dcam tmux watch <session>` emits NDJSON snapshot + state-change deltas (events carry `severity`), designed for a local manager Claude to consume over SSH ([TMUX.md § Live event stream](TMUX.md#live-event-stream-dcam-tmux-watch-session))
- **Severity & escalation** — `dcam tmux ask` and `request-review` accept `--severity blocker|advisory`; blockers fire a louder reviewer-pane notification, surface atop `dcam tmux digest`, and are listed by `dcam tmux escalations` (with `--exit-on-open` for CI)
- **Control panel TUI** — `dcam tmux feed [--remote host:session]` is a curses dashboard with agent tree / key context / live event log, blockers in reverse video; pipes from the watch event stream so it works locally or over SSH
- **Foreground-manager bridge** — `dcam manager-loop --remote host:session [--out FILE]` tees `dcam tmux watch` to a local file so a foreground manager Claude on your Mac can read fresh events at each user turn (closes the "can't poll between turns" gap)
- **`dcam doctor`** — first-step diagnostic: probes bd binary + dolt server + tmux + claude + `~/.claude/projects/` + `~/.claude.json` + project root; one OK/FAIL line per probe
- **Auto lesson capture** — the SessionEnd hook now runs `dcam claude extract` after each sync, mining the transcript for lesson/decision/critical candidates. `dcam claude context` prepends a one-line nudge on next startup when the last session had many tool calls but zero lessons persisted. Configurable via `.dcam/config.json` (`auto_extract`, `nudge_threshold`)
- **Specs as versioned artifacts** — register markdown specs anywhere in the repo; DCAM tracks content hash + linked decisions and surfaces drift / NEEDS-UPDATE markers ([TMUX.md § Specs](TMUX.md#specs-as-versioned-artifacts))
- **Auto-extract from transcripts** — `dcam claude extract` heuristically surfaces lesson/decision/critical-point candidates from a session, with interactive accept/reject promotion
- **Project mode** — opt-in `<repo>/.dcam/` directory with JSON-as-primary storage so decisions, lessons, critical points, specs, handoffs, reviews, and session summaries are committed and reviewable in PRs alongside source code ([TMUX.md § Project mode](TMUX.md#project-mode-committing-memory-alongside-code))
- **Pre-commit hook** — auto-regenerates `CLAUDE.md`/`AGENTS.md` managed sections when committed JSON state changes, so docs never drift behind decisions
- **Task tracking** — sessions linked to Beads issues for persistent task graphs
- **MCP server** — 17 native tools usable from any MCP-compatible client (Claude Code, Kiro, etc.)
- **Delta storage** — partitioned, append-only deltas with compaction and time-travel

## Install

```bash
cd DeltaCATAgentMemory
pip install -e .
```

### With DeltaCAT backend (optional)

```bash
pip install -e '.[deltacat]'
```

### Prerequisites

- Python ≥ 3.9
- [pyarrow](https://arrow.apache.org/docs/python/) ≥ 20.0 — installed automatically; pulls a prebuilt manylinux/macos/windows wheel
- Optional, but at least one of:
  - [Claude Code](https://docs.claude.com/en/docs/claude-code) — sessions auto-sync via the installed `SessionEnd` hook
  - [Kiro](https://github.com/Zyiqin-Miranda/Kiro) — pre-tool hook + AGENTS.md integration
- Optional: [deltacat](https://github.com/ray-project/deltacat) for ACID-compliant storage
- Optional: [beads](https://github.com/steveyegge/beads) (`bd` CLI) for task tracking
- Optional: `tmux` ≥ 1.8 for the multi-agent workflow (≥ 3.0 recommended; AL2 ships 1.8 by default and works for all DCAM tmux subcommands — see [TMUX.md § Prerequisites](TMUX.md#prerequisites))

### Forcing wheels (locked-down Pythons)

Some hosts ship a Python (e.g. `/apollo/env/envImprovement/bin/python3.10`)
that resolves an older `pyarrow` constraint than DCAM declares and tries
to build from source — which fails without a C++ toolchain. If your
plain `pip install -e .` ends in `Failed building wheel for pyarrow`,
force pip to refuse source builds:

```bash
pip install --user --only-binary=pyarrow -e .
```

## Quick Start

Pick the path that matches your agent host.

### Claude Code path

```bash
# 1. Install the SessionEnd hook for this project (one-time per repo).
cd /path/to/your-project
dcam claude init

# 2. Use Claude Code normally. Every session auto-syncs to dcam at end.
#    No manual chat-start/chat-end needed.

# 3. Start your next Claude Code session. It auto-loads structured
#    summaries of recent sessions via the CLAUDE.md instruction:
#       dcam claude context

# 4. Search or replay any prior session.
dcam claude list
dcam claude search "auth timeout"
dcam claude recall <session-id>            # Replay a session
dcam claude recall <session-id> -- --resume # Launch a NEW session pre-loaded with that context
```

For multi-agent (manager / dev / reviewer over tmux) and project-mode
(committable team memory), see **[TMUX.md](TMUX.md)**.

### Kiro path

```bash
# 1. Initialize everything (tables + Kiro pre-tool hook + beads check)
dcam init

# 2. Store project-level facts that persist across all sessions
dcam memory add "Uses Python 3.11, Spring Boot backend" --name tech-stack
dcam memory add "Always run pytest before committing" --name dev-rules

# 3. Start a tracked chat session
dcam chat start --title "Fix auth timeout"

# 4. Enter interactive chat (pipes through kiro-cli with project memory + context)
dcam chat enter SESSION_ID

# 5. End session (auto-extracts memories, closes beads issue)
dcam chat end SESSION_ID --summary "Increased token TTL to 30min"

# 6. Later — recall what you did
dcam chat list
dcam chat recall SESSION_ID
dcam chat search "auth timeout"
dcam memory recall tech-stack    # Recall named memory from any session

# 7. Start new session with context from a previous one
dcam chat start --title "Continue work" --from SESSION_ID
```

## Commands

### Setup & Status

```bash
dcam init                    # Create tables, install Kiro hooks, check beads
dcam claude init             # Install Claude Code SessionEnd hook + first-run bootstrap
dcam project init            # Create committable .dcam/ + auto bd init + .git/info/exclude
dcam project install-hook    # Symlink .git/hooks/pre-commit -> .dcam/hooks/pre-commit
dcam status                  # Show sessions, memories, indexed files, beads status
dcam project status          # Show active root, mode, and what is stored
dcam serve                   # Start MCP server (for native tool integration)
dcam doctor                  # First-step diagnostic: bd, dolt, tmux, claude probes
```

### Claude Code Integration

`dcam claude` reads Claude Code's JSONL transcripts at
`~/.claude/projects/.../<id>.jsonl`, syncs them to the dcam store, and
surfaces summaries on demand.

```bash
dcam claude init             # Install SessionEnd hook + initial sync + first-run bootstrap
dcam claude bootstrap        # Pre-accept theme picker + per-project trust dialog
dcam claude sync             # Manually sync recent Claude Code sessions
dcam claude list             # List synced sessions (newest first)
dcam claude list --full-id   # Show full UUIDs (default truncates to 12 chars)
dcam claude recall ID        # Print messages from session (prefix matching works)
dcam claude recall ID -- --resume  # Launch a NEW Claude Code session pre-loaded with that context
dcam claude search "query"   # BM25 search across all synced Claude Code sessions
dcam claude context          # Print structured summaries of recent sessions
dcam claude context --sessions 5 --messages 0  # Just summaries, no message dump
dcam claude extract <session-id>           # Heuristic lesson/decision/critical extractor
dcam claude extract-review --persist claude # Interactively accept/reject and promote
```

Per-session structured summary includes: first/last user prompt, files
touched (`Read`/`Edit`/`Write`), commands run (`Bash`), URLs and tickets
referenced (CR-/SIM-/V-), and errors observed in tool output.

`dcam claude bootstrap` (also auto-called by `dcam tmux start/dev/review
--launch`) idempotently sets `hasCompletedOnboarding`, `theme`, and the
per-project `hasTrustDialogAccepted` flag in `~/.claude.json`, so
launched agents don't block on first-run prompts.

### Project Memory (cross-session)

Project/session startup is selective; see [memory scoping](docs/MEMORY_SCOPING.md).
Unfiltered `memory context` no longer injects the whole project archive.


Named memories that persist across sessions. Integrations must explicitly request
memory context; storage alone does not automatically inject it into every agent.

Agents can start with a bounded keyword index instead of loading every memory:

```bash
dcam memory add "Verified build procedure" --name build-procedure \
  --keyword build --keyword packaging --scope engineering \
  --source evidence.md --verified-at 2026-11-01T12:00:00Z
dcam memory index packaging --scope engineering --limit 5 --json
dcam memory recall mem-<stable-handle>
dcam memory context --query packaging --scope engineering --max-chars 4000
```

Index results include a short summary, keywords, identity and verification state,
without full bodies or revision history. The index is generated from the selected
store and does not write a separate cache. Exact names/keyword aliases rank above
incidental body matches. Search and index omit superseded records by default;
`--include-history` includes them. Exact recall still exposes an old record and
its supersession warning. Legacy unfiltered `memory context` retains its existing
behavior; use `--query` for bounded current context.

Same-name updates retain the stable handle and snapshot the previous revision.
Corrections require a reason, evidence source and timezone-aware verification time:

```bash
dcam memory update build-procedure --content "Corrected build procedure" \
  --kind correction --reason "Reproduced behavior against the current source" \
  --source new-evidence.md --verified-at 2026-11-09T12:00:00Z
dcam memory history build-procedure
```

Use `--kind state_transition` for an ordinary change in state. History records
the prior content, evidence and why it changed. Metadata edits do not refresh
`verified_at`; changing content or its evidence source requires reverification
unless a new verification time is supplied explicitly. Legacy records without
verification metadata remain `unknown`. `--review-after` sets a recheck deadline.
Freshness warnings use verification age when available, not the most recent edit.
History starts with the first update made by this version; previously overwritten
content cannot be recovered automatically. Older clients cannot preserve the new
metadata/history: upgrade writers before using these features.

The stdio MCP tools expose the same project-memory flow through
`dcam_memory_index`, `dcam_update_memory`, `dcam_memory_history`, and the extended
`dcam_store_memory` parameters. Restart existing MCP processes to load the tools.

For source summaries when the shared catalog cannot be written:

```bash
dcam compact path/to/source.py --read-only
dcam fetch --file path/to/source.py --start-line 12 --end-line 40
```

This mode returns explicit line ranges, allocates no persistent chunk IDs and
opens no catalog. MCP equivalents are `dcam_preview_file` and `dcam_fetch_file`.

```bash
dcam memory add "Uses Java 17" --name java-stack              # Store with name
dcam memory add "Deploy: ./gradlew deploy" --name deploy-cmd  # Another named memory
dcam memory add "Updated to Java 21" --name java-stack        # Same name = update
dcam memory recall java-stack                                  # Recall by name
dcam memory recall deploy-cmd                                  # Works in any session
dcam memory list                                               # List all project memories
dcam memory context                                            # Empty without a selector
dcam memory context --session-id SID                           # Only this session; bounded
```

Search now covers names, topics, categories, source references and content:

```bash
dcam memory search "partition schema" --limit 10
dcam memory search "migration" --topic allowlist --category workflow
dcam memory search "timeout" --all-types --json
dcam memory recall mem-<stable-handle> --json
dcam memory recall java-stack --raw       # Backwards-compatible content-only output
dcam memory add "New verified findings" --name audit-v2 --source evidence.md --supersedes audit-v1
dcam --root /path/to/.dcam memory validate-refs MEMORY.md --strict
```

List, search, recall and context show identity, timestamps, provenance and
supersession. `STALE` is an advisory warning after 30 days, not expiration;
list/search/recall and Claude context accept `--stale-after-days`.
Legacy naive timestamps are interpreted in the local timezone. Missing provenance
is explicitly shown as unknown, not guessed. `--supersedes` retains the older
record and marks it as superseded on retrieval.

New records use stable `mem-...` handles. Existing records gain deterministic
handles on read without renumbering old IDs or rewriting storage; normal subsequent
writes persist those handles. Colliding legacy integer IDs are flagged and cannot
be recalled ambiguously. Local CLI and MCP memory additions share a write lock
on macOS/Linux; this does not make the entire catalog a distributed transaction
system or coordinate older clients that bypass the addition API.

`validate-refs` accepts files or recursively scanned Markdown directories.
It checks `L-`, `CP-`, `DEC-`/`D-`, `H-`, `M-` and stable memory handles, including
retired/superseded records. Reports include file/line and the selected root,
namespace, catalog and branch. Missing records may belong to another store;
the validator never invents replacements, scans remote stores, or edits sources.
`--json` gives structured output; `--strict` exits 1 for missing/ambiguous
references. Invalid paths or unreadable tables are errors, not "missing" findings.

Markdown compaction uses ATX and Setext heading sections, ignores fenced-code
headings, and retains preamble/front matter. `compact` and `lookup` now print chunk
IDs directly for `fetch`. Reindex previously compacted Markdown files to get the
new sections. Claude historical context sorts by latest recorded activity and
clearly labels stale history; it is never evidence of current deployment/test state.

Memory types:
| Type | Scope | Example |
|------|-------|---------|
| `project` | All sessions (never decays) | "Uses Java 17", "Deploy with gradle" |
| `semantic` | Session-scoped | "Auth module handles JWT tokens" |
| `episodic` | Session-scoped | "Fixed auth bug on Apr 3" |
| `procedural` | Session-scoped | "Run tests before commit" |
| `short_term` | Session-scoped (7 day decay) | "Currently working on auth" |

### Chat History

```bash
dcam chat start              # Start session with auto-generated title
dcam chat start --title "T"  # Start session with custom title
dcam chat start --title "T" --from OLD_SESSION  # New session seeded with old context
dcam chat enter SESSION_ID   # Interactive chat via kiro-cli with context injection
dcam chat end SESSION_ID     # End session, extract memories
dcam chat end SID --summary "what was done"
dcam chat list               # List past sessions with actual message counts
dcam chat list --limit 50    # List more sessions
dcam chat recall SESSION_ID  # Replay all messages (ANSI-stripped, up to 1000)
dcam chat search "query"     # BM25-ranked search across all chat history
```

### Code Compaction

Instead of loading full files into the context window, compact them into indexed summaries and fetch only what's needed.

```bash
dcam compact ./src/          # Index all supported files in a directory
dcam compact file.py         # Index a single file
dcam compact --list          # List all indexed files and chunk counts
dcam lookup MyClass          # Find a function/class across all indexed files
dcam fetch 42                # Fetch raw source code for chunk ID 42
dcam resolve "fix the bug in auth.py"  # Auto-index + return relevant context
```

### Task Management (via Beads)

```bash
dcam task create "Fix auth bug" -p 0           # Create a P0 task
dcam task create "Add tests" --session SID      # Link task to a session
dcam task list                                  # List all open tasks
dcam task ready                                 # Show unblocked tasks
dcam task plan SESSION_ID                       # Auto-decompose into subtasks via kiro
dcam orchestrate                                # Start multi-agent orchestration loop
dcam orchestrate --interval 5                   # Poll every 5 seconds
```

### MCP Server

```bash
# Start the MCP server (stdio transport)
dcam serve

# Register with Claude Code (one-time setup)
claude mcp add dcam dcam serve

# Register with kiro-cli (one-time setup)
kiro-cli mcp add --name dcam --scope global --command dcam --args serve
```

17 tools available via MCP:

| Category | Tools |
|----------|-------|
| Memory | `dcam_store_memory`, `dcam_search_memories`, `dcam_project_memory`, `dcam_recall_memory` |
| Chat | `dcam_recall`, `dcam_list_sessions`, `dcam_search_history` |
| Claude | `dcam_claude_sync`, `dcam_claude_context` |
| Code | `dcam_compact`, `dcam_lookup`, `dcam_fetch`, `dcam_fetch_chunk` |
| Tasks | `dcam_task_create`, `dcam_task_ready`, `dcam_task_complete` |
| Status | `dcam_status` |

The full multi-agent surface (decisions, critical points, reviews,
handoffs, specs, watch, …) is exposed via the CLI rather than MCP
today; agents call them with `Bash` tools. See [TMUX.md](TMUX.md)
for the command reference.

## Storage Backends

dcam supports local, SQLite, delta, branch, and optional DeltaCAT storage backends.

### SQLite (local transactions and indexed memory)

```bash
dcam --catalog sqlite memory add "Project decision" --name decision
dcam --catalog sqlite memory index decision --limit 5 --json
dcam --catalog sqlite serve
```

Stores records in `<root>/dcam.sqlite3`, with transactional memory revisions,
indexed recall and persistent FTS5 search. Existing backends remain available;
SQLite is opt-in. To import an existing local store into an empty SQLite namespace:

```bash
dcam --catalog sqlite --root .dcam storage migrate --from-root .dcam --json
```

Stop source writers first. The import verifies records and leaves source files
unchanged. See [SQLite storage and migration](docs/SQLITE_BACKEND.md) for backend
selection, concurrency, search ranking, and JSON/Git behavior.

### Local (default)

Flat parquet files at `~/.dcam/tables/<namespace>/`. Simple, no extra dependencies.

```bash
dcam init                          # Uses local parquet
```

### Delta (partitioned + versioned)

Append-only deltas with partitioning, compaction, and time-travel. Chat messages are partitioned by session_id.

```bash
dcam --catalog delta init          # Uses delta storage
```

Storage layout:
```
~/.dcam/delta/dcam/
  ├── chat_messages/
  │   ├── __manifest__.json         # Stream version tracker
  │   ├── __global__/               # Messages without session
  │   └── {session_id}/             # Partitioned by session
  │       ├── delta_000001.parquet  # Append-only deltas
  │       ├── delta_000002.parquet
  │       └── snapshot.parquet      # After compaction
  ├── memories/
  │   ├── __global__/               # Project memories (cross-session)
  │   └── {session_id}/             # Session-scoped memories
  └── chat_sessions/
      └── __global__/
```

### DeltaCAT (optional, ACID)

Full DeltaCAT integration with ACID commits, versioning, and high-frequency commit support.

```bash
pip install 'dcam[deltacat]'
dcam --catalog deltacat init
```

| Feature | Local | Delta | DeltaCAT |
|---------|-------|-------|----------|
| Partitioning | ✗ | ✓ by session | ✓ |
| Append-only deltas | ✗ | ✓ | ✓ |
| Compaction | ✗ | ✓ | ✓ |
| Time-travel | ✗ | ✓ | ✓ |
| ACID commits | ✗ | ✗ | ✓ |
| Dependencies | pyarrow | pyarrow | deltacat + daft + ray |

## Search

dcam uses BM25 ranking by default. BM25 scores documents by term frequency and rarity — it finds messages where your search terms appear even if they're not adjacent, and ranks more focused matches higher.

```bash
dcam chat search "auth timeout"                              # BM25 (default)
dcam --search-backend substring chat search "auth timeout"   # Exact substring match
```

| | BM25 (default) | Substring |
|---|---|---|
| "auth timeout" matches "auth handler has timeout issue" | ✓ | ✗ |
| Ranked by relevance | ✓ | ✗ |
| Words don't need to be adjacent | ✓ | ✗ |
| Ignores common words ("the", "a") | ✓ | ✗ |

## How Compaction Works

```
Full file (500 lines)
    ↓ dcam compact
Indexed chunks stored locally:
    function:handle_auth  L12-45   "Validates JWT token and refreshes..."
    class:AuthManager     L47-120  "Manages session lifecycle..."
    function:logout       L122-140 "Clears session and revokes token..."

    ↓ dcam lookup handle_auth
Returns summary only (not full source)

    ↓ dcam fetch 3
Returns raw source for just that chunk
```

Context window sees summaries. Raw code is fetched only when editing.

Supported languages: Python, Go, TypeScript, JavaScript, Java, Rust, Ruby, YAML, JSON, Markdown, Bash, SQL.

## Architecture

```
dcam CLI / MCP Server
  │
  ├── dcam/store.py            → Pluggable storage (local, delta, deltacat, project-JSON)
  │     ├── memories                (semantic, episodic, procedural, short_term, project)
  │     ├── chat_messages           (partitioned by session_id in delta mode)
  │     ├── chat_sessions           (session metadata + structured summaries)
  │     ├── decisions               (open / decided / superseded / withdrawn, with chain)
  │     ├── lessons                 (cross-session learnings by category)
  │     ├── critical_points         (forward-looking invariants the reviewer enforces)
  │     ├── review_requests         (pull-based review queue)
  │     ├── reviews                 (completed-review audit trail)
  │     ├── handoffs                (peer-to-peer dev-to-dev transfers)
  │     ├── specs                   (registered markdown specs + content-hash drift)
  │     ├── compact_chunks          (indexed code chunks with summaries)
  │     └── compact_files           (file-level summaries)
  │
  ├── dcam/search.py           → Pluggable search (BM25 or substring)
  │
  ├── dcam/mcp_server.py       → MCP server (17 native tools)
  │
  ├── dcam/orchestrator.py     → Multi-agent task orchestration via beads
  │
  ├── dcam/tmux.py             → tmux session layout + manager/dev/reviewer prompts
  │
  ├── dcam/reviews.py          → Pull-based review requests, completed-review records, handoffs
  │
  ├── dcam/feed.py             → Curses control-panel TUI (consumes `dcam tmux watch` NDJSON)
  │
  ├── dcam/doctor.py           → `dcam doctor` — bd/dolt/tmux/claude/python probes
  │
  ├── dcam/manager_loop.py     → `dcam manager-loop` — foreground-manager bridge (tees `tmux watch` to a file)
  │
  ├── dcam/extract.py          → Heuristic lesson/decision/critical extraction from transcripts
  │
  ├── dcam/decisions.py        → Decision/critical/specs/lessons lifecycle + managed-section render
  │
  ├── dcam/project.py          → Project-mode root discovery + pre-commit hook + .git/info/exclude
  │
  ├── dcam/claude_code.py      → Claude Code JSONL parser + sync + first-run bootstrap
  │
  ├── dcam/json_catalog.py     → JSON-as-primary catalog (committable tables)
  │
  ├── dcam/bridge.py           → Beads (bd CLI) integration; bd_database_initialized() probe
  │
  ├── dcam/compact.py          → Language-aware file indexing
  │
  ├── dcam/resolver.py         → Auto-index + context injection
  │
  ├── dcam/interactive.py      → Interactive chat via kiro-cli
  │
  ├── dcam/agent_instructions.py → Compact context protocol for agents
  │
  ├── dcam/kiro.py             → Kiro hook + AGENTS.md installation
  │
  ├── dcam/delta_store.py      → Delta-native storage engine
  │
  ├── dcam/delta_catalog.py    → Delta catalog adapter (partitions + time-travel)
  │
  ├── dcam/local_catalog.py    → Local parquet storage backend
  │
  └── dcam/deltacat_catalog.py → DeltaCAT storage backend (optional)
```

## Integration with Claude Code

After `dcam claude init`, three things land in your project:

1. A `SessionEnd` hook in `.claude/settings.local.json` that runs
   `dcam claude sync` automatically at the end of every Claude Code
   session. No manual chat-start/end needed.
2. A `CLAUDE.md` instruction telling Claude Code to call
   `dcam claude context` at the start of each session, so prior work is
   loaded as structured summaries (files touched, commands run,
   URLs/tickets, errors).
3. A shell hook script at `.claude/hooks/dcam-session-sync.sh`.

The hook reads Claude Code's JSONL transcripts at
`~/.claude/projects/.../<session-uuid>.jsonl`, deduplicates messages by
UUID, follows conversation branches (so retries/edits don't double-count),
and writes everything to dcam's tables.

To wire dcam in as MCP tools instead of shell commands, register the MCP
server with Claude Code:

```bash
claude mcp add dcam dcam serve
```

The agent then calls `dcam_recall_memory`, `dcam_lookup`, `dcam_fetch`,
etc. as native tools.

For multi-agent workflows (manager / dev / reviewer over tmux) and
project-mode (committable team memory with auto-persist on commit), see
**[TMUX.md](TMUX.md)**.

## Integration with Kiro

After `dcam init`, a Kiro hook is installed at `hooks/dcam-pre-tool.sh` that auto-indexes files before edit operations. Agent instructions are added to `AGENTS.md` telling the agent to use `dcam compact`/`dcam lookup`/`dcam fetch` instead of reading full files.

For native tool integration, register the MCP server:

```bash
kiro-cli mcp add --name dcam --scope global --command dcam --args serve
```

The agent then calls `dcam_compact`, `dcam_lookup`, `dcam_fetch`, `dcam_recall_memory` as native tools — no shell commands needed. All dcam tools are auto-approved via `allowedTools: ["@dcam/*"]` in the agent config.

## Integration with Beads

If the `bd` CLI is installed and initialized (`bd init`), dcam automatically:
- Creates a Beads issue for each chat session
- Logs message previews as issue comments
- Closes the issue when the session ends
- Links session IDs to issue IDs for cross-referencing
- Supports multi-agent orchestration via task dependency graphs

If `bd` is not available, dcam works in standalone mode.

## Multi-Agent Orchestration

Two complementary modes ship in dcam:

**1. Beads-driven task queue** — `dcam orchestrate` polls `bd ready` for
unblocked tasks and dispatches them to kiro-cli agents:

```bash
dcam task create "Step 1: Analyze" -p 0
dcam task create "Step 2: Implement" -p 1    # blocked until Step 1 closes
dcam task plan SESSION_ID                    # Auto-decompose via kiro-cli
dcam orchestrate                             # Start the loop
```

**2. Interactive tmux team** — `dcam tmux` lays out a manager / dev /
long-running reviewer session of Claude Code (or any agent CLI), with
first-class support for decisions, critical points, reviews, handoffs,
specs, peer messaging, and dep tracking:

```bash
# Spawn the team (single-host mode):
dcam tmux start <session> --launch
dcam tmux dev <session> <slug> "<brief>" --launch
dcam tmux review <session> --launch

# Decisions, lessons, critical points (rendered into CLAUDE.md/AGENTS.md):
dcam tmux ask <slug> "<title>" --options "A:...|B:..." --epic <e> --op <o>
dcam tmux decide --id N --choice A --rationale "..." --persist claude
dcam tmux critical add "..." --rationale "..." --epic <e> --persist claude
dcam tmux lesson "..." --category review-finding --epic <e> --persist claude

# Pull-based review requests (replaces send-keys notifications):
dcam tmux request-review <slug> --notes "..." --tmux-session <session>
dcam tmux reviews pending|claim <id>|complete <id> --summary "..."

# Peer-to-peer + standup view:
dcam tmux handoff create <from> <to> --files "..." --notes "..."
dcam tmux digest

# Severity-routed escalation (blocker = dev is genuinely stuck):
dcam tmux ask <slug> "<title>" --options "..." --severity blocker
dcam tmux request-review <slug> --notes "..." --severity blocker
dcam tmux escalations                  # focused list of open blockers
dcam tmux escalations --exit-on-open   # exit 2 if any blocker open (CI gate)

# Live event stream + control panel TUI:
dcam tmux watch <session>              # NDJSON snapshot + state-change deltas
dcam tmux feed <session>               # curses control panel reading from watch
dcam tmux feed --remote dev-desk:<session>  # over SSH for hybrid architecture

# Foreground-manager bridge (manager Claude is on local Mac, can't tick
# between user turns; this daemon tees events to a local file the manager
# reads at the start of each turn):
dcam manager-loop --remote dev-desk:<session> --out ~/.dcam/loop.ndjson

# First-step diagnostic when something stops working:
dcam doctor
```

For the **hybrid local-manager + remote-workers** architecture
(recommended for cloud-desk users — see Bug 15 design notes in
[TMUX.md § Architectures](TMUX.md#architectures-all-in-one-vs-hybrid)),
the manager runs on your local Mac in your interactive terminal and
consumes `dcam tmux watch` over SSH. The `--launch` calls in the
`tmux dev/review` snippet above run on the remote dev desk; only the
manager Claude lives locally.

Decisions, lessons, critical points, specs, handoffs, reviews, and
per-session structured summaries are all committed alongside source
code via project mode (`dcam project init`). A pre-commit hook keeps
`CLAUDE.md`/`AGENTS.md` in sync with the JSON state automatically.

See **[TMUX.md](TMUX.md)** for the full workflow, role prompts,
recovery procedures (including bd-database corruption recovery), and
end-to-end walkthrough.

### What `dcam tmux feed` looks like

```
┌─ Agents ──────────────────────────┐┌─ Key context ────────────────────────────┐
│  api          Add /v2/sessions    ││ Open decisions:                          │
│    → ready for review             ││   BLOCKER DEC-7  [api]  Token storage    │
│    BLOCKER REQ-3 pending          ││   DEC-8  [auth]  Refresh window length   │
│                                   ││                                          │
│  auth         Add OAuth refresh   ││ Active critical points:                  │
│    → started; tracing handler     ││   CP-1  [api]  Always validate at edges  │
│                                   ││                                          │
│                                   ││ Pending handoffs:                        │
│                                   ││   HO-2  api → auth: shared session shape │
└───────────────────────────────────┘└──────────────────────────────────────────┘
┌─ Events (j/k to scroll, q to quit) ─────────────────────────────────────────────┐
│  13:42:18  review_requests_added       REQ-3   "Token storage refactor"         │
│  13:41:55  decisions_changed           DEC-7   Token storage                    │
│  13:39:02  dev_tasks_changed           ACS-9g3 [dev:api] Add /v2/sessions       │
└─────────────────────────────────────────────────────────────────────────────────┘
 dcam tmux feed • 27 events buffered
```

Blockers render in reverse video so they're hard to miss; the agent
tree groups review-requests under their owning slug; the events log
streams from the same `dcam tmux watch` NDJSON the manager Claude
consumes over SSH.

## Running Tests

```bash
pip install pytest
pytest tests/
```

## Namespace Isolation

Use `--namespace` to isolate data between projects:

```bash
dcam --namespace project-a chat start --title "Work on project A"
dcam --namespace project-b chat start --title "Work on project B"
dcam --namespace project-a chat list   # Only shows project A sessions
```

## Global Options

```bash
dcam --namespace NAME           # Isolate data by project (default: dcam)
dcam --search-backend bm25      # BM25 ranked search (default)
dcam --search-backend substring  # Exact substring matching
dcam --catalog local            # Flat parquet files (default)
dcam --catalog delta            # Partitioned + versioned deltas
dcam --catalog deltacat         # DeltaCAT ACID storage
dcam --root PATH                # Override storage root (also via DCAM_ROOT env);
                                # in project mode, auto-discovered by walking
                                # up from cwd looking for .dcam/
```

Global flags work either before or after the subcommand:

```bash
dcam --namespace foo claude context
dcam claude context --namespace foo   # equivalent
```

## Example Workflow

### With Claude Code (recommended for new projects)

```bash
# Day 0: Wire dcam into the project (once).
cd /path/to/your-project
dcam claude init
dcam memory add "Uses Python 3.11, FastAPI backend" --name tech-stack
dcam memory add "Deploy with: make deploy-prod" --name deploy-cmd

# Day 1: Just open Claude Code and work. Sessions auto-sync at end.
claude
# ... feature work happens; SessionEnd hook syncs everything to dcam ...

# Day 2: Open Claude Code again. CLAUDE.md instruction auto-loads context.
claude
# (Inside the session: structured summaries of recent work appear via
# `dcam claude context`. Search prior work with `dcam claude search`.)

# Anytime: review what was done across sessions.
dcam claude list
dcam claude search "Stripe webhook"
dcam claude recall <session-id>

# When you're ready for parallelized agent work, spin up the team:
dcam project init                           # Make memory committable
dcam project install-hook                   # Auto-persist on commits
dcam tmux start payment --launch
dcam tmux dev payment api "Add /v2/sessions handler" --launch
dcam tmux dev payment auth "Add OAuth refresh" --launch
dcam tmux review payment --launch

# Watch the team live (in a separate terminal — locally or over SSH):
dcam tmux feed payment
# Or, on your local Mac while workers run on a remote dev desk:
dcam tmux feed --remote dev-desk:payment

# When a dev hits something they can't proceed without, they file a blocker:
dcam tmux ask api "Token storage: server vs cookie?" --severity blocker \
  --options "server|cookie" --recommend server

# The feed TUI highlights blockers in reverse video; CI can also gate on:
dcam tmux escalations --exit-on-open

# (See TMUX.md for the full multi-agent workflow.)
```

### With Kiro

```bash
# Day 0: Set up project memory (once)
dcam init
dcam memory add "Uses Python 3.11, FastAPI backend" --name tech-stack
dcam memory add "Deploy with: make deploy-prod" --name deploy-cmd
dcam memory add "Tests: pytest tests/ -x" --name test-cmd

# Day 1: Start working on a feature
dcam compact ./src/                    # Index the codebase
dcam chat start --title "Add payment API"

# ... work happens, messages stored ...

dcam chat end abc123 --summary "Added Stripe webhook handler"

# Day 2: Pick up where you left off
dcam chat list                         # See yesterday's session
dcam chat recall abc123                # Review what was done
dcam memory recall tech-stack          # Remember the stack
dcam lookup PaymentHandler             # Find the code you wrote
dcam chat start --title "Add payment tests" --from abc123

# ... continue working with full context + project memory injected ...
```
