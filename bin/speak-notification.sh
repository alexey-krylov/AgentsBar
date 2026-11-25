#!/bin/bash
# Use the same chime lead, speech lock and expiry as native Claude notifications.
source "$(dirname "$0")/../providers/claude/hooks/_notify-common.sh"
VOICE="$1"
SUPPRESS_VOICE=false
SUPPRESS_SOUND=true
SUPPRESS_BANNER=true
_emit_notification "" "" "$2" "" "" ""
