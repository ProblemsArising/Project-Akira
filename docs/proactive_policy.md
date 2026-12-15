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
