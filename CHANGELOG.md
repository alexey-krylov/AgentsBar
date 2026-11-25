# Changelog

## Unreleased

- Agents Bar now ships its own menu, localization and provider helpers. The older Claude Agents Bar plugin entry point and unused actions have been removed from the distribution.

- Claude session context indicators use the window and remaining percentage reported by Claude Code’s status line. Sessions without a current reading use the existing store setting.

## 1.0.0 — 2026-11-24

First release of Agents Bar. A single SwiftBar menu tracks conversations across four coding agents and refreshes every five seconds.

### Session sources

- **Claude Code** reads local transcripts and hook events, including requests for approval and subagent activity. Existing Claude Agents Bar hooks can feed both plugins. The importer brings over bookmarks, tags, acknowledgements and hidden sessions.
- **Codex** tracks VS Code and terminal conversations from local rollouts. It reads turn and tool events, context usage and account quota windows. Available actions include opening an editor thread and resuming a terminal conversation.
- **Hooch Code** discovers workspace and projectless chats in VS Code and VSCodium, including conversations with local models. The disk reader shows a newly started run and recognizes a finished reply even without window integration. A cooperating editor window supplies exact live phases and direct navigation.
- **Kimi Code** recognizes sessions used by the standalone Moonshot editor extension and displays its own source badge. The session submenu can reveal the conversation folder in Finder.

### Menu and notifications

- Source badges, terminal indicators and colored counters distinguish where a session runs and whether it needs attention. The menu supports compact counters, editor grouping, bookmarks, tags, acknowledgement, and hiding a row until its next activity.
- Session submenus show the project, branch or linked worktree, model, context usage and recent tool when the source supplies them. The interface includes eight languages.
- Completion, waiting and unread notifications support configurable phrases, quiet hours, audio controls and reminders. Spoken completion announcements play the phrase first, pause, then read the summary from the closing reply marker. Concurrent announcements share a speech queue.
- Optional per-provider macOS sender apps use local provider artwork for the notification icon. Banner clicks use the navigation actions available for that session.

### Statistics and configuration

- The Today dialog counts active sessions per source since local midnight. It also shows Claude's detailed activity breakdown in the default profile and Kimi's input and output token counts.
- The Stats menu displays reported Claude, Codex and Kimi quota windows. Kimi uses the authenticated local CLI to retrieve account limits in the background and shows the remaining percentage and reset time.
- The keep-awake setting supports off, automatic and always-on modes. The CLI includes setup, teardown, diagnostics, version reporting and Claude usage refresh.
- Additional session providers register through a manifest and a versioned JSON protocol. Each provider has its own namespace and cache. Bookmarks and tags retain their source identity across scans.
