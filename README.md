<h1 align="center">Agents Bar</h1>

<p align="center">
  Every coding agent's status in the macOS menu bar — Claude Code, Codex and Kimi Code sessions in one list, sorted by which one needs you.
</p>

<p align="center">
  <a href="https://alexey-krylov.github.io/AgentsBar/"><b>Website</b></a> ·
  <a href="#install">Install</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="ARCHITECTURE.md">Architecture</a>
</p>

<p align="center">
  <img src="web/assets/shot-menu.png" width="415" alt="The Agents Bar menu: counters in the menu bar, then sessions from Claude Code, Codex and Kimi Code grouped by state" />
</p>

> Agents Bar is the successor to [Claude Agents Bar](https://github.com/alexey-krylov/ClaudeAgentsBar), which is deprecated and archived. Its hooks keep working here, and `./agents-bar.5s.py import-claude` brings over bookmarks, tags, acknowledgements and hidden sessions.

## Why

Run a few agents at once and the one that needs you is never the window in front. Agents Bar keeps the answer in the menu bar: what is working, what is waiting for approval, what finished while you looked away. One click takes you to the editor tab or terminal that owns the session.

## Highlights

- **One list for every agent.** Claude Code, Codex and Kimi Code side by side, each row marked with its application's logo when more than one source is in the menu. More sources plug in through a small [provider protocol](ARCHITECTURE.md).
- **Sorted by urgency.** 🟡 working or waiting · 🟢 finished and unread · 🔵 seen · ○ older · (?) unknown. Three counters in the menu bar answer “does anything need me?” without opening anything.
- **Straight to the session.** A click opens the editor thread or raises the terminal that owns it; terminal sessions are marked `❯` and can be resumed.
- **Small marks, fewer window switches.** `❓` permission prompt, `🤖×N` subagents, `⚠ 88%` context nearly full, `ⓦ` linked worktree, `⎇` two sessions in one checkout.
- **Banners and voice.** A spoken summary when a turn finishes, a reminder until you answer a prompt or read a result, quiet hours and pauses for the evening.
- **Bookmarks, tags, quotas.** Pin or colour-tag sessions; see Claude, Codex and Kimi quota windows and today's activity under **Stats**.
- **Local and light.** Reads the agents' own files on disk; no daemon, no API calls for session state, Python standard library only.

For Hooch Code, [connect TurnEnd](providers/hooch/README.md#completion-notifications-from-hooch-code-179-or-later) to speak the final reply after the queue drains. [Worker sessions](providers/hooch/README.md#worker-sessions) appear under their parent.

## Install

Needs macOS, [SwiftBar](https://swiftbar.app) with a plugins folder selected, and `/usr/bin/python3` 3.9 or newer.

```sh
brew install --cask swiftbar
brew install alexey-krylov/agents-bar/agents-bar
agents-bar setup
agents-bar doctor
```

`setup` links the plugin into SwiftBar and registers the Claude Code event hooks, reusing an existing Claude Agents Bar hook when there is one; add `--notifications` for native Claude notifications on a fresh profile. `doctor` checks the link, the hooks and every enabled source. `agents-bar teardown` removes the link and the hooks; bookmarks and preferences stay under `~/Library/Application Support/AgentsBar/`.

<details>
<summary>Install from a checkout</summary>

Keep the checkout outside the SwiftBar plugins folder.

```sh
git clone https://github.com/alexey-krylov/AgentsBar.git
cd AgentsBar
bin/agents-bar setup
bin/agents-bar doctor
```

To preview the menu with a temporary database: `AGENTS_BAR_HOME="$(mktemp -d)" ./agents-bar.5s.py`.
</details>

## Sources

| Source | Reads | Notes |
|---|---|---|
| **Claude Code** | Local transcripts and hook events | Context comes from the window Claude Code reports through its status line. See the [Claude provider](providers/claude/README.md) for hook setup. |
| **Codex** | Editor and CLI rollouts under `$CODEX_HOME` or `~/.codex` | Opens editor threads or resumes terminal conversations. See the [Codex provider](providers/codex/README.md). |
| **Kimi Code** | Sessions of the Moonshot editor extension in `~/.kimi-code` | Set `providers.kimi.root` for a custom store; plan limits come from the installed Kimi CLI. |

## Using the menu

Open a session's submenu to mark a finished turn as read, hide it until its next activity, bookmark it or give it a tag. **Session** holds file and ID actions; Claude sessions also offer a spoken recap and confirmed deletion. Project, branch, model and context rows appear when the source reports them.

**Show provider** uses model logos on Hooch Code rows even when Hooch is the only source. The submenu keeps the application, agent and model information. A model without a recognized family uses the Hooch logo. The monochrome model icons come from `@lobehub/icons-static-svg` 1.107.0 ([MIT license](providers/hooch/logos/LICENSE)).

**Grouping** can fold Hooch workers into the parent submenu, show an inline tree or keep the list flat. Native Claude Code and Codex workers appear as status details in the owning session submenu when hooks or rollout metadata identify them. They have no independent chat actions.

**Tools** controls notifications (quiet hours, pauses, banner or voice), keep-awake, grouping, compact counters and *Show provider*, which turns the row logos on and off. **Stats → Today** shows activity by source since midnight, with Claude's token and model breakdown and Kimi's token counts.

Run `bin/install-notification-senders` to give each source its own notification sender with its own icon. It builds small apps under `~/Applications/Agents Bar Senders` from the installed terminal-notifier and the extensions' artwork; allow notifications for each when macOS asks, and run it again after an icon or terminal-notifier update.

## Configure

Settings live in `~/Library/Application Support/AgentsBar/config.json` (override the directory with `AGENTS_BAR_HOME`). Every key is optional.

```json
{
  "window_sec": 10800,
  "fresh_sec": 3600,
  "ack_sec": 3600,
  "show_provider": true,
  "providers": { "codex": { "stores": [{ "id": "default", "root": "~/.codex" }] } },
  "extra_providers": []
}
```

<details>
<summary>All settings</summary>

* `language` selects English, Russian, German, French, Italian, Vietnamese, Simplified Chinese or Traditional Chinese (`en`, `ru`, `de`, `fr`, `it`, `vi`, `zh`, `zh-TW`). The default profile inherits your Claude Agents Bar language setting and otherwise follows macOS. Set `"language": "auto"` to follow the system explicitly.
* `menubar_icon`, `menubar_icon_fallback`, `title_max`, `model_badge`, `context_warning_threshold` and `hide_archived_sessions` follow the original Claude Agents Bar settings. Normal mode supports an SF Symbol (`sf:...`), a template image, a color image or a glyph. Compact mode shows colored counters.
* `window_sec` sets the recent activity window. `fresh_sec` and `ack_sec` set the green and blue intervals in seconds. A new turn completion resets the acknowledgement.
* `provider_timeout` sets a shared collection deadline in seconds, greater than zero and less than five. The menu shows a diagnostic under **Tools** for a stalled or unreadable source.
* `text_badges` displays short names instead of logos and symbols. `compact` sets the initial compact-counter preference and `show_provider` the initial *Show provider* preference; **Tools** can change both, along with grouping and wake settings.
* `idle_reminder_sec` and `waiting_reminder_sec` set the initial reminder delays for fresh completions and pending input. The inherited defaults are 30 and 10 minutes. Set an interval to zero to disable it. **Tools → Notifications** controls quiet hours, temporary pauses and audio. Existing Claude hooks can deliver their original spoken summaries and clickable banners.
* Set the top-level JSON arrays `notify_phrases`, `notify_wait_phrases` and `notify_idle_phrases` for completion, requests for input and reminders about unread completions. Each notification picks one phrase at random from its event list. Completion speech starts with that phrase and appends the summary from the final reply line (for example, `*-- Session name - Fixed the parser*`). Without a closing marker it speaks the phrase alone. Waiting and unread reminders speak the phrase, then the name and summary from the marker when present. Speech starts after a one-second delay and shares the Claude speech lock in the default profile. Set `notify_say_gap_sec` for the gap between announcements and `notify_say_stale_sec` for the maximum queue wait. `notify_threshold_sec` suppresses completion notifications for shorter turns when their duration is known (default 30 seconds). Existing Claude Agents Bar notification hooks read their own configuration.
* `notify_usage_threshold_start` and `notify_usage_threshold_step` shape Claude's 5-hour quota alerts: a banner when usage first reaches the start percentage, then one every step, plus a final critical banner at 95. Defaults 50 and 10; with `75` and `3` the banners stay quiet until the window is three quarters full.
* Each provider accepts `enabled` and its own settings. A store ID is part of the identity of every bookmark in that store; keep it stable if the path changes. Kimi's plan-limit lookup uses the installed Kimi CLI's authenticated loopback API at most every five minutes; set `providers.kimi.quota` to `false` to disable it.
* An external provider directory must be added to `extra_providers` to run; use an executable you trust.
</details>

## Development

The project uses the Python standard library. The provider protocol, failure behaviour and extension guide are in [ARCHITECTURE.md](ARCHITECTURE.md); user-visible changes go to the [changelog](CHANGELOG.md).

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

For a GUI check, verify the source logos in light and dark mode, open rows with similar names from separate windows, and make sure a click on an active terminal session targets the intended terminal. A text snapshot alone cannot verify macOS window routing.
