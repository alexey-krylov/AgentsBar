# Changelog

## 1.4.0 — 2026-12-24

Recognize Hooch Code models directly in the menu, including worker sessions and single-source menus. The Hooch jar remains in the source details and identifies unknown models. A hollow circle marks older sessions. A question mark indicates missing status information.

## 1.3.1 — 2026-12-24

Within each status, newer turns now appear first using the same clock as the displayed age. Streamed text, metadata writes and ordinary worker updates no longer move an older active conversation above a newer one. Requests for input keep their priority.

## 1.3.0 — 2026-12-24

Grouping now folds Hooch workers under their parent in submenu mode. Claude Code and Codex show native worker details in the owning chat menu. Completed workers and intermediate queued replies are silent by default. [Configure the menu and speech](providers/hooch/README.md#worker-sessions).

## 1.2.0 — 2026-12-23

Hooch Code can now [notify Agents Bar directly](providers/hooch/README.md) after each successful turn. Queued replies keep their own spoken summaries. Enable the TurnEnd hook per editor profile to replace completion polling without duplicate announcements.

## 1.1.1 — 2026-12-11

Hooch Code session scans now ignore files such as Finder’s `.DS_Store` beside session directories. Opening a session folder no longer leaves the menu showing an incomplete scan.

## 1.1.0 — 2026-12-09

### Menu and notifications

- Claude's 5-hour quota alerts are configurable: `notify_usage_threshold_start` sets the percentage of the window where the first banner fires, and `notify_usage_threshold_step` the gap between banners, each banner quoting the actual percentage and the time left before the window resets. The critical 95 % banner is unchanged. The defaults keep the previous 50/60/70/80/90 ladder, so nothing changes until the keys are set; `75` and `3` keep the menu quiet while the window is less than three quarters full.

## 1.0.0 — 2026-12-04

First release of Agents Bar. A single SwiftBar menu tracks conversations across four coding agents and refreshes every five seconds.

### Session sources

- **Claude Code** reads local transcripts and hook events, including requests for approval and subagent activity. Existing Claude Agents Bar hooks can feed both plugins. The importer brings over bookmarks, tags, acknowledgements and hidden sessions. Context indicators use the window and remaining percentage reported by Claude Code’s status line when it runs.
- **Codex** tracks VS Code and terminal conversations from local rollouts. It reads turn and tool events, context usage and account quota windows. Available actions include opening an editor thread, optionally through the Codex Sessions extension, and resuming a terminal conversation. The source row names the editor configured for the store, such as VSCodium.
- **Hooch Code** discovers workspace and projectless chats in VS Code and VSCodium, including conversations with local models. The disk reader shows a newly started run and recognizes a finished reply even without window integration. A cooperating editor window supplies exact live phases and direct navigation.
- **Kimi Code** recognizes sessions used by the standalone Moonshot editor extension and displays its own source badge. The session submenu can reveal the conversation folder in Finder.

### Menu and notifications

- Status dots, terminal indicators and colored counters show whether a session needs attention. When the menu holds sessions from more than one application, each row also shows that application's logo from its editor extension, drawn once and cached; Codex and Hooch Code use transparent variants matched to the menu theme. *Tools → Show provider* turns the row logos off. Without a logo, or with text badges enabled, a badge beside the submenu arrow names the source. The menu supports compact counters, editor grouping, bookmarks, tags, acknowledgement, and hiding a row until its next activity.
- Session submenus show the source application with its logo, the project, branch or linked worktree, model and context usage when the source supplies them. The interface includes eight languages.
- Completion, waiting and unread notifications support configurable phrases, quiet hours, audio controls and reminders. Spoken completion announcements play the phrase first, pause, then read the summary from the closing reply marker. Concurrent announcements share a speech queue.
- Optional per-provider macOS sender apps use local provider artwork for the notification icon. Banner clicks use the navigation actions available for that session.

### Statistics and configuration

- The Today dialog counts active sessions per source since local midnight. It also shows Claude's detailed activity breakdown in the default profile and Kimi's input and output token counts.
- The Stats menu displays reported Claude, Codex and Kimi quota windows. Kimi uses the authenticated local CLI to retrieve account limits in the background and shows the remaining percentage and reset time.
- The keep-awake setting supports off, automatic and always-on modes. The CLI includes setup, teardown, diagnostics, version reporting and Claude usage refresh.
- Additional session providers register through a manifest and a versioned JSON protocol. Each provider has its own namespace and cache. Bookmarks and tags retain their source identity across scans.
