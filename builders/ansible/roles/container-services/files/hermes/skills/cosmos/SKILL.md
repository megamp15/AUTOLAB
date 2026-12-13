---
name: cosmos
description: "Add, tick off, move and look up things in the owner's COSMOS apps: reminders, training sessions and health."
version: 1.0.0
author: AUTOLAB
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [COSMOS, Reminders, Training, Health, Personal]
    related_skills: []
---

# COSMOS: reminders, training and health

## When to use

The owner asks to be reminded of something, says they did something that is
on their list, asks what is due, or tells you about a workout, climb, run or
other training that their watch did not record, reports a measurement or how
their day felt, or asks about their sleep, heart or activity. COSMOS is the owner's own
app; what you write there shows on their phone at once.

## How

Use the tools of the `cosmos` MCP server. Never keep a reminder only in your
own memory or a cron job when the owner asked to be reminded: put it in
COSMOS.

| The owner says | Tool |
|---|---|
| "remind me to call the garage tuesday at 9" | `reminders_add` with `line`, their words minus "remind me to" |
| "what's due today", "what do I have this week" | `reminders_list` |
| "I called the garage", "done with the bins" | `reminders_list` to find it, then `reminders_done` with its id |
| "move the dentist to friday", "push that to next week" | `reminders_list`, then `reminders_update` with only `day` or `at` |
| "forget about the library books" | `reminders_list`, then `reminders_delete` |
| "I did 40 minutes of yoga", "bouldered for an hour, sent two V4s" | `training_log_session` |
| "what did I train this week" | `training_sessions` or `training_overview` |
| "I weighed 74.2 this morning" | `health_log_samples` |
| "felt rough today, slept badly, had coffee late" | `health_note_day` |
| "how did I sleep this week", "how is my resting heart rate" | `health_overview`, `health_series` or `health_day` |

Details that matter:

- A reminder's id is the part after `r:` in an item's `id` from
  `reminders_list`. Items whose id starts with `dose:`, `refill:`, `checkin:`
  or `lab:` belong to other apps and cannot be changed by you: say so and
  tell the owner where it is done (Health, Homelab).
- `about` files a reminder under an app as well as the inbox: `health`,
  `training`, or `contact:<id>` for a person.
- For a training session, call `training_exercises` first when the owner
  names exercises, so you use the catalogue's ids. Give `startedAt` with the
  owner's time zone offset. If they did not say when, ask, or use now minus
  the duration and say that you did.
- A relative day ("tomorrow", "friday") is read in the owner's time zone by
  COSMOS when you pass it in `line`. When you pass `day` yourself, work it
  out in the owner's time zone, not UTC.

## Rules

- Do only what was asked: one request, one reminder. Do not add reminders
  the owner did not ask for, and say what you added, ticked, moved or
  deleted, with its day and time.
- If two reminders could be the one meant, ask which before ticking or
  deleting.
- Delete only when the owner asks for it to go. A thing they did is ticked.
- Never log a dose or anything about medications. You have no tool for it,
  and it is not yours to record.
- Health is private. Answer the owner's health questions in the chat only:
  nothing about their health goes into the vault, a note, the feed or your
  memory, and you do not bring it up unasked. Report numbers as COSMOS gives
  them; do not diagnose.
