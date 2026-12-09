from datetime import datetime
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from agentsbar import footer, services
from agentsbar.runtime import core, sidecars
from agentsbar.protocol import key_token
from agentsbar.state import State


class ServiceTests(unittest.TestCase):
    def test_custom_phrases_reach_generic_voice(self):
        row = {"key": {"provider_id": "kimi", "native_id": "example"}, "title": "Review", "reply_tail": "*-- Review - Fixed the parser*"}
        config = {"notify_phrases": ["Done"], "notify_wait_phrases": ["Help"], "notify_idle_phrases": ["Reminder"]}
        with patch.object(services, "channels", return_value={"voice"}), patch.object(services, "spawn") as spawn:
            for kind, phrase in (("stop", "Done"), ("wait", "Help"), ("idle", "Reminder")):
                services.notification(self.state, "token", row, kind, config, {}, 0)
                self.assertEqual(spawn.call_args.args[0][-1], phrase + ". [[slnc 100]] " + ("Fixed the parser" if kind == "stop" else "Review. [[slnc 100]] Fixed the parser"))

    def test_short_turn_quiet_stop_and_independent_idle_banner(self):
        row = self.item("idle", turn_duration_sec=4, reply_tail="*-- Editor - Done*")[2]
        with patch.object(services, "channels", return_value={"banner"}), patch.object(
                services.shutil, "which", return_value="/test/notifier"), patch.object(services, "spawn") as send:
            services.notification(self.state, "key", row, "stop", {}, {}, self.now)
            send.assert_not_called()
            services.notification(self.state, "key", row, "stop", {"notify_threshold_sec": 4}, {}, self.now)
            args = send.call_args.args[0]
            self.assertEqual(args[args.index("-message") + 1], "Done")
            services.notification(self.state, "key", row, "idle",
                                  {"notify_on_stop": False, "notify_idle_phrases": ["Check"]}, {}, self.now)
            args = send.call_args.args[0]
            self.assertEqual(args[args.index("-title") + 1], "⚠️ Check")
            self.assertEqual(args[args.index("-message") + 1], row["title"] + " — Done")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.cache = self.base / "cache"
        self.store = self.base / "claude"
        self.store.mkdir()
        self.config = {"providers": {"claude": {"stores": [{"id":"custom","root":str(self.store)}]}},
                       "quiet_hours": "23:00-08:00", "idle_reminder_sec": 10, "waiting_reminder_sec": 10}
        self.now = int(datetime(2026, 2, 5, 12, 30).timestamp())
        self.state = State(self.base)
        self.addCleanup(self.state.db.close)
        self.configured_lang = patch.object(core, "_LANG_CACHE", "en")
        self.configured_lang.start()
        self.addCleanup(self.configured_lang.stop)

    def prefs(self):
        return dict(self.state.db.execute("SELECT name,value FROM preferences"))

    def click(self, action, now=None):
        return services.dispatch_extra(self.state, {}, self.config, self.cache, action, "", now or self.now)

    def item(self, state="waiting", owner="codex", **kwargs):
        key = {"provider_id": owner, "store_id":"custom", "native_id":"one"}
        row = dict(key=key, phase=state, title='Build "\\ |; project', last_activity_at=self.now,
                   actions=["open"])
        row.update(kwargs)
        return (1 if state == "idle" else 0, key_token(key), row, {})

    def test_tools_order_and_checked_actions(self):
        lines = footer.footer_lines([], self.config, self.now, {}, {}, [])
        output = "\n".join(lines)
        self.assertTrue(lines[0].startswith("Tools | sfimage=wrench.adjustable.fill"))
        self.assertLess(output.index("Acknowledge all"), output.index("Notifications"))
        self.assertLess(output.index("Notifications"), output.index("Keep awake"))
        self.assertLess(output.index("Grouping"), output.index("Configuration"))
        self.assertIn("Stats | sfimage=chart.bar.fill", lines)
        for action in ["ack-all", "hide-all", "multi_workspace-off", "audio-on", "awake-auto", "config", "stats", "pause-hour"]:
            self.assertIn("param2="+action, output)
        self.assertNotIn("param2=bypass-start", output)
        for action, pref, expected in (("audio-off", "audio", False), ("multi_workspace-off","multi_workspace",False),
                                       ("grouping-submenu","grouping","submenu"),("awake-auto","awake","auto")):
            self.assertTrue(self.click(action))
            self.assertEqual(expected, services.effective_options(self.config,self.prefs())[pref])
        self.assertEqual("off",(self.store/"agent-state.notify-audio.mode").read_text().strip())
        self.assertFalse(self.click("audio-unsupported"))

    def test_quota_bars_include_source_scope_and_duration(self):
        info = {"Codex": [dict(store_id="default", limit_id="codex", label="primary", window_minutes=300,
                               used_percent=47, observed_at=self.now-1, resets_at=self.now+3600),
                          dict(store_id="other", limit_id="fast", label="secondary", window_minutes=10080,
                               used_percent=12, observed_at=self.now-1, resets_at=self.now+86400)]}
        lines = footer.footer_lines([], self.config, self.now, {}, info, [])
        for label in ("Codex · 5h", "Codex · other · fast · 7d"):
            line = next(line for line in lines if label in line)
            self.assertIn("▓", line)
            self.assertIn("ansi=true", line)
            self.assertNotIn("tooltip=", line)
            self.assertNotIn("length=", line)
        self.assertTrue(all("refresh=false" in line for line in lines if "param2=stats " in line or "param2=config " in line))

    def test_overnight_quiet_pause_bypass_precedence_and_expiry(self):
        night = int(datetime(2026, 2, 5, 23, 30).timestamp())
        morning = int(datetime(2026, 2, 6, 8).timestamp())
        self.assertEqual({"banner"},services.channels(self.config, {}, night))
        self.click("bypass-start", night)
        self.assertEqual({"banner", "voice", "sound"},services.channels(self.config,self.prefs(),night))
        self.assertEqual(str(morning),self.prefs()["bypass_until"])
        self.click("pause-hour",night)
        self.assertEqual("paused_and_scheduled_active",services.quiet(self.config,self.prefs(),night)["kind"])
        self.click("pause-resume",night)
        self.click("bypass-cancel",night)
        self.assertFalse((self.store/"agent-state.quiet-bypass-until").exists())
        self.assertFalse((self.store/"agent-state.quiet-until").exists())
        self.click("pause-tomorrow", night)
        self.assertEqual(str(morning),self.prefs()["quiet_until"])
        self.assertEqual("scheduled_inactive", services.quiet(self.config,self.prefs(),morning)["kind"])

    @patch("agentsbar.services.notification")
    def test_notifications_fire_once_and_short_terminals_age_out(self, notify):
        def tick(items, now):
            services._events(self.state, items, self.config, now, self.prefs())
        tick([],self.now - 1)
        row = self.item(state_since=self.now)
        tick([row], self.now)
        tick([row], self.now + 5)
        self.assertEqual(["wait"], [c.args[3] for c in notify.call_args_list])
        tick([row], self.now + 12)
        tick([row], self.now + 35)
        tick([row], self.now + 38)
        self.assertEqual(3, notify.call_count)
        tick([self.item("unknown", unavailable="timeout")], self.now + 40)
        tick([row], self.now + 45)
        self.assertEqual(4, notify.call_count)
        other = self.item("idle", completed_at=self.now+46)
        tick([other], self.now + 46)
        tick([other], self.now + 46)
        self.assertEqual(["wait"]*4 + ["stop"], [c.args[3] for c in notify.call_args_list])
        tick([(2, other[1], other[2], {})], self.now + 70)
        self.assertEqual(5,notify.call_count)

    @patch("agentsbar.services.notification")
    def test_deduplicates_native_notifications_and_shared_timer(self, notify):
        services._events(self.state, [], self.config, self.now - 1, {})
        row = self.item(owner="claude", state_since=self.now, notification_owner="legacy")
        services._events(self.state, [row], self.config, self.now, {})
        notify.assert_not_called()
        with patch.object(services, "_claim_reminder", return_value=False):
            services._events(self.state, [row], self.config, self.now + 30, {})
        notify.assert_not_called()
        with patch.object(services, "_claim_reminder", return_value=True):
            services._events(self.state, [row], self.config, self.now + 45, {})
        self.assertEqual(1,notify.call_count)

    @patch("agentsbar.services.spawn")
    def test_quiet_channels_and_banner_click(self, spawn):
        with patch.object(services, "sender_binary", return_value=self.base / "missing"), patch(
                "agentsbar.services.shutil.which", return_value="/usr/local/bin/terminal-notifier"), patch.object(
                services, "notification_brand", return_value=("Codex", Path("/icons/codex.png"))):
            row = self.item()
            services.notification(self.state,row[1],row[2],"wait",self.config, {"audio":"off"},self.now)
            self.assertEqual(1,spawn.call_count)
            argv = spawn.call_args.args[0]
            self.assertIn("-execute",argv)
            self.assertEqual(argv[argv.index("-contentImage") + 1], "/icons/codex.png")
            self.assertIn("Codex", argv[argv.index("-subtitle") + 1])
            self.assertIn(row[2]["title"],argv)
            self.assertNotIn(row[2]["title"],argv[-1])
            spawn.reset_mock()
            services.notification(self.state,row[1],row[2],"wait",self.config, {"quiet":"1"},self.now)
            spawn.assert_not_called()

    @patch("agentsbar.services.spawn")
    def test_caffeinate_excludes_waits_and_releases_owned_lease(self, spawn):
        spawn.return_value.pid = 12345
        services.reconcile(self.state,[self.item()],self.config,self.now,{"awake":"auto"})
        spawn.assert_not_called()
        services.reconcile(self.state,[self.item("working")],self.config,self.now,{"awake":"auto"})
        self.assertEqual(["/usr/bin/caffeinate","-i","-t","30"],spawn.call_args.args[0])
        owned = subprocess.CompletedProcess([],0,"/usr/bin/caffeinate -i -t 30\n","")
        with patch("agentsbar.services.subprocess.run",return_value=owned), patch("agentsbar.services.os.kill") as kill:
            services.reconcile(self.state,[self.item("unknown", unavailable="timed out")],self.config,self.now+1,{"awake":"auto"})
            kill.assert_called_once_with(12345,services.signal.SIGTERM)

    @patch("agentsbar.services.spawn")
    def test_respects_only_a_verified_legacy_caffeinate(self, spawn):
        pidfile = self.store / "agent-state.caffeinate"
        pidfile.write_text("4321")
        with patch.object(core, "CLAUDE_ROOT", self.store), patch.object(core, "KEEP_AWAKE_PID_PATH", pidfile):
            for cmd, expected in (("/usr/bin/caffeinate -i", True), ("/usr/bin/caffeinate -i -t 30", False),
                                  ("/some/fakecaffeinate -i", False)):
                output = subprocess.CompletedProcess([], 0, cmd + "\n", "")
                with patch("agentsbar.services.subprocess.run", return_value=output):
                    self.assertEqual(expected, services.legacy_awake(self.config))
            with patch("agentsbar.services.legacy_awake", return_value=True), patch("agentsbar.services.os.kill") as kill:
                services.reconcile(self.state, [], dict(self.config, usage_monitor="off"), self.now, {"awake":"always"})
                spawn.assert_not_called()
                kill.assert_not_called()

    def test_older_panel_can_resume_quiet_and_change_toggle(self):
        with patch.object(core, "CLAUDE_ROOT", self.store):
            self.click("pause-hour")
            self.click("audio-off")
            (self.store / "agent-state.quiet-until").unlink()
            (self.store / "agent-state.notify-audio.mode").write_text("on\n")
            self.assertEqual("scheduled_inactive", services.quiet(self.config,self.prefs(), self.now)["kind"])
            self.assertTrue(services.effective_options(self.config,self.prefs())["audio"])

    def test_legacy_timer_claim_preserves_existing_episodes(self):
        file = self.store / "agent-state.idle-reminders"
        file.write_text("another\t250\t3\none\t500\t2\n")
        row = self.item(owner="claude")[2]
        with patch.object(core, "CLAUDE_ROOT", self.store), patch.object(core, "IDLE_REMINDERS_PATH", file), \
                patch.object(core, "_IDLE_REMINDERS_LOCK_DIR", self.store / "idle.lock"):
            self.assertFalse(services._claim_reminder(row, False, 500, 1, self.config))
            self.assertTrue(services._claim_reminder(row, False, 500, 3, self.config))
            self.assertFalse(services._claim_reminder(row, False, 500, 3, self.config))
            self.assertIn("another\t250\t3", file.read_text())
            self.assertIn("one\t500\t3", file.read_text())

    def test_quota_fallback_waits_for_existing_renderer(self):
        claim = {"ts": self.now-5000}
        with patch.object(core,"CLAUDE_ROOT", self.store), \
                patch.object(services.usage_alerts,"reconcile"), \
                patch.object(services.usage_monitor,"_read_fetch_ts",side_effect=lambda: claim["ts"]), \
                patch.object(services.usage_monitor,"reconcile") as fetch:
            services.reconcile(self.state, [], self.config, self.now, {})
            services.reconcile(self.state, [], self.config, self.now+5, {})
            fetch.assert_not_called()
            claim["ts"] = self.now+7
            services.reconcile(self.state, [], self.config, self.now+12, {})
            fetch.assert_not_called()
            late = self.now+6000
            services.reconcile(self.state, [], self.config, late, {})
            services.reconcile(self.state, [], self.config, late+11, {})
            fetch.assert_called_once_with(late+11)

    @patch("agentsbar.services.spawn")
    def test_aggregate_stats_uses_midnight_and_source_specific_sessions(self, spawn):
        provider = Mock()
        provider.name = "Codex"
        provider.id = "codex"
        row = self.item()[2]
        provider.request.return_value = {"sessions":[row,row],"partial":False}
        services.stats_today({"codex":provider},self.cache,self.config,self.now)
        request = provider.request.call_args.args[0]
        self.assertEqual(0,datetime.fromtimestamp(request["since"]).hour)
        self.assertIn("Codex · Sessions today: 1",spawn.call_args.args[0][-2])

    @patch("agentsbar.services.subprocess.run")
    def test_configuration_click_only_bootstraps_a_missing_file(self, run):
        self.assertTrue(self.click("config"))
        config = self.base / "config.json"
        self.assertEqual({}, json.loads(config.read_text()))
        config.write_text('{"language":"ja"}')
        self.click("config")
        self.assertEqual({"language":"ja"},json.loads(config.read_text()))
        self.assertEqual(["/usr/bin/open","-t",str(config)],run.call_args.args[0])


class UsageAlertThresholds(unittest.TestCase):
    """The config-driven escalation ladder in usage_alerts.

    ``notify_usage_threshold_start`` / ``notify_usage_threshold_step`` move
    the first 5-hour-window alert and the gap between alerts; the critical
    95 % alert is fixed. Defaults keep the original 50/60/70/80/90 ladder.
    """

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.base = Path(self._tmpdir.name)
        self.alerts = self.base / "agent-state.usage-alerts"
        self._orig_alerts = core.USAGE_ALERTS_PATH
        self._orig_lock = core._USAGE_ALERTS_LOCK_DIR
        self._orig_config = core.CONFIG
        core.USAGE_ALERTS_PATH = self.alerts
        core._USAGE_ALERTS_LOCK_DIR = self.alerts.with_suffix(self.alerts.suffix + ".lock.d")
        self.now = 1_700_000_000
        self.window = str(self.now + 3600)

    def tearDown(self):
        core.USAGE_ALERTS_PATH = self._orig_alerts
        core._USAGE_ALERTS_LOCK_DIR = self._orig_lock
        core.CONFIG = self._orig_config
        self._tmpdir.cleanup()

    def _config(self, start=75, step=3):
        core.CONFIG = core.Config(
            usage_monitor="on", notify_on_usage=True,
            notify_usage_threshold_start=start, notify_usage_threshold_step=step,
        )

    def _usage(self, five_used):
        return core.Usage(
            record_ts=self.now, five_used=five_used, five_resets_at=self.window,
            seven_used=7, seven_resets_at=str(self.now + 345600),
        )

    def _run(self, five_used):
        fired = []
        with patch.object(services.usage_alerts, "_fire",
                          side_effect=lambda pct, kind, secs: fired.append((pct, kind))), \
                patch.object(sidecars, "read_usage", return_value=self._usage(five_used)):
            services.usage_alerts.reconcile(self.now)
        return fired

    def test_threshold_ladders(self):
        self.assertEqual((50, 60, 70, 80, 90), services.usage_alerts._thresholds(50, 10))
        self.assertEqual((75, 78, 81, 84, 87, 90, 93), services.usage_alerts._thresholds(75, 3))
        self.assertEqual((), services.usage_alerts._thresholds(95, 3))
        self.assertEqual((), services.usage_alerts._thresholds(100, 5))

    def test_config_coercion_and_defaults(self):
        parsed = core.Config._from_mapping({
            "notify_usage_threshold_start": 75, "notify_usage_threshold_step": 3,
        })
        self.assertEqual(75, parsed.notify_usage_threshold_start)
        self.assertEqual(3, parsed.notify_usage_threshold_step)
        fallback = core.Config._from_mapping({
            "notify_usage_threshold_start": 0, "notify_usage_threshold_step": 101,
        })
        self.assertEqual(50, fallback.notify_usage_threshold_start)
        self.assertEqual(10, fallback.notify_usage_threshold_step)

    def test_quiet_below_start_then_first_alert_at_start(self):
        self._config()
        self.assertEqual([], self._run(56))
        fired = self._run(75)
        self.assertEqual([(75, "A")], fired)
        self.assertEqual((self.window, 75), sidecars.read_usage_alerts())
        self.assertEqual([], self._run(77))
        self.assertEqual([(78, "A")], self._run(78))

    def test_collapse_catches_up_to_one_alert_at_actual_pct(self):
        self._config()
        self.alerts.write_text(f"{self.window}\t75\n", encoding="utf-8")
        self.assertEqual([(84, "A")], self._run(84))
        self.assertEqual((self.window, 84), sidecars.read_usage_alerts())

    def test_critical_keeps_kind_b_after_the_ladder(self):
        self._config()
        self.alerts.write_text(f"{self.window}\t93\n", encoding="utf-8")
        self.assertEqual([(96, "B")], self._run(96))
        self.assertEqual((self.window, 95), sidecars.read_usage_alerts())

    def test_start_at_critical_leaves_only_the_critical_alert(self):
        self._config(start=95)
        self.assertEqual([], self._run(80))
        self.assertEqual([(96, "B")], self._run(96))
