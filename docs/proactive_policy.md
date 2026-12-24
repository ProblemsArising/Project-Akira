# Proactive conversation policy

Phase 1 provides a decision function for future desktop interactions. It does
not run a scheduler, collect activity, load a model or send messages.

Pass all competing opportunities to `app.proactive.decide` in one batch.
Use one consistent clock in seconds. Convert stored deadlines to this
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
Fresh installs and upgrades default to off. When enabled, the desktop can
deliver openers in the active saved conversation after a local model reply.

The minimum gaps in minutes are Reserved 60, Relaxed 30, Balanced 15,
Talkative 5 and Custom 1–1440. Repeating the same trigger requires twice
the global gap. Changes recalculate both deadlines from successful deliveries.
One unanswered message pauses further initiative until the user engages again.
The scheduler persists cooldowns and unanswered state when enabled.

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

## Phase 3 scheduling and recovery

The desktop backend starts one sleeping worker when proactive behavior is
enabled. Disabling the feature cancels active work and clears pending items.
Shutdown keeps pending work for the next session. Phase 4 supplies triggers. Phase 5 selects a topic and delivers the message.

### Integration

- Call scheduler.bind_local with three callbacks and an optional playback callback. The snapshot callback
  receives Unix time in seconds and returns a Snapshot and BusySignals on
  that same time base. Refresh the revision when conversations change.
  The prompt builder resolves an approved opportunity to a short instruction.
  The publish callback commits the opener locally and returns success.
- Submit opportunities with opaque keys, trigger types, Unix deadlines,
  expiry and optional topic IDs. A repeated key replaces a pending entry.
  The queue holds up to 64 entries. Remove an invalidated reminder by key.
- No model checks run on idle timers. Due work competes for one opportunity.
  Foreground requests and memory verification take precedence. A missed
  opportunity can be skipped, including when a model is busy. This is for
  conversation starters, not guaranteed alarm delivery.
- Generation uses an isolated streaming request to the current loopback
  chat endpoint after a successful chat. It never starts a model or writes
  to memory. Direct input signals cancellation. A blocked network read may
  take until the next chunk or timeout to exit. Stale results cannot publish.
- The worker consumes a selected opportunity before generation to avoid
  duplicate delivery after crashes. A crash in that window can lose the
  opener. Successful delivery updates rate limits and the unanswered hold.

### Storage and tests

The local proactive.json file beside settings.json contains scheduling
metadata and delivery times. It contains no prompts or replies. Snoozes
remain in settings.json. Older installs require no migration. A corrupt
file, failed write or clock earlier than the latest saved delivery pauses
proactive work. Exit fully and check the clock and folder permissions.
Back up a corrupt file before moving it aside to reset pending items and
cooldowns. Direct chat stays available.

Run the offline tests with `python -m unittest discover -s tests -p "test_proactive*.py" -v`.
They use temporary storage, simulated clocks and mock inference.

## Phase 4 triggers

The following features require **Settings → Proactive Behavior → Allow proactive
messages**. The master switch defaults to off. Delivery depends on current availability.
Do not rely on this feature for alarms.

### Follow-ups

Enable **Follow-ups** and use desktop text or voice in a saved conversation.

1. Say “Remind me in 20 minutes to check the print” or type “Follow up on
   my exam tomorrow at 15:00”. Use numeric minutes, hours or days, or today
   or tomorrow with a local 24-hour time. Ambiguous clock changes require a
   different time.
2. Check the proposed date and time. Say “Confirm follow-up” as your next
   turn within five minutes and before the due time. Another message dismisses
   the proposal. Mentioning a plan alone never schedules it.
3. Say “List follow-ups” in the same conversation. Use the displayed ID in
   “Snooze follow-up 3 in 20 minutes”, “Complete follow-up 3” or “Cancel
   follow-up 3”. Completion and cancellation remove the entry.

A confirmed entry references the source conversation and turn. Its text
remains in chat history. Entries expire 24 hours after their due time.
Deleting the conversation through History removes its queued follow-ups.
Disabling follow-ups or the master switch clears pending reminders.

### Windows activity

The scheduler samples local activity every five seconds when applicable.
It skips collection during DND, snooze, quiet hours, manual busy mode or
an unanswered proactive message. Input timing provides a rough presence
estimate without inspecting what you typed. A locked or inaccessible
desktop suppresses opportunities. Unsupported platforms skip these sensors.

- One idle opportunity can occur after two minutes without desktop input.
  Five minutes marks the user away. A greeting requires 15 seconds back
  after absence. Speaking first clears pending greetings.
- Enable **Application activity** or **Game activity** and list exact
  executable names, one per line, under the matching permission. Empty
  lists collect no process signals. A transient Windows process snapshot
  is filtered locally. Only matches are retained in memory. Queue keys
  use a truncated hash of the executable name. The settings file stores
  the names you entered. No window titles, screenshots or game content
  are read.
- Starts and exits must remain stable for ten seconds. Switching focus
  alone does not qualify. Games take precedence for overlapping lists.
  Activity opportunities expire after 90 seconds and are cleared on restart.

## Phase 5 desktop delivery

Send a normal message first. Akira needs a successful local reply, an active
saved conversation and a Windows presence reading. The scheduler never starts
a model. With non-duplex listening active, delivery waits until you stop
listening. Use Busy mode during calls or recordings. The desktop does not
detect external calls, recording software or focus mode.

With **Use memories and opinions** on, Akira can use one active favorite or
supported hobby preference. Her opinions must be manually saved or approved.
The local prompt labels the speaker and date. Shared events, tentative plans
and pending suggestions are excluded. Confirmed follow-ups use their original
request only in the source chat, even when personalization is off. A request
does not establish that the event happened. The model can still make mistakes.

The selector considers the trigger, personality, recency and the last five
openers across saved chats. It skips recently used topics and checks generated
wording for repetition. If nothing fits, Akira stays quiet. Topic IDs live in
the chat database and are removed with their conversation. Deleting a memory
does not erase messages already delivered.

Look for **Started by Akira** in Chat and History. The opener is part of
short-term assistant context and does not run memory extraction. It stays
local to the desktop and is never forwarded to Discord. Muting either speech
switch keeps the text. Interrupting playback leaves the complete text visible.

### Quick check

1. Enable proactive messages and follow-ups outside quiet hours, with Busy
   mode and Do not disturb off. Turn off Speak replies.
2. After an ordinary local reply, type “Remind me in 1 minute to check the
   print” and then “Confirm follow-up”. Leave that chat open and stay present.
3. Expect one silent question. Reload and verify the same single entry in
   History. Answer it naturally. Check Memory & Opinions for any false save.
4. After the cooldown, enable both speech switches and duplex listening.
   Try another topic. Say “stop” during playback and check that speech stops
   while the text remains. The same trigger needs twice the minimum gap.

## Phase 6 feedback and activity

Open **Chat → Activity** to review up to 200 local decision records, newest
first. Choose a trigger to filter the list. Repeated skips with the same
trigger, result and reason share a count and show the latest time. This log
covers evaluated opportunities. It does not record every sensor check or
period when monitoring was paused.

Select **Why?** on a delivery or **Why this? · Feedback** below a message
started by Akira. The explanation uses the original decision, including its
time, trigger permission, reason, context category and speech status. It
makes no model request. Confirmed reminders are labeled separately from
general topics, saved favorites and approved opinions. Diagnostics store no
message text, prompts, application names or audio. A removed memory leaves
only the category. After pruning or clearing the log, explanations become
unavailable and feedback is still accessible from Chat.

Each opener accepts one response. Selecting a new response replaces its
previous one. **Undo feedback** removes that message's response.

- **Helpful** restores the configured minimum gap.
- **Less often** doubles that gap up to one day. Repeated votes never stack.
  The same trigger still waits twice the resulting gap.
- **Avoid this topic** excludes its topic ID across chats while any matching
  exclusion remains. A reminder ID applies only to that particular reminder.
- **Dismiss** closes the review and records a dismissal. This does not count
  as a reply or lift the unanswered hold.

The most recent remaining Helpful or Less often response sets the pace.
Turn off **Settings → Proactive Behavior → Adapt frequency to feedback** to
ignore pace feedback. Topic exclusions still apply. Feedback never shortens
your configured minimum or overrides quiet hours or permissions.

**Clear activity** removes only diagnostics. **Reset feedback** removes all
feedback and exclusions. Neither clears chat history, DND or cooldown state.
Deleting a conversation removes its linked feedback and delivery records.
Suppression counts have no conversation reference. A failed diagnostic write
can leave a gap in the log and does not cause another delivery.
