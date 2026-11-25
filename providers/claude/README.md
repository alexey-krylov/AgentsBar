# Claude Code provider

The provider joins recent interactive transcripts under `projects/*/*.jsonl` with events in `agent-state.tsv` and `agent-state.subagents.tsv`. A transcript touched only by reopening an IDE tab stays out of the live list. The provider reads the installed Claude Agents Bar formats directly and uses a private SQLite cache under the Agents Bar cache directory. The cache can be rebuilt from the source files.

## Enable live state

If Claude Agents Bar already records state events, enable the provider in Agents Bar. It reads those same files. The existing Claude Agents Bar hooks continue to own their audio and banners.

For a standalone install, run the bundled helper from the Agents Bar directory. It registers a recorder under the current installation path and creates a timestamped backup of an existing settings file before changing it.

```sh
/usr/bin/python3 providers/claude/setup_hook.py
```

The helper checks each event separately and reuses the corresponding legacy registration when available in the default store. The new hook writes state only. A session enters the live list on its next prompt, tool, permission, or completion event. It never needs the historical transcripts to be replayed.

Setup also registers a status line command to collect the context window for each session. If you already have a custom status line command, it receives the original input and produces the visible output. With no previous command the recorder is silent. Claude Code can change its default footer hints when a custom status line is configured. To enable or remove just the context recorder in an existing install:

```sh
/usr/bin/python3 providers/claude/setup_hook.py --statusline-only
/usr/bin/python3 providers/claude/setup_hook.py --statusline-only --remove
```

To send native notifications immediately on Stop and permission requests, install the optional hooks for the same store.

```sh
/usr/bin/python3 providers/claude/setup_hook.py --notifications
```

The helper detects existing Claude Agents Bar notification commands separately for each event. It keeps the existing sender when present. The bundled notifier also checks ownership when it runs, including when Claude Agents Bar is installed later. It uses the same chime, voice, banner, marker, quiet-hour, and permission-grace settings as the original panel. Ordinary session recording works independently. Agents Bar learns which events already have a native sender from the active Claude settings file.

To remove this installation's recorder and notification commands, run the following command from the same Agents Bar installation. Pass the same `--root` on installation and removal for a custom store. Run removal before moving or deleting this installation.

```sh
/usr/bin/python3 providers/claude/setup_hook.py --remove
```

Removal matches the exact command containing this provider's absolute `hook.py` or `notify.py` path and the selected store root. It preserves other hooks, including Claude Agents Bar's `agent-state.sh`, and leaves the stored TSV files intact.

## Configuration

With no store configured, the provider uses store ID `default` and the directory named by `CLAUDE_CONFIG_DIR`, falling back to `~/.claude`. Explicit stores use stable IDs. Run the hook helper with `--root` for each custom store that needs recording. The provider reads the original flat Claude Agents Bar preferences when available. Put a shared override under `providers.claude` or override it in a particular store.

```json
{
  "providers": {
    "claude": {
      "stores": [
        {
          "id": "default",
          "root": "~/.claude",
          "editor_scheme": "vscode",
          "terminal_app": "auto",
          "use_session_titles_for_menubar": false,
          "notify_summary_marker": "-- ",
          "watchdog_seconds": 90,
          "multi_workspace": false
        }
      ]
    }
  }
}
```

| Setting | Behavior |
|---|---|
| `editor_scheme` | Selects the installed editor handling this store's Claude session URI. Accepts `vscode`, `vscode-insiders`, `vscodium`, `cursor`, `windsurf`, and `positron`. An unsupported scheme leaves the Finder actions available. |
| `editor_state_db` | Optional path to the editor profile's `state.vscdb`. Used read-only for sidebar groups and archive flags. For the default store, the provider checks the selected editor first, then the other supported editor installations. Supply the database explicitly for other profiles. |
| `terminal_app` | `Terminal`, `iTerm`, or `auto` (iTerm if installed, otherwise Terminal). |
| `use_session_titles_for_menubar` | Gives a named assistant response marker precedence over a manual rename, the generated title, and the user prompt. |
| `notify_summary_marker` | Marker prefix for the optional title. With the default, `*-- Topic - Summary*` supplies the title `Topic`. |
| `watchdog_seconds` | Maximum age of a working heartbeat before the provider checks for a pending tool. A pending tool can extend the working state to 30 minutes. |
| `multi_workspace` | Before sending the session URI, asks the chosen editor to open an anchor file or the recorded working directory. Window routing still depends on the editor. |

## Limits and actions

Each row provides the repository name and path, current branch, worktree flag, model, active subagent count, state transition time and duration. When Claude Code invokes its status line, Agents Bar records the session's window size, current input usage and remaining percentage under `<store>/agents-bar-context/`. The submenu shows the reported remaining percentage and the row warns at the configured percentage **used**. For sessions without a matching current reading, including clients that do not invoke the status line, the provider uses transcript input and cache counts with the store's `context_window_tokens` setting (default 1,000,000). A separate submenu row shows the most recent tool and its significant argument.

The editor name in the submenu identifies the configured application for opening an editor session. Claude transcripts distinguish their editor integration from the terminal but may omit the editor distribution.

Clicks on the original Claude notification banners update the matching row in Agents Bar. Opening a session, marking it as read, and bulk acknowledgement in Agents Bar also update the selected Claude store so the two panels agree about read status.

**Remind** speaks the last marked summary on click, using the configured voice. With `remind_recap_after_min` set, a sufficiently old session also speaks its opening summary first. A session without a summary speaks a localized hint. Setting `notify_summary_marker` to null or an empty string disables this action.

**Delete…** opens the original localized macOS confirmation with the session title and transcript and artifact paths. Cancel is the default. Confirmation removes the selected store's transcript, adjacent tool artifacts and the state's matching index and bookmark entries. A modified or replaced transcript requires a new confirmation.

A genuine Stop marks completion. Live children keep the parent working. A stale working heartbeat becomes unknown. Rows with a headless entry point are excluded. Missing entry-point metadata in older transcripts uses the editor fallback. An old bookmark can still be resolved after its hook row or visibility window expires.

A terminal session with a live registered process offers **Raise terminal**. This tries the process's tab in Terminal or iTerm, then a registered tmux session or a GNU screen parent. A completed session without a live process can **Resume in terminal** in its recorded working directory. Raising a live session never starts another Claude writer against the same transcript. Terminal control may require macOS Automation permission. Finder actions remain available when neither terminal action can be verified.

Subscription usage comes from a locally available `agent-state.usage`. Each unexpired window appears in Stats. Cold indexing of large transcripts proceeds across multiple ticks. Incomplete trailing JSONL records are read when the writer appends their newline.

Agents Bar incorporates translations, menu and usage helpers, notification scripts and terminal integrations adapted from ClaudeAgentsBar revision `9a000498f89e9ac8df0f0c162dccbc19718edbdb`. The original MIT license accompanies the adapted code. [Upstream project](https://github.com/alexey-krylov/ClaudeAgentsBar) · [License](UPSTREAM-LICENSE)
