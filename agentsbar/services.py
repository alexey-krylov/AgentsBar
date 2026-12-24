"""Actions and periodic services behind the SwiftBar menu."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
import json
import os
import random
import shlex
import shutil
import signal
import subprocess
import tempfile
import time

from .runtime import actions, core, render, sidecars, usage_alerts, usage_monitor
from .i18n import t
from .notification_icons import notification_brand, sender_binary
from .protocol import ROOT, key_token, snapshot, timestamp


def claude_stores(config):
    source = config.get("providers", {}).get("claude", {})
    if source.get("enabled", True) is False:
        return []
    if os.environ.get("AGENTS_BAR_HOME") and "stores" not in source and not os.environ.get("CLAUDE_AGENTS_BAR_CONFIG"):
        return []
    stores = source.get("stores", [{"id": "default", "root": os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"}])
    return [s for s in stores if isinstance(s, dict) and isinstance(s.get("root"), str) and s["root"]
            and isinstance(s.get("id"), str)] if isinstance(stores, list) else []


def legacy_profile(config):
    # Only bridge the upstream account-wide helpers for the actual default Claude account.
    path = core.CLAUDE_ROOT
    return path.is_dir() and any(Path(s["root"]).expanduser() == path for s in claude_stores(config))


def pref_file(config, suffix):
    if not legacy_profile(config):
        return ""
    try:
        return (core.CLAUDE_ROOT / ("agent-state." + suffix)).read_text().strip()
    except (ValueError, OSError):
        return ""


def effective_options(config, prefs):
    def value(key, sidecar, default, choices):
        return next((choice for choice in (pref_file(config, sidecar), prefs.get(key), default)
                     if choice in choices), choices[0])
    grouping = value("grouping", "ide-groups.mode", config.get("ide_groups_mode", "inline"), ("inline", "submenu", "off", "flat"))
    multi = value("multi_workspace", "multi-workspace.mode", "on" if config.get("multi_workspace_mode", True) else "off", ("on", "off"))
    audio = value("audio", "notify-audio.mode", "on" if config.get("notify_audio", True) else "off", ("on", "off"))
    return {"grouping": "flat" if grouping == "off" else grouping,
            "multi_workspace": multi == "on", "audio": audio == "on",
            "awake": value("awake", "keep-awake.mode", config.get("keep_awake", "off"), ("off", "auto", "always"))}


def quiet(config, prefs, now):
    def deadline(name, suffix):
        try:
            if legacy_profile(config):
                return datetime.fromisoformat(pref_file(config, suffix))
            if name in prefs:
                seconds = int(prefs[name])
                return datetime.fromtimestamp(seconds) if seconds > 0 else None
            return datetime.fromisoformat(pref_file(config, suffix))
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    paused = deadline("quiet_until", "quiet-until")
    bypass = deadline("bypass_until", "quiet-bypass-until")
    return core.quiet_status(datetime.fromtimestamp(now), config.get("quiet_hours", "23:00-08:00"), paused, bypass)


def morning(now, spec):
    endpoints = core._parse_quiet_window(spec)
    dt = datetime.fromtimestamp(now)
    target = dt.replace(hour=endpoints[1].hour if endpoints else 9,
                        minute=endpoints[1].minute if endpoints else 0, second=0, microsecond=0)
    if target <= dt:
        target += timedelta(days=1)
    return int(target.timestamp())


def write_atomic(path, text):
    with tempfile.NamedTemporaryFile("w", dir=str(path.parent), encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def mirror(config, suffix, value):
    for store in claude_stores(config):
        root = Path(store["root"]).expanduser()
        if root.is_dir():
            path = root / ("agent-state." + suffix)
            if value:
                write_atomic(path, value + "\n")
            else:
                path.unlink(missing_ok=True)


def spawn(argv, stdin=subprocess.DEVNULL, **kwargs):
    return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=stdin, start_new_session=True, **kwargs)


def stats_today(providers, cache, config, now):
    since = int(datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    deadline = time.monotonic() + max(5, config.get("provider_timeout", 3.5))
    lines = []
    with ThreadPoolExecutor(max_workers=max(1, len(providers))) as pool:
        work = [(p, pool.submit(p.request, dict(op="scan", now=now, since=since, include_tokens=True), cache, deadline)) for p in providers.values()]
        for provider, result in work:
            try:
                data = result.result()
                rows = [snapshot(s, provider.id) for s in data["sessions"]]
                keys = {(s["key"]["store_id"], s["key"]["native_id"]) for s in rows
                        if (s.get("last_activity_at") or 0) >= since}
                lines.append(provider.name + " · " + t("stats.sessions", n=len(keys)) + (" (…)" if data.get("partial") else ""))
                counts = data.get("tokens")
                if isinstance(counts, dict) and all(type(counts.get(k)) is int and counts[k] >= 0 for k in ("prompt", "output")):
                    lines.append("  " + t("stats.token_io", total=counts["prompt"] + counts["output"],
                                          prompt=counts["prompt"], output=counts["output"]))
            except (OSError, ValueError, KeyError, TypeError) as error:
                lines.append(provider.name + " · " + str(error))
    if legacy_profile(config):
        lines += ["", "Claude Code", actions._format_stats_dialog(actions._collect_stats_today(now))]
    script = 'on run args\n display dialog (item 1 of args) with title (item 2 of args) buttons {"OK"} default button "OK"\nend run'
    spawn(["/usr/bin/osascript", "-e", script, "--", "\n".join(lines), t("stats.title").replace("Claude Code", "Agents Bar")])


def dispatch_extra(state, providers, config, cache, action, token, now):
    choices = {"grouping": ("flat", "inline", "submenu"), "awake": ("off", "auto", "always"),
               "multi_workspace": ("on", "off"), "audio": ("on", "off")}
    name, _, value = action.partition("-")
    if name in choices and value in choices[name]:
        sidecars = {"grouping": "ide-groups.mode", "awake": "keep-awake.mode",
                    "multi_workspace": "multi-workspace.mode", "audio": "notify-audio.mode"}
        mirror(config, sidecars[name], "off" if value == "flat" else value)
        state.set(name, value)
    elif action in ("pause-hour", "pause-tomorrow", "pause-resume", "bypass-start", "bypass-cancel"):
        bypass = action.startswith("bypass")
        deadline = 0
        if action == "pause-hour":
            deadline = now + 3600
        elif action == "pause-tomorrow":
            deadline = morning(now, config.get("quiet_hours", "23:00-08:00"))
        elif action == "bypass-start":
            prefs = dict(state.db.execute("SELECT name,value FROM preferences"))
            status = quiet(config, prefs, now)
            if status["kind"] == "scheduled_active":
                deadline = now + status["scheduled_remaining"]
        mirror(config, "quiet-bypass-until" if bypass else "quiet-until",
               datetime.fromtimestamp(deadline).isoformat(timespec="seconds") if deadline else "")
        state.set("bypass_until" if bypass else "quiet_until", deadline)
        if action == "pause-resume":
            state.set("quiet", 0)
    elif action == "config":
        path = Path(cache).parent / "config.json"
        if not path.exists():
            try:
                with path.open("x", encoding="utf-8") as f:
                    f.write("{}\n")
            except FileExistsError:
                pass
        subprocess.run(["/usr/bin/open", "-t", str(path)], check=True)
    elif action == "stats":
        stats_today(providers, cache, config, now)
    else:
        return False
    return True


def legacy_awake(config):
    if not legacy_profile(config):
        return False
    try:
        pid = int(core.KEEP_AWAKE_PID_PATH.read_text().strip())
        if pid <= 0:
            return False
        cmd = ["/bin/ps", "-p", str(pid), "-o", "command="]
        output = subprocess.run(cmd, capture_output=True, text=True, timeout=1, check=False)
        return output.returncode == 0 and output.stdout.strip() == "/usr/bin/caffeinate -i"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _keep_awake(state, mode, working, now):
    # A renewable finite assertion avoids leaving the Mac awake after SwiftBar quits.
    wanted = mode == "always" or (mode == "auto" and working)
    pid = int(state.get("awake_pid", 0))
    renew = int(state.get("awake_next", 0))
    if wanted and pid and now < renew:
        try:
            os.kill(pid, 0)
            return
        except OSError:
            pass
    if pid:
        cmd = ["/bin/ps", "-p", str(pid), "-o", "command="]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1, check=False)
        if result.stdout.strip() == "/usr/bin/caffeinate -i -t 30":
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        state.set("awake_pid", 0)
    if wanted:
        child = spawn(["/usr/bin/caffeinate", "-i", "-t", "30"])
        state.set("awake_pid", child.pid)
        state.set("awake_next", now + 20)


def channels(config, prefs, now):
    if prefs.get("quiet") == "1":
        return set()
    allowed = {"banner", "sound", "voice"}
    if not effective_options(config, prefs)["audio"]:
        allowed -= {"sound", "voice"}
    if quiet(config, prefs, now)["kind"] in ("scheduled_active", "paused", "paused_and_scheduled_active"):
        allowed -= set(config.get("quiet_hours_silences", ("sound", "voice")))
    return allowed


def claude_notification(state, row, kind, config, prefs):
    from providers.claude.compatibility import helper_environment

    store = next((store for store in claude_stores(config)
                  if store.get("id") == row["key"]["store_id"]), None)
    if not store or not row.get("transcript_path"):
        return False
    effective = effective_options(config, prefs)
    settings = {**config, **store}
    settings.update(notify_audio=effective["audio"], multi_workspace_mode=effective["multi_workspace"])
    env = helper_environment(settings, state.directory / "cache" / "claude")
    script = str(ROOT / "providers/claude/hooks" / ("notify-" + kind + ".sh"))
    native, cwd = row["key"]["native_id"], row.get("cwd") or ""
    if kind == "stop":
        data = json.dumps(dict(session_id=native, transcript_path=row["transcript_path"], cwd=cwd))
        with tempfile.TemporaryFile() as input_file:
            input_file.write(data.encode())
            input_file.seek(0)
            spawn(["/bin/bash", script], stdin=input_file, env=env)
    else:
        spawn(["/bin/bash", script, native, cwd], env=env)
    return True


def uses_turn_end(config, key):
    source = config.get("providers", {}).get("hooch", {})
    enabled = source.get("turn_end_stores", [])
    return (key["provider_id"] == "hooch" and isinstance(enabled, list)
            and key["store_id"] in enabled and source.get("enabled", True) is not False)


def hooch_turn_end(state, config, store_id, payload, now):
    from providers.hooch.hooch import lookup, stores

    if payload["event"] != "TurnEnd":
        raise ValueError("Expected Hooch TurnEnd")
    key = dict(provider_id="hooch", store_id=store_id, native_id=payload["sessionId"])
    token = key_token(key)
    if not uses_turn_end(config, key):
        return
    _, client, _ = stores({"config": config["providers"]["hooch"]})[store_id]
    duration = payload["durationMs"]
    if type(duration) is not int or duration < 0 or not isinstance(payload["lastLine"], str):
        raise ValueError("Invalid Hooch turn details")
    cached = state.snapshot(token) or {}
    worker = payload.get("isWorker")
    if worker is None:
        # Older Hooch versions omit delegation. A short job can end before the first scan.
        worker = cached.get("is_worker")
        if worker is None:
            request = dict(config=config["providers"]["hooch"], now=now, since=now, op="lookup")
            match, = lookup(dict(request, keys=[key]))["results"]
            worker = match.get("session", {}).get("is_worker", False)
    row = dict(key=key, client=client, is_worker=worker is True,
               has_queued_turn=payload.get("hasQueuedTurn") is True, title=payload.get("sessionTitle") or cached.get("title"),
               cwd=payload.get("cwd"), actions=cached.get("actions", []),
               reply_tail=payload["lastLine"], turn_duration_sec=duration / 1000)
    prefs = dict(state.db.execute("SELECT name,value FROM preferences"))
    notification(state, token, row, "stop", config, prefs, now)


def notification_details(row, config):
    marker = config.get("notify_summary_marker", "-- ")
    reply = row.get("reply_tail")
    duration = row.get("turn_duration_sec")
    if row["key"]["provider_id"] == "hooch" and row.get("transcript_path"):
        # Hooch stores a single transcript. Read it only for a notification.
        try:
            data = json.loads(Path(row["transcript_path"]).read_bytes())
            if data.get("sessionId") != row["key"]["native_id"]:
                return "", "", None
            for message in reversed(data["messages"]):
                if message.get("kind") == "user":
                    if row.get("completed_at") is not None and message.get("createdAt"):
                        duration = row["completed_at"] - timestamp(message["createdAt"])
                    break
                if reply is None and message.get("kind") == "assistant":
                    texts = [b["text"] for b in message.get("blocks", [])
                             if b.get("type") == "text" and not b.get("parentCallId")
                             and isinstance(b.get("text"), str) and b["text"].strip()]
                    reply = texts[-1] if texts else ""
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
    fields = None
    if isinstance(reply, str) and reply.strip() and isinstance(marker, str) and marker:
        fields = sidecars._parse_marker_line(reply.rstrip().splitlines()[-1], marker)
    name, summary = fields or ("", "")
    return name, summary, duration


def notification(state, token, row, kind, config, prefs, now):
    if kind in ("stop", "wait") and config.get("notify_on_" + kind, True) is False:
        return
    permitted = channels(config, prefs, now)
    if row["key"]["provider_id"] == "hooch" and kind in ("stop", "idle"):
        options = config.get("providers", {}).get("hooch", {})
        if ((row.get("is_worker") and not options.get("speak_workers", False)) or
                (row.get("has_queued_turn") and not options.get("speak_queued_turns", False))):
            permitted.discard("voice")
    if not permitted:
        return
    if row["key"]["provider_id"] == "claude" and claude_notification(state, row, kind, config, prefs):
        return
    phrase_key = {"stop": "notify_phrases", "wait": "notify_wait_phrases", "idle": "notify_idle_phrases"}[kind]
    configured = config.get(phrase_key)
    phrases = [p for p in configured if isinstance(p, str) and p.strip()] if isinstance(configured, list) else []
    text = random.choice(phrases) if phrases else t("agents.notify_" + kind)
    title = str(row.get("title") or row["key"]["native_id"])
    name, summary, duration = notification_details(row, config)
    threshold = config.get("notify_threshold_sec", 30)
    if kind == "stop" and type(duration) in (float, int) and type(threshold) is int and 0 <= duration < threshold:
        return
    if kind == "stop":
        heading, body = title, summary or text
    else:
        heading = ("❓ " if kind == "wait" else "⚠️ ") + text
        body = " — ".join(part for part in (title, summary) if part)

    if "banner" in permitted:
        notifier = shutil.which("terminal-notifier") or next((p for p in (
            "/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier") if os.access(p, os.X_OK)), None)
        source, icon = notification_brand(row["key"]["provider_id"], config, row.get("client"))
        sender = sender_binary(row["key"]["provider_id"])
        if os.access(sender, os.X_OK):
            notifier = str(sender)
            icon = None
        project = render.banner_subtitle(row.get("cwd") or "")
        subtitle = " · ".join(part for part in (source, project) if part)
        if notifier:
            args = [notifier, "-title", heading, "-message", body, "-group", "AgentsBar-" + token]
            if icon:
                args.extend(["-contentImage", str(icon)])
            if subtitle:
                args.extend(["-subtitle", subtitle])
            action = next((a for a in ("open", "raise_terminal", "resume_terminal", "reveal_file", "reveal_folder")
                           if a in row.get("actions", [])), None)
            if action:
                args += ["-execute", shlex.join([str(ROOT / "agents-bar.5s.py"), "act", "provider-" + action, token])]
            spawn(args)
        else:
            script = 'on run args\n display notification (item 3 of args) with title (item 1 of args) subtitle (item 2 of args)\nend run'
            spawn(["/usr/bin/osascript", "-e", script, "--", heading, subtitle, body])
    sound = config.get("notify_sound_" + kind, {"stop": "Hero", "wait": "Funk", "idle": "Submarine"}[kind])
    if "sound" in permitted and isinstance(sound, str) and sound and sound != "off":
        path = Path(sound).expanduser()
        if not path.is_absolute() and "/" not in sound:
            path = Path("/System/Library/Sounds") / (sound + ".aiff")
        if path.is_absolute() and path.is_file():
            spawn(["/usr/bin/afplay", str(path)])
    voice = config.get("notify_voice")
    if "voice" in permitted and voice != "off":
        from providers.claude.compatibility import helper_environment

        pieces = (text, summary) if kind == "stop" else (text, name, summary)
        message = ". [[slnc 100]] ".join(part for part in pieces if part)
        lock_root = core.CLAUDE_ROOT if legacy_profile(config) else state.directory
        env = helper_environment(dict(config, root=str(lock_root)), state.directory / "cache" / "speech")
        spawn(["/bin/bash", str(ROOT / "bin/speak-notification.sh"),
               voice if isinstance(voice, str) else "", message], env=env)


def _claim_reminder(row, waiting, event, level, config):
    # The old SwiftBar plugin may still be enabled. Both panels use its lock and episode counter.
    key = row["key"]
    if key["provider_id"] != "claude" or not any(
            store["id"] == key["store_id"] and Path(store["root"]).expanduser() == core.CLAUDE_ROOT
            for store in claude_stores(config)):
        return True
    path = core.BLOCKED_REMINDERS_PATH if waiting else core.IDLE_REMINDERS_PATH
    lock = sidecars._blocked_reminders_lock if waiting else sidecars._idle_reminders_lock
    with lock():
        entries = sidecars._read_reminders(path)
        previous = entries.get(key["native_id"])
        if previous and previous[0] == event and previous[1] >= level:
            return False
        entries[key["native_id"]] = (int(event), level)
        sidecars._write_reminders_locked(path, entries, "Agents Bar reminders")
    return True


def _events(state, items, config, now, prefs):
    prior_tick = int(state.get("notification_tick", 0))
    # Keep one live episode per token. Replacing the episode resets its reminder schedule.
    seen = set()
    for rank, token, row, mark in items:
        name = "episode." + token
        if row.get("unavailable"):
            seen.add(name)
            continue
        old = json.loads(state.get(name, "{}"))
        waiting = row.get("phase") == "waiting" and row.get("event_kind") != "Notification"
        if waiting:
            phase = "wait"
            event = row.get("state_since") or (old.get("event") if old.get("phase") == "wait" else row.get("last_activity_at"))
        elif rank == 1 and row.get("completed_at") is not None:
            phase, event = "stop", row["completed_at"]
        else:
            continue
        if not isinstance(event, (float, int)) or event <= 0 or event > now + 1:
            continue
        seen.add(name)
        same = (old.get("event"), old.get("phase")) == (event, phase)
        if not same:
            old = dict(event=event, phase=phase, fired=0)
        recent = prior_tick > 0 and event >= max(prior_tick - 1, now - 30)
        announce = not same and recent and row.get("notification_owner") != "legacy"
        if announce and not (phase == "stop" and uses_turn_end(config, row["key"])):
            notification(state, token, row, phase, config, prefs, now)
        interval = (config.get("waiting_reminder_sec", config.get("notify_blocked_interval_sec", 600)) if waiting
                    else config.get("idle_reminder_sec", config.get("notify_idle_interval_sec", 1800)))
        level = int((now - event) // interval).bit_length() if interval and now >= event else 0
        if level > old["fired"]:
            # Even after a long sleep the owner receives only the newest nudge.
            if prior_tick and not announce and _claim_reminder(row, waiting, event, level, config):
                notification(state, token, row, "wait" if waiting else "idle", config, prefs, now)
            old["fired"] = level
        value = json.dumps(old, separators=(",", ":"))
        if state.get(name) != value:
            state.set(name, value)
    for (name,) in state.db.execute("SELECT name FROM preferences WHERE name LIKE 'episode.%'").fetchall():
        if name not in seen:
            state.db.execute("DELETE FROM preferences WHERE name=?", (name,))
    state.set("notification_tick", now)


def reconcile(state, items, config, now, prefs):
    mode = effective_options(config, prefs)["awake"]
    working = any(row.get("phase") == "working" and not row.get("unavailable") for _, _, row, _ in items)
    if (mode == "always" or (mode == "auto" and working)) and legacy_awake(config):
        mode = "off"  # The other panel owns its assertion; release only our own finite lease.
    _keep_awake(state, mode, working, now)
    _events(state, items, config, now, prefs)
    if legacy_profile(config) and config.get("usage_monitor", "on") != "off":
        usage_alerts.reconcile(now)
        marker = usage_monitor._read_fetch_ts()
        if now - marker < core.CONFIG.usage_fetch_interval_sec:
            if state.get("usage_due"):
                state.set("usage_due", "")
            return
        # Give a concurrently enabled older plugin two normal ticks to reserve this
        # fetch itself. Its unchanged writer has no shared cross-version claim lock.
        due = int(state.get("usage_due") or 0)
        if not due:
            state.set("usage_due", now)
        elif now >= due + 10:
            usage_monitor.reconcile(now)  # recheck the shared reservation immediately before spawning
            state.set("usage_due", "")
