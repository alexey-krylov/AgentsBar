# Agents Bar architecture

Agents Bar has one SwiftBar entry point and a process boundary per data source. The host collects facts, applies attention rules and produces a single menu. A provider understands its application's storage, events and available actions.

```text
Claude transcripts and hooks    Codex rollouts and index    Hooch session headers    Kimi editor metadata and wire events
              |                           |                           |                          |
         claude provider             codex provider              hooch provider              kimi provider
              +---------------------------+---------------------------+--------------------------+
                                          |
                                 validated snapshots
                                          |
                         host + local marks -> SwiftBar
                                          |
                                click -> owning provider
```

## Provider API v1

Put a manifest and executable in a directory outside the SwiftBar plugins folder. Point `extra_providers` at that directory to load it. Bundled providers use the same protocol. A new provider requires no dispatcher or renderer changes.

```json
{
  "api_version": 1,
  "id": "example",
  "name": "Example Agent",
  "icon": "◇",
  "short_name": "Ex",
  "executable": "reader"
}
```

A provider can declare `notification_image`, a relative PNG or JPEG within its directory, or `editor_extension`, the installed editor extension ID whose package icon supplies the artwork. Agents Bar resolves the local asset when sending a banner so extension upgrades can change its location.

An ID must match `[a-z][a-z0-9_-]{0,63}` and be unique. The executable must reside inside the provider directory. The host runs it once per request, sends one UTF-8 JSON object on stdin and expects one JSON object on stdout. Use stderr for diagnostics. The request includes `api_version`, the provider's `config`, an isolated `cache_dir`, and Unix timestamps `now` and `since`. Python providers can use the bundled `agentsbar.provider.run`. Other runtimes can implement the same wire format.

| Operation | Additional request fields | Response |
|---|---|---|
| `scan` | None | `sessions` array within the activity window, including confirmed ongoing work. Set `partial` when results are incomplete. Optional `error`, `info` (display strings), and `quota` (usage windows) |
| `lookup` | `keys` array | `results` array with `key` and `status` for every requested key. A `found` entry includes its `session`. Other statuses are `missing` and `unavailable` |
| `act` | `key` and an advertised `action` | `{"ok": true}` on success or `{"ok": false, "error": "..."}` when the target or action is unavailable |

Each quota window carries a `store_id`, a `limit_id`, a `label` of `primary` or `secondary`, and four integers: `used_percent`, `window_minutes`, `observed_at` and `resets_at`. A calendar-month window uses `calendar_month: true` and `window_minutes: 0`. A Stats Today scan requests `include_tokens: true` and can return `tokens` with nonnegative `prompt` and `output` counts between `since` and `now`. Timestamps use Unix seconds. The host displays valid, unexpired windows under Stats.

A scan record can be as small as this:

```json
{
  "key": {"provider_id": "example", "store_id": "default", "native_id": "demo-42"},
  "title": "Review the storage index",
  "client": "terminal",
  "phase": "unknown",
  "last_activity_at": 1795497600,
  "actions": ["reveal_folder"]
}
```

* The key identifies the **application, configured store and native conversation**. Use the same key when a file moves, when a different client opens it, or when an index adds its title. A matching UUID across two providers is insufficient evidence to merge them. Providers filter background agents at discovery. An owning application may also supply `backend_keys` for verified sessions in other providers. The host suppresses those exact rows in the main list and preserves explicit bookmarks.
* Required fields are `key`, `title`, `phase`, `last_activity_at` (nullable), and `actions`. Phases are `working`, `waiting`, `idle`, and `unknown`. Pass `completed_at` only for a known completed turn. Replay preserves its timestamp. Prefer Unix seconds; UTC ISO timestamps are also accepted for activity and completion. A client value of `terminal` adds the terminal glyph.
* `parent_native_id` links a session to a parent in the same provider and store. `is_worker` identifies delegated work even without a visible parent. The menu groups visible rows after filtering. Each row keeps its own action key and notification state. Missing ancestors and cycles never remove a visible session.
* Native workers without independent actions are listed in `worker_details` as title and phase pairs. Each belongs to its owning session and has no separate menu key, notification or click handler.
* Optional fields include `cwd`, `client`, `executor`, `model`, `group`, `archived`, `subagents` (count), `state_since` (Unix seconds), and `evidence`. Provider-specific actions use `action_labels`. An action ID follows the same syntax as a provider ID.
* The host creates action lines using a fixed dispatcher and an encoded key. The provider resolves the key against its current store and rechecks capabilities at click time. Use `open` to open an exact conversation, `raise_terminal` for an existing terminal, and `resume_terminal` for explicitly starting a continuation. A generic fallback such as revealing the transcript has its own label.
* Provider processes run with the user's privileges. The process boundary isolates failures and enforces the polling deadline. Titles, model names, tags and paths are display data. The renderer escapes SwiftBar control syntax.

## Attention and persistence

One SwiftBar invocation gathers all enabled providers concurrently. Each provider receives one batch scan. A batch lookup follows if saved bookmarks are absent from the scan. Both share the same deadline. On a timeout or partial failure the host can display a previously observed row as unavailable, with its last observation time. Recovered rows resume normal classification. An empty successful scan removes expired unpinned cache entries.

The host stores snapshots, bookmarks, tags, acknowledgements, hide timestamps and preferences in SQLite. User marks use the full session key. A bookmark survives temporary provider failure, a move to a different folder and the normal recent-activity window. Stored snapshots do not authorize launching a stale action. Providers read source stores and put derived data in their own cache directory.

Confirmed working and waiting sessions share the yellow counter. Only a completion timestamp can start the green interval. Acknowledgement or expiry starts the blue interval. A session of uncertain status stays visible in white and does not trigger a reminder or hold a wake assertion. A folder collision marker identifies concurrent active sessions in the same working directory. Hide-until-next-activity and bulk hide use activity cutoffs.

A repeated Claude import preserves local edits. Each legacy file has its own import marker and the global dismiss timestamp is scoped to the selected Claude store. The import leaves legacy hook files and settings in place.

## Source-specific behavior

* **Claude Code.** The adapter combines interactive transcript metadata with hook state and subagent activity. A tab switch alone cannot prove a turn completed. A shared hook installation feeds both bars. [Provider details](providers/claude/README.md)
* **Codex.** One adapter handles terminal and IDE threads. Identify the owning rollout before reading copied fork history. Match turn start, completion and abort events to the current turn, and treat stale work as uncertain. Test native terminal resume separately from editor window routing. [Provider details](providers/codex/README.md)
* **Hooch Code.** Workspace sessions, the no-workspace section and projectless chats are indexed by their metadata files. The model and its backend can change without changing the source badge. An interrupted run can leave a start marker on disk. Exact live phase and direct navigation require a cooperating editor window. [Provider details](providers/hooch/README.md)

* **Kimi Code.** The standalone extension writes `vscode_legacy_approval` when it creates or attaches to a session. The reader checks this marker or the extension lock identity, excludes other lock owners, and reads recent turn and interaction events from the main agent. Active phases require a live extension process. The reader supports bookmark lookup outside the recent window.

## Menu and shared settings

Agents Bar owns its menu formatters, icon renderer and platform integrations. The host and provider helpers load the same translation files from `agentsbar/locales/`. Source-independent marks and actions still use the full provider key in SQLite. The settings reader overlays Agents Bar settings on the existing Claude Agents Bar settings in the default installation. Third-party provider names and conversation content retain their own language.

Session rows use SF Symbols for actions and metadata, ANSI-colored state and tag glyphs, and the provider logo for provenance. `agentsbar/menu_icon.js` (AppKit through `osascript -l JavaScript`) draws the editor-extension icon at 11 pt (two points under the 13 pt status dot) and 2x density, alone or after the dot, once per provider and colour; the result is cached under `icons/` in the app home, keyed on the source file and the drawing script. A manifest may name, inside the extension, a monochrome logo with `menu_template` (tinted white or black for the theme; Hooch uses its activity-bar jar) or a light/dark pair of transparent logos with `menu_images` (Codex uses the extension's black and white SVGs); the variant for the current theme (`OS_APPEARANCE`) is picked by the plugin, because SwiftBar 2.1.1 swaps the halves of its own `light,dark` image form. Rows carry the dot-and-logo image only when the menu shows more than one provider and *Show provider* is on; otherwise the status emoji stays and the logo appears on the submenu's source row. Without a logo, or with `text_badges`, a native menu-item badge (SwiftBar `badge=`) beside the submenu chevron is used instead. Imaged rows carry no `color=`, because SwiftBar 2.1.1 drops an inline image when it recolours a `color=` row on hover. The hover tooltip is omitted. The model is available as a submenu row; `last_tool_use` is accepted but not displayed. Optional snapshot fields include `state_since`, `context_used`, `context_window_tokens`, `context_remaining_percent` (the client's reported value), `last_tool_use`, `git_branch`, `is_worktree`, `project_dir` and `group_order`. A source that advertises `delete` must confirm the operation and explicitly return `deleted: true` before the host clears that key's local marks.

## Verification

Exercise the production entry point with an external fixture provider. Give it a native ID that another provider already owns. Verify that actions and user marks stay scoped, then stall the process and ensure the next menu still renders. Repeat a scan with a pinned row outside the window. Recover the source and check that its actions return. Each adapter has additional fixtures for its storage format. GUI acceptance includes multi-window routing, a live CLI session and light/dark SwiftBar appearance.
