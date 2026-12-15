# Proactive conversation policy

Phase 1 provides a decision function for future desktop interactions. It does
not run a scheduler, collect activity, load a model or send messages.

Pass all competing opportunities to `app.proactive.decide` in one batch.
Use a single monotonic clock in seconds. Convert stored deadlines to this
clock on startup. Give each opportunity a unique key and finite expiration.
Higher priority wins, followed by earlier due time and then alphabetical key.
Duplicate keys are rejected. A blocked candidate cannot win.

## Inputs and decisions

- Supply a fresh activity snapshot with explicit presence, busy status and
  the current voice state. Missing, future or older-than-five-second signals
  block delivery. Do not refresh timestamps on cached sensor readings.
- Busy and away take precedence over idle. Direct input, recording, ongoing
  conversation, playback and unfinished voice turns also prevent delivery.
  A listening microphone alone does not mean the user is speaking.
- The master switch defaults off. Explicit DND clearance, trigger permission,
  a known cooldown deadline and an available model are required. Pass the
  effective deadline for all applicable cooldowns.
- Pass opaque validated topic IDs. When evidence disappears, discard the
  proposal. A separate neutral candidate needs independent approval.
- Each decision includes a reason for diagnostics. Discard ends the proposal.
  Defer provides an earliest retry time, with a 30-second delay for activity
  conflicts. Never retry at or after expiry. Evaluate deferred candidates
  from scratch and discard stale work after a revision change.

## Before delivery

Increment the revision on input or conversation changes, even if the user
finishes speaking before inference returns. Call `recheck` with a new snapshot
and the proposed reply. Only a fresh send decision permits delivery. Empty,
non-text and over-1,000-character replies fail validation. The delivery layer
must serialize the final check with dispatch and prevent duplicate sends.
The policy cannot verify factual claims in generated prose.

Run the deterministic checks with
`python -m unittest discover -s tests -p test_proactive.py -v`.

## Phase 2 controls

Open **Settings → Proactive Behavior** and save changes to apply them immediately.
Fresh installs and upgrades default to off. This phase adds controls and policy
checks only. No spontaneous generation, activity collection or scheduler runs.

The minimum gaps in minutes are Reserved 60, Relaxed 30, Balanced 15,
Talkative 5 and Custom 1–1440. Repeating the same trigger requires twice
the global gap. Changes recalculate both deadlines from successful deliveries.
One unanswered message pauses further initiative until the user engages again.
Cooldown and unanswered state are session-local until #213.

Quiet hours use local wall time, including across midnight and both occurrences
of a repeated hour. Equal times cover the entire day. DND stays on until
cleared. A snooze uses elapsed time and survives restart. **Resume** clears DND
and snooze when saved. Quiet hours and manual busy mode remain independent.

With proactive behavior enabled, type or say “Give me 20 minutes”, “Stay quiet
until I ask” or “Resume proactive messages”. These shortcuts are local to
desktop chat and voice. Use numeric minutes or hours, up to one day. Reload
an open Settings page after a chat command. The v0.8 “stop” command still
affects only the current reply.

### Integration and limitations

Use the shared controls object in app/proactive_controls.py. Supply a fresh
Activity, BusySignals and local datetime for evaluation and again at delivery.
The caller must supply the conversation revision and independently validate
neutral-topic eligibility. Use the cancellation event obtained after evaluation.
Discard pending work on cancellation. The publish callback must synchronously
commit one local message and return success. Never run generation or playback
under the controls lock. Recheck audio permission before starting speech.

Manual busy mode suppresses all unsolicited delivery. Call, recording and focus
flags are inputs to the policy. There is no automatic detection of third-party
apps in this phase. Unknown signals block delivery. No other application's
audio, screen or window contents are inspected. Game and application trigger
permissions default off. Proactive speech requires both the proactive audio
permission and Speak replies. Direct chat remains available during suppression.
