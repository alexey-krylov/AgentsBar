# Hooch Code provider

The default stores are the VS Code and VSCodium extension storage directories on macOS. Each store root contains `v2/ws/`. To watch a custom editor profile, set the following fields in the provider configuration.

```json
{
  "stores": [
    {
      "id": "work",
      "root": "~/Library/Application Support/Code/User/globalStorage/hooch-code.hooch-code",
      "client": "vscode"
    }
  ]
}
```

Keep the store ID when moving a profile. Hooch keeps its own session ID when a chat moves between workspace sections. The provider reads `meta.json` in all sections, including chats and sessions without a workspace. A cache of header files is invalidated by file identity, modification time and size. After a successful run the reader checks the final assistant message in the transcript and caches its turn ID and completion time. Hooch stays the source of a conversation started through an external agent. The executor and selected model come from the session header when available.

**Released Hooch builds through 5.21.0** support browsing and revealing the session directory. With no live window snapshot, a run start with a cleared outcome shows working immediately. After 30 minutes without activity, an abandoned start becomes unknown. A completed outcome and a finished assistant reply together establish completion at the last message update, including turns that start and finish between polls.

**Matching Hooch integration.** Each editor window atomically replaces `agents-bar/v1/windows/<window-id>.json` under its own store root every 15 seconds and whenever the phase changes. A lease expires after 35 seconds. All timestamps are Unix seconds. A null phase advertises a session reachable through that window. A window that observes a turn publishes the phase, turn ID, and time of transition. Successful completion has a separate stable timestamp. Sample lease:

```json
{
  "version": 1,
  "window_id": "window-a",
  "observed_at": 1800000000,
  "expires_at": 1800000035,
  "open_uri": "vscode://hooch-code.hooch-code/session/window-a?windowId=2",
  "sessions": [
    {"id": "example", "turn_id": "turn-a", "phase": "waiting", "event_at": 1799999980, "completed_at": null}
  ]
}
```

The direct open action requires an unexpired callback for the configured editor with its window token. Agents Bar verifies the lease again on click, preserves the editor's routing parameters and appends the Hooch session ID. The editor verifies its own window token and ownership of the session before opening a tab. Finder remains available without an active editor window.

## Completion notifications from Hooch Code 1.7.9 or later

In the editor's user settings, add this entry to `hooch.hooks`. Use the absolute path from `command -v agents-bar` or the checkout's `bin/agents-bar`. Keep other hooks and register this command only once, under `TurnEnd`.

```json
"hooch.hooks": {
  "TurnEnd": [{"command": "/opt/homebrew/bin/agents-bar hooch-turn-end vscodium-default"}]
}
```

In Agents Bar's config.json, add `"turn_end_stores": ["vscodium-default"]` inside `providers.hooch`. Use the same store ID in both places (VS Code defaults to `vscode-default`). Each successful turn, including queued turns, now goes through the usual notification channels, quiet hours and duration threshold. The hook uses lastLine for spoken summaries. The menu still tracks status, waiting and unread reminders from snapshots. Completion polling stays on for other stores.

Remove the store ID to restore polling. Remove the editor hook before uninstalling Agents Bar.

## Worker sessions

Choose Tools → Grouping to display delegated sessions. Submenu mode keeps a family on one row inside its workspace group. Hover to open the parent and its workers. The badge ↳2/5 means two out of five workers are active, ❓ marks requests and ⚠ marks failures. Inline mode draws the tree below the parent. Flat mode lists each session independently. A request for input brings the whole family to the top. Each row opens its own conversation. Workers with no visible parent remain accessible. The menu bar shows active workers separately with ↳. In-process tools remain part of the original session.

These optional booleans go inside `providers.hooch` in config.json. The example shows the defaults.

```json
{
  "speak_workers": false,
  "speak_queued_turns": false,
  "collapse_finished": false,
  "separate_worker_count": true
}
```

- `speak_workers` enables speech on worker completion and idle reminders. Requests for input, banners and sounds keep their usual settings.
- `speak_queued_turns` enables speech when an unpaused message is waiting. Detecting these replies requires the TurnEnd hook above and Hooch Code 1.11.1 or later. Older hooks can still identify workers from session metadata.
- `collapse_finished` in inline mode moves the children of an inactive family into the parent's submenu.
- Turn off `separate_worker_count` to count workers with other sessions.
