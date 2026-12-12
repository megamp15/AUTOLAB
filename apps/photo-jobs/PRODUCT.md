# Photo Jobs

An AUTOLAB app for reviewing and running NAS photo workflows. One Expo,
Expo Router, React Native Web and TypeScript frontend targets web and iOS.
A separate Python API and worker manage durable jobs on Singularity.

**Where it stands.** The web app runs on a small Python service
(`photo_jobs/`) with a plain HTML, CSS and JavaScript interface (`web/`).
It replaces the old `sort.py` and `dupes.py` scripts with preview, apply
and undo. It also browses NAS folders, accepts uploads into the inbox,
keeps Live Photos together, and reviews Immich's trash. The Expo/iOS
frontend is deferred and would use the same API.

## Design constraints

Use the COSMOS visual system for the web app. Photos fill the workspace
under compact navigation and filters. Offer a grid for visual review and
a table for comparing metadata. Keep Photo Jobs as its own AUTOLAB app.

- Use COSMOS's dark and light tokens, hairline borders, monospace control
  labels and green for selected controls and the primary action.
- Use the app's reusable selects, date and time fields and dialogs so the
  controls look and behave consistently across browsers.
- Use an inline loader during real work. Keep the gallery still while
  updates arrive and honor reduced motion.
- Keep browsing separate from applying a scan. Uploads land in the inbox
  and enter the existing review workflow on the next scan.

See `DESIGN.md` for how the visual system applies to this app.

## Workflow constraints

- Preview the design locally before deploying the new app to the NAS.
- Immich's personal-media mount remains read-only.
- Separate preview, review and execution of file operations.
- Keep named event folders grouped; recursively sort loose uploads by date.
- Track Live Photo image/video relationships before cleanup is enabled.
- Deletion decisions must be explicit, attributable and recoverable where possible; a missing
  API response or missing asset in a scan is never a deletion instruction. Permanent deletion
  is a deliberate mode with a typed confirmation, a re-check of each file, and a record.
- Use the same authenticated job API for web, iOS and future automation.
- Keep NAS deployments paused during the user's UGOS update until they confirm
  Singularity is back. Local design and development can continue.
