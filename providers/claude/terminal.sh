#!/bin/bash
# Tab focus and AppleScript routines adapted from ClaudeAgentsBar.
# Copyright (c) 2026 Alexey Krylov. See UPSTREAM-LICENSE.
set -u
MODE="$1"
TERM_APP="$2"
PID="$3"
TMUX_NAME="$4"
CWD="$5"
SID="$6"
ROOT="$7"

# raise_tab <app> <tty>  — bring the tab owning <tty> to the front.
# Prints "ok" when a tab matched, "miss" otherwise. Arguments go through
# argv rather than string interpolation so a path can't break the script.
raise_tab() {
    local app="$1" tty_path="$2" result
    if [ "$app" = "iTerm" ]; then
        result=$(/usr/bin/osascript - "$tty_path" <<'APPLESCRIPT' 2>/dev/null
on run argv
    set target_tty to item 1 of argv
    tell application "iTerm"
        repeat with w in windows
            repeat with t in tabs of w
                repeat with s in sessions of t
                    if tty of s is target_tty then
                        select w
                        select t
                        select s
                        activate
                        return "ok"
                    end if
                end repeat
            end repeat
        end repeat
    end tell
    return "miss"
end run
APPLESCRIPT
        )
    else
        result=$(/usr/bin/osascript - "$tty_path" <<'APPLESCRIPT' 2>/dev/null
on run argv
    set target_tty to item 1 of argv
    tell application "Terminal"
        repeat with w in windows
            repeat with t in tabs of w
                if tty of t is target_tty then
                    set selected of t to true
                    set index of w to 1
                    activate
                    return "ok"
                end if
            end repeat
        end repeat
    end tell
    return "miss"
end run
APPLESCRIPT
        )
    fi
    [ "$result" = "ok" ]
}

# run_in_new_window <app> <shell-command>
run_in_new_window() {
    local app="$1" cmd="$2"
    if [ "$app" = "iTerm" ]; then
        /usr/bin/osascript - "$cmd" <<'APPLESCRIPT' >/dev/null
on run argv
    set the_cmd to item 1 of argv
    tell application "iTerm"
        activate
        set new_window to (create window with default profile)
        tell current session of new_window to write text the_cmd
    end tell
end run
APPLESCRIPT
    else
        /usr/bin/osascript - "$cmd" <<'APPLESCRIPT' >/dev/null
on run argv
    set the_cmd to item 1 of argv
    tell application "Terminal"
        activate
        do script the_cmd
    end tell
end run
APPLESCRIPT
    fi
}


if [ "$MODE" = "resume_terminal" ]; then
    CMD="$(printf 'env CLAUDE_CONFIG_DIR=%q claude --resume %q' "$ROOT" "$SID")"
    if [ -n "$CWD" ] && [ -d "$CWD" ]; then
        CMD="$(printf 'cd %q && %s' "$CWD" "$CMD")"
    fi
    run_in_new_window "$TERM_APP" "$CMD"
    exit $?
fi
# --- 1. the tab that owns the process ------------------------------------- #

opened=0
if [ -n "$PID" ]; then
    TTY=$(ps -o tty= -p "$PID" 2>/dev/null | tr -d '[:space:]')
    if [ -n "$TTY" ] && [ "$TTY" != "??" ]; then
        if raise_tab "$TERM_APP" "/dev/$TTY"; then
            opened=1
        fi
    fi
fi

# --- 2. tmux -------------------------------------------------------------- #

# Only plain session names are accepted: the value is interpolated into a
# shell command, and Claude Code itself only ever writes a bare name here.
if [ "$opened" -eq 0 ] && [ -n "$TMUX_NAME" ] &&
   printf '%s' "$TMUX_NAME" | grep -Eq '^[A-Za-z0-9_.-]+$'; then
    if run_in_new_window "$TERM_APP" "$(printf 'tmux attach -t %q' "$TMUX_NAME")"; then
        opened=1
    fi
fi

# --- 3. GNU screen -------------------------------------------------------- #

if [ "$opened" -eq 0 ] && [ -n "$PID" ]; then
    PPID_OF_SESSION=$(ps -o ppid= -p "$PID" 2>/dev/null | tr -d '[:space:]')
    if [ -n "$PPID_OF_SESSION" ]; then
        PARENT_CMD=$(ps -o comm= -p "$PPID_OF_SESSION" 2>/dev/null)
        case "$PARENT_CMD" in
            *SCREEN*|*screen*)
                run_in_new_window "$TERM_APP" \
                    "$(printf 'screen -r %q' "$PPID_OF_SESSION")"
                if [ "$?" -eq 0 ]; then opened=1; fi
                ;;
        esac
    fi
fi


[ "$opened" = 1 ]
