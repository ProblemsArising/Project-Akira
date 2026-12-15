import unittest
from dataclasses import replace
from itertools import permutations

from app.proactive import Action, Activity, Availability, Opportunity, Snapshot, availability, decide, recheck


class ProactiveTests(unittest.TestCase):
    def setUp(self):
        self.activity = Activity(100, present=True, busy=False, voice_state="listening")
        self.state = Snapshot(100, self.activity, enabled=True, dnd=False,
                              permitted=frozenset({"return", "followup"}), cooldown_until=100,
                              model_ready=True, valid_topics=frozenset({"memory-1"}))
        self.item = Opportunity("a", "followup", 95, 200, topic="memory-1")

    def one(self, **changes):
        return decide([self.item], replace(self.state, **changes))[0]

    def test_unknown_and_disabled_fail_closed(self):
        for changes, reason in [
            (dict(enabled=False, dnd=True), "disabled"), (dict(dnd=True), "dnd"),
            (dict(dnd=None), "unknown_dnd"), (dict(permitted=set()), "permission"),
            (dict(model_ready=False), "model_unavailable"),
            (dict(cooldown_until=None), "unknown_cooldown"),
            (dict(activity=Activity(100)), "unknown_activity"),
        ]:
            with self.subTest(reason=reason):
                result = self.one(**changes)
                self.assertEqual((result.action, result.reason), (Action.DISCARD, reason))
                self.assertIsNone(result.retry_at)
        self.assertEqual(decide([self.item], Snapshot(100, self.activity))[0].reason, "disabled")

    def test_voice_and_activity_transitions(self):
        for stage in ("waiting", "collecting", "transcribing", "hearing", "thinking",
                      "speaking", "interrupted"):
            result = self.one(activity=replace(self.activity, voice_state=stage, idle=True))
            self.assertEqual((result.action, result.reason, result.retry_at), (Action.DEFER, stage, 130))
        for flag in ("microphone_active", "direct_input", "conversation_active", "playback_active"):
            self.assertEqual(self.one(activity=replace(self.activity, **{flag: True})).action, Action.DEFER)
        self.assertEqual(availability(self.activity, 105)[0], Availability.AVAILABLE)
        self.assertEqual(availability(replace(self.activity, idle=True), 100)[0], Availability.IDLE)
        self.assertEqual(self.one(activity=replace(self.activity, present=False, idle=True)).reason, "away")
        self.assertEqual(self.one(activity=replace(self.activity, busy=True, idle=True)).reason, "busy")
        self.assertEqual(self.one(activity=replace(self.activity, voice_state="new")).reason, "unknown_voice")
        for timestamp in (94, 101, float("nan")):
            self.assertEqual(self.one(activity=replace(self.activity, observed_at=timestamp)).reason,
                             "stale_activity")

    def test_deterministic_single_winner(self):
        items = [self.item, replace(self.item, key="b", priority=2),
                 replace(self.item, key="c", priority=2, due=94),
                 replace(self.item, key="d", priority=2, due=94)]
        for order in permutations(items):
            results = decide(order, self.state)
            self.assertEqual([r.candidate.key for r in results if r.action == Action.SEND], ["c"])
            self.assertTrue(all(r.reason == "superseded" for r in results[1:]))
        self.assertTrue(all(r.reason == "invalid_key" for r in decide(items[:1] * 2, self.state)))
        self.assertEqual(decide([], self.state), [])

    def test_cooldown_and_deadlines(self):
        self.assertEqual(self.one(cooldown_until=115).retry_at, 115)
        self.assertEqual(self.one(cooldown_until=200).reason, "expires_before_retry")
        self.assertEqual(self.one(now=200).reason, "expired")
        self.assertEqual(decide([replace(self.item, due=110)], self.state)[0].retry_at, 110)
        self.assertEqual(decide([replace(self.item, due=float("nan"))], self.state)[0].reason,
                         "invalid_window")

    def test_missing_topic_never_becomes_a_claim(self):
        self.assertEqual(self.one(valid_topics=set(), neutral_allowed=True).reason, "missing_evidence")
        neutral = replace(self.item, key="neutral", topic=None, trigger="return")
        self.assertEqual(decide([neutral], self.state)[0].reason, "neutral_denied")
        self.assertEqual(decide([neutral], replace(self.state, neutral_allowed=True))[0].action, Action.SEND)

    def test_delivery_requires_fresh_approval(self):
        approved = self.one()
        self.assertEqual(approved.action, Action.SEND)
        self.assertEqual(recheck(approved, self.state, "Hello"), approved)
        for changes in [dict(dnd=True), dict(revision=1), dict(enabled=False), dict(valid_topics=set()),
                        dict(activity=replace(self.activity, direct_input=True)), dict(now=106)]:
            self.assertNotEqual(recheck(approved, replace(self.state, **changes), "Hello").action, Action.SEND)
        for reply in (" ", None, {}, "x" * 1001):
            self.assertEqual(recheck(approved, self.state, reply).reason, "invalid_reply")
        denied = self.one(enabled=False)
        self.assertEqual(recheck(denied, self.state, "Hello"), denied)
