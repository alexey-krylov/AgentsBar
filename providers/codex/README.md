# Codex

Reads editor and terminal conversations from the same local Codex store. Each UUID appears once per configured store. The default store ID is `default`; its root comes from `CODEX_HOME` or `~/.codex`. Set explicit IDs once if you use multiple profiles. Bookmarks and tags use these IDs.

A complete entry for the top-level `providers` object in Agents Bar configuration looks like this:

```json
{
  "codex": {
    "working_ttl_seconds": 600,
    "stores": [
      {
        "id": "default",
        "root": "~/.codex",
        "editor_scheme": "vscodium",
        "codex_bin": "/opt/homebrew/bin/codex",
        "hook_dir": "~/Library/Caches/AgentsBar/codex-hooks/default"
      }
    ]
  }
}
```

`editor_scheme`, `codex_bin`, and `hook_dir` are optional. Leaving the editor scheme unset gives an editor session a Finder reveal action. For a locally verified setup, set the scheme to `vscode`, `vscode-insiders`, `vscodium`, or `cursor` to enable opening `openai.chatgpt/local/<thread-id>`. Set `editor_open_with` in the same store to `codex_sessions` to open the thread with the installed Codex Sessions extension and focus its session list. The default, `codex`, opens the standard Codex extension. A notification click or menu open first asks the editor to focus the workspace containing the session’s working directory, then opens the thread URL. If the directory or editor application cannot be located, the URL goes directly to the editor.

For a CLI session with a confirmed completed or interrupted turn, Agents Bar can launch `codex resume <thread-id>` in macOS Terminal with the original working directory and the configured `CODEX_HOME`. Set `codex_bin` when SwiftBar's PATH omits the binary. A rollout identifies the session's original client. Targeting a currently attached terminal window requires a separate terminal binding.

## History and state

The reader scans `sessions/` and `archived_sessions/`. It matches the UUID in a rollout filename to its own `session_meta`, filters service sessions, attaches spawned workers to their visible parent using `thread_spawn.parent_thread_id`, and joins current names from `session_index.jsonl`. The first user message and shortened UUID provide fallback titles. The source's version-dependent SQLite database can be absent. The adapter stores offsets, titles and parsed metadata in its own rebuildable cache. A large cold scan can take several ticks; processing resumes at saved offsets. Warm scans stat candidate files and consume new records. An unfinished JSONL record is retried after the next append.

When a rollout records a tool call and context usage, the submenu shows the reported context window and the tokens used. These values refer to the most recent model call.

A matching turn completion yields the completion time; an interruption yields idle without a completion. Activity during an open turn refreshes the working signal. After `working_ttl_seconds` of silence the status becomes unknown. A fork can embed an entire parent rollout after its own metadata. For ambiguous forks the state stays unknown until a separately attributed turn or the optional hook supplies evidence.

## Quotas

Statistics shows usage windows reported in `token_count.rate_limits` events. Each account-store and limit ID uses the latest report from its scanned rollouts, including separate limits for different model pools. The window length and reset time come from Codex. A cached sample expires at its reported reset, and updates arrive with subsequent Codex activity.

## Optional lifecycle hook

Install the observer only if you want supplemental live evidence. In the user's Codex hooks configuration, add a command to each of `UserPromptSubmit`, `Stop`, `Interrupt`, and `SessionEnd`. Use absolute paths for the script and destination. The destination must be the same directory as that store's `hook_dir`. For example, use this element in each event's hook list:

```json
{"type":"command","command":"'/absolute/path/to/AgentsBar/providers/codex/hook.py' '/absolute/path/to/codex-hooks/default'"}
```

The hook reads the event from stdin, atomically writes a small file per thread, and exits silently. Only its event, thread ID, optional turn ID, phase and timestamps are persisted. Events without a rollout path are ignored. A permission request can be auto-resolved, so this provider does not infer user waiting from a permission callback. [Codex hook reference](https://developers.openai.com/codex/hooks)
