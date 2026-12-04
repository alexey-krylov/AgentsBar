# Agents Bar

A SwiftBar plugin for following Claude Code, Codex, Hooch Code and Kimi Code conversations from the macOS menu bar. Open the menu to find a session that needs input, see where it came from and get back to it.

Website: <https://alexey-krylov.github.io/AgentsBar/>

```text
🟡2 🟢1
──────────────────────────────────────────────────
🟡✳︎ Release review · ❓ · waiting 2m
🟡⬡ ❯ Schema migration · 4m
🟢🫙 Index discussion · 1m
```

The circle shows attention state. Yellow covers working and waiting sessions, green marks a recently finished turn, blue marks an acknowledged or aged completion, and white covers older sessions and uncertain state. When the menu holds sessions from more than one application, the circle is followed by that application's logo, taken from its installed editor extension; without a logo, or with `text_badges`, a badge beside the submenu arrow identifies it instead. *Tools → Show provider* turns this off, leaving the logo only in the row's submenu. A terminal session has an additional `❯` before the title. Open a row's submenu for the source name, model when known, available actions, tags and bookmarks. The top-level counters combine all enabled sources.

## Install from a checkout

Requires macOS, SwiftBar and Python 3.9 or newer at `/usr/bin/python3`. Agents Bar can run in a fresh profile with its own Claude Code hooks. Keep the checkout outside the SwiftBar plugins directory. Choose a plugins directory in SwiftBar, then clone and set up Agents Bar:

```sh
git clone https://github.com/alexey-krylov/AgentsBar.git
cd AgentsBar
bin/agents-bar setup
bin/agents-bar doctor
```

Setup links the entry point into SwiftBar and registers the configured Claude profiles' event recorders, reusing an existing Claude Agents Bar hook when available. Add `--notifications` to setup to enable native Claude notifications on a fresh profile. Codex, Hooch Code and Kimi Code read their local stores. Doctor checks the link, Claude hooks and every enabled source. SwiftBar refreshes the menu every five seconds.

Use `bin/agents-bar teardown` to remove the installed link and this checkout's hook registrations. Bookmarks and preferences stay under `~/Library/Application Support/AgentsBar/`. To preview the menu with a temporary database, run:

```sh
AGENTS_BAR_HOME="$(mktemp -d)" ./agents-bar.5s.py
```

### Connect the sources

* **Claude Code ✳︎** uses Claude's local transcripts and event sidecars. The context indicator uses the session’s reported window when Claude Code runs its status line. An existing Claude Agents Bar hook can supply the events. For a fresh install, see the [Claude provider](providers/claude/README.md) for hook setup. Bring over existing bookmarks, tags, acknowledgements and hide cutoffs with `./agents-bar.5s.py import-claude`. This import can be run again. It writes to the Agents Bar database.
* **Codex ⬡** discovers local editor and CLI conversations under `$CODEX_HOME` or `~/.codex`. The rollout supplies the event history and the session index supplies names when available. See the [Codex provider](providers/codex/README.md) for terminal resumption and editor configuration.
* **Hooch Code 🫙** reads session headers from VS Code and VSCodium, including projectless chats and local-model conversations. The badge identifies Hooch even when it uses Pi or OpenCode to reach the model. See the [Hooch provider](providers/hooch/README.md) for custom profile roots and available actions.

* **Kimi Code Ⓚ** reads sessions used by the standalone Moonshot editor extension from `~/.kimi-code`. It recognizes the extension’s session metadata and active client identity in the shared Kimi store. Set `providers.kimi.root` for a custom store. Use the session submenu to reveal its folder in Finder.

## Configure

Settings live in `~/Library/Application Support/AgentsBar/config.json`. Override this directory with `AGENTS_BAR_HOME`, for example to run development builds alongside your regular menu. All keys are optional.

```json
{
  "window_sec": 10800,
  "fresh_sec": 3600,
  "ack_sec": 3600,
  "provider_timeout": 3.5,
  "text_badges": false,
  "providers": {
    "codex": {"stores": [{"id": "default", "root": "~/.codex"}]},
    "hooch": {"enabled": true}
  },
  "extra_providers": []
}
```

* `language` selects English, Russian, German, French, Italian, Vietnamese, Simplified Chinese or Traditional Chinese (`en`, `ru`, `de`, `fr`, `it`, `vi`, `zh`, `zh-TW`). The default profile inherits your Claude Agents Bar language setting and otherwise follows macOS. Set `"language": "auto"` to follow the system explicitly.
* `menubar_icon`, `menubar_icon_fallback`, `title_max`, `model_badge`, `context_warning_threshold` and `hide_archived_sessions` follow the original Claude Agents Bar settings. Normal mode supports an SF Symbol (`sf:...`), a template image, a color image or a glyph. Compact mode shows colored counters.
* `window_sec` sets the recent activity window. `fresh_sec` and `ack_sec` set the green and blue intervals in seconds. A new turn completion resets the acknowledgement.
* `provider_timeout` sets a shared collection deadline in seconds, greater than zero and less than five. The menu shows a diagnostic under **Tools** for a stalled or unreadable source.
* `text_badges` displays short names instead of symbols. `compact` sets the initial compact-counter preference. The **Tools** menu can change the counters, grouping and wake settings.
* `idle_reminder_sec` and `waiting_reminder_sec` set the initial reminder delays for fresh completions and pending input. The inherited defaults are 30 and 10 minutes. Set an interval to zero to disable it. **Tools → Notifications** controls quiet hours, temporary pauses and audio. Existing Claude hooks can deliver their original spoken summaries and clickable banners.
* Set the top-level JSON arrays `notify_phrases`, `notify_wait_phrases` and `notify_idle_phrases` for completion, requests for input and reminders about unread completions. Each notification picks one phrase at random from its event list. Completion speech starts with that phrase and appends the summary from the final reply line (for example, `*-- Session name - Fixed the parser*`). Without a closing marker it speaks the phrase alone. Waiting and unread reminders speak the phrase, then the name and summary from the marker when present. Speech starts after a one-second delay and shares the Claude speech lock in the default profile. Set `notify_say_gap_sec` for the gap between announcements and `notify_say_stale_sec` for the maximum queue wait. `notify_threshold_sec` suppresses completion notifications for shorter turns when their duration is known (default 30 seconds). Existing Claude Agents Bar notification hooks read their own configuration.
* Each provider accepts `enabled` and its own settings. A store ID is part of the identity of every bookmark in that store. Keep it stable if the path changes. An external provider directory must be added to `extra_providers` to run; use an executable you trust.

## Using the menu

Run `bin/install-notification-senders` to give each source its own macOS notification sender icon. The installer builds per-provider applications under `~/Applications/Agents Bar Senders` using the installed terminal-notifier and local extension artwork. Allow notifications for each sender when macOS prompts. Run the command again after an icon or terminal-notifier update. Without an installed sender, banners attach the artwork inside the notification. For Codex, Hooch and Kimi, the subtitle also names the provider. Waiting requests keep ❓ and unread reminders keep ⚠️.

**Refresh**, **Bookmarks**, **Tools** and **Stats** use the SwiftBar icons and translations from Claude Agents Bar. Open a session submenu to mark a completed turn as read, hide it, pin it or toggle a Finder-style tag. The **Session** submenu holds file and ID actions. Claude also provides spoken recap and confirmed deletion. Navigation follows the capabilities of each provider.

Project and branch rows distinguish linked worktrees and shared working directories. When a source reports model context usage or a recent tool, those details appear in its submenu. All information is available directly in the menu; hovering a session does not request a tooltip. **Stats → Today** shows activity by source and Kimi's input and output tokens since local midnight, and Claude's detailed token and model breakdown where available. Kimi counts usage records from its editor sessions, including cached input. Account-wide Kimi plan limits appear in Stats for the windows Kimi reports. Agents Bar uses the installed Kimi CLI’s authenticated loopback API in the background, at most once every five minutes. Set `providers.kimi.quota` to `false` to disable this lookup.

## Development

See the [changelog](CHANGELOG.md) for the features included in 1.0.0. The project uses the Python standard library. The provider protocol, failure behavior and extension guide are documented in [ARCHITECTURE.md](ARCHITECTURE.md).

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

For a GUI check, verify all four badges in light and dark mode, open rows with similar names from separate windows, and make sure a click on an active terminal session targets the intended terminal. A text snapshot alone cannot verify macOS window routing.
