# Photo Jobs

Plan, review, apply and undo the moves that keep a photo library tidy. A small
Python service (standard library only, plus ExifTool) and one HTML page, in the
design of the AUTOLAB home page. It replaces the old `sort.py` / `dupes.py`
scripts.

## What it does

| Step | |
|---|---|
| **Scan** | Reads the library and produces the exact list of moves. Changes nothing. |
| **Review** | Each move can be unticked, as a kind ("no date"), a pair, an event or a duplicate group. For duplicates, pick which copy to keep. |
| **Apply** | Makes the ticked moves, nothing else. A move is skipped if its file is gone or its destination now exists. Nothing is overwritten. |
| **Undo** | Every apply is a run in History; undo puts its moved files back, skipping anything that has changed. Deleted files cannot be put back. |

The Inbox and Immich tables scroll inside their own frame. The chips above them are
quick filters (a kind, Videos, or Live photos), and **File type** beside them ticks one or more
extensions (PNG, HEIC, MOV); the checkbox in the header ticks or unticks
everything shown; ticking a row changes only that row.

The Inbox review is in date order, newest first, under a heading per month (**Sort** and
**Group by** change both; Scan order is the old list). The date chips under the toolbar count the
moves per year; picking a year shows its months, picking a month its days, and the list narrows to
what is picked; **Group by** sets the headings (year, month, day) whatever is picked. A heading folds
its photos away when clicked; **Tick all** and **Untick** beside it act on every move under it,
loaded or not, and **Only this** narrows the list to it. The list and every count are in photos: a
Live Photo is one tile (its still), and a photo's metadata file (a sidecar: `.xmp`, or Google
Takeout's `.json`) is not listed. The clip and the sidecar are ticked and moved with their photo. **From** and **to** take any two days. A move the
scan read no time for (a duplicate, say) takes its month from the library folder it goes to or its
kept copy is in; one with neither comes last, under a No date heading. Click a picked year again to
see every year. Apply, Move to _trash and Select all act on
what the dates show, like every other filter.

**Moments** (beside Files, above the list) groups the loose photos by when they were taken: a run of
photos with no gap over four hours is one moment, so an outing or one day of a trip is one card. Each card
shows when, how many, where they came from and where they are going, with a few thumbnails, and decides
for the whole moment: **Make an event…** (a folder in that month), **Family folder…** (send, or copy
too), the tick box, or **Show files** for the rows. **Same as before** repeats the choices you made on
the last card you changed, so a trip's days take one click each. It changes only the plan; files move
when you apply. Photos with no date are not in a moment (they go to `_no_date`).

**Not photos.** The library Immich shows is for trips, people and events. A screenshot, a screen
recording or a graphic (its name says so, the phone tagged it, or it is a PNG no camera made) is
offered for `_other/screenshots/YYYY/`; a picture with no camera and no place in it (sent to you,
downloaded) for `_other/saved/YYYY/`, unless it was taken on a day of an event you already have: then
it is offered to that event. A camera-less JPEG in a photo's 4:3 shape (1536×2048) is a picture
sent to you, not an iPad screen; an iPad screenshot is a PNG. `undated` stands in for the year when there is none. Immich
scans only `library/`, so `_other` is out of its sight. They are the **screenshot** and **saved
picture** chips: look, tick, apply. A photo you took of a sign or a receipt looks like any other
photo and is not found this way.

**Trips and busy days.** Photos taken on a run of days far from where you usually are (a place
seen on ten or more days of a year is usual; 80 km from all of them is away) are a trip. It is one
card in Moments, offered as one event, `library/YYYY/MM/YYYY_MM_Place`: the country when abroad,
else the town most of its photos were taken in, from a list of towns shipped with the app (no
network; a park gets its nearest town, so **Rename…** is on the card). A trip that already has an
event folder for that month goes into it. A picture sent to you during a trip goes with the trip.
An evening at home is a night out when it has six or more photos and one of them at ten or later;
it is counted from six to five the next morning, so it is not cut at midnight, and an evening beside
it with four or more photos joins it. It is offered as one event like a trip,
`YYYY_MM_DD_Night_Out` (`_Nights_Out` for several, `_Halloween_Weekend`, `_New_Years_Eve`).
A day at home with forty or more photos is grouped as one card and stays loose until
**Make it an event…** names it. Event names always start with the year and month; type
`Tame Impala` and the folder is `2026_09_Tame_Impala`. Every word gets a capital (`night out` is
`Night_Out`, and the rename suggestions do the same); small words (and, of, the, with, …) and a word
with a capital already are left as typed, so a band keeps its styling (`Empire_of_the_Sun`, `FKJ`). A name you give is offered again by the next
scan. **Keep loose** undoes an event: inbox photos are filed by month, filed photos stay put.
The **Trips and busy days** chip shows only these cards.

**Scan inbox + library** asks the same two questions of photos already filed loose in a month
folder, and of `_no_date`: screenshots and saved pictures out, each trip gathered into its event.
Event folders are left as they are, and a photo that is none of those is not mentioned. What
ExifTool says about a file is remembered (`STATE_DIR/facts.db`, by name, size and time, so it
follows a file that moves): the first library scan reads every file, later ones only new files.

**The Inbox starts with nothing ticked**, and in Files, Apply takes only the moves the current
filter shows and you ticked; ticks outside the filter wait. Three actions work on that selection:
**Apply** (where the sorter chose), **Send to a folder…** (below), and **Move to _trash**, which moves
them there at once under the path they had (Undo is in History). After any of them the moved files
drop out of the list as soon as you click, and the rest of the scan stays open, in the same view
and filter: no rescan. The buttons stay usable while files move: each further Apply or Move to
_trash queues behind the one running and becomes its own run in History. A move that fails
(its file changed, or its destination is taken) comes back in the list, unticked. Shift-click a
tick box to tick (or untick) everything from the last row or moment you ticked to that one. The **Ticked** chip
shows only what you have ticked, to check it or untick a slip; **Untick all** clears every tick.

**Send to a folder** (beside Apply) points every move that is shown and ticked at a folder of your
own, in place of where the sorter chose: screenshots you do not want in the library, say. Narrow the
list first (File type: PNG, or search `Screenshot`), then browse to a folder in the dialog or add
a new one by name where you are, and the rows show the new destination. Only the plan changes; the folder is made and the files move on Apply, and Undo in
History puts them back. A Live Photo's other half and a sidecar go along and are named alike; a
file inside an event goes alone, not the whole event; a name that is taken gets `_1`. Any folder inside the media folder is allowed except `_inbox`. "Back to the
sorter's choice" in the same dialog undoes it for what is shown and ticked.

**Copy to … too**, in the same dialog, keeps the files where the sorter chose and puts a copy in the
folder as well: a reflink, the same blocks stored once, so a photo can be in both your library and
the family folder at no extra space. Undo removes the copy only if it is still identical.

Where things are put decides what happens to them:

- `_inbox/loose/` each photo and video is dated by ExifTool and filed in `library/YYYY/MM/`. So is anything else in `_inbox` outside `events/`: a phone or camera folder copied in as it is (`_inbox/GoPro/`, `_inbox/iPhone/`) needs no moving first.
- `_other/` is for what is not a photo you took (screenshots, saved pictures). Outside `library/`, so Immich never shows it.
- `_inbox/events/<folder>` each folder moves whole into the month most of its photos are from (or the month before, if it has at least half as many there).
- `library/YYYY/<folder>` a folder directly in a year is an event too.
- A loose photo with no date inside it is dated by its Google Takeout `.json` (`photoTakenTime`, turned into the NAS's local time), else by a date in its own name (`IMG_20230614_171500.jpg`, `Screenshot 2022-11-03 at 9.41.02.png`; noon when the name has no time). Applying writes that date into the file so Immich shows it too, and the `.json` moves with its photo. The row's reason says where the date came from.
- Photos with no recording time go to `_no_date/`; copies of photos already filed go to `_duplicates/` beside the kept copy.
- `_family/` is the family's shared folder (`/volume1/media` on the NAS), mounted here so photos can be sent to it, or copied to it for photos that belong in both. Immich does not see it, and empty-folder clean-up leaves it alone. Duplicate scans compare each side on its own: a photo with one copy in your folders and one in `_family` is in both on purpose and only counted ("in both folders"); extra copies inside `_family` are filed under `_family/_duplicates/` (the "Family folder" filter shows them).
- `_trash/` is where anything you or the tool decide to get rid of waits: it holds the same folder path it came from, so you can see where each file was. Photo Jobs never empties it. Look through it and delete from the file manager when you are sure; Undo in History puts files back. It is left out of duplicate scans.
- A **Live Photo** (a HEIC/JPEG and the MOV beside it with the same name) is one photo: dated by the still, named alike, a duplicate only when both halves are, and ticked or unticked together. See `photo_jobs/pairs.py`. Amazon Photos downloads the clip as `IMG_1.mov.qt`: that pairs the same way and is filed as `IMG_1.mov`, the name Immich reads (a video named `.qt` on its own is filed as `.mov` too; Undo gives the old name back).

## Zip files in the inbox

A zip dropped anywhere under `_inbox` (a Google Takeout, an Amazon Photos or Snapchat export) is
dealt with at the start of an Inbox scan, before the scan reads the files:

1. It is unpacked into the folder it sits in, so a Takeout zip makes a `Takeout` folder beside it
   (a zip in an event folder opens inside that event). Zips inside zips are opened too.
2. Every file is read back from the disk and compared with the zip's own checksum and size.
3. Only if every file matches is the zip moved to `_trash` (not deleted). Otherwise it is kept and the scan says why (it
   cannot be read, is password protected, there is not enough space, a file did not check out).
4. The scan then carries on as usual and sees the unpacked photos.

Nothing is overwritten: a file already there with the same bytes counts as unpacked; one with different
bytes stays and the new one is saved as `name (1).ext`. A zip changed in the last minute is left for a
later scan, since it may still be copying in. macOS litter (`__MACOSX`, `.DS_Store`) is not unpacked.
A path that would leave the folder makes the zip be kept untouched. Looking in `_trash` and emptying
it is up to you. This is the one thing a scan changes on disk.

## Duplicates

The Duplicates tab compares byte-identical files across the whole library and keeps the
best copy of each (you can pick another). The extras are **filed** under `_duplicates/`,
which undo reverses, or, if you switch the mode to **Delete**, removed for good.

**Choosing for many groups at once.** The search box narrows the groups shown, and the
controls under it act on exactly those: the checkbox handles or skips every group shown,
**Keep copies there** keeps the copy whose path contains what you typed (say `/Trip/` or
`2025/06/Backup`) in every group shown that has one, and **Reset keepers** goes back to the
best copy of each. A group with no copy there is left as it was.

**A scan outlives an apply.** Applying part of an Inbox or duplicates scan (or an Immich trash read) only
removes what was dealt with; the groups you left unticked stay open, with your choices, to carry on
from. The scan is only closed when nothing is left to do. **Scan for new duplicates** reads only the
files that are new or changed since the files were last read (the hash cache), so it is quick;
**Full rescan** reads every file again.

## Deleting, and what makes it safe

Almost nothing here is deleted. What you want gone is moved to `_trash/` and stays there until you
empty it yourself:

- **Duplicates, Move to _trash**: each extra copy is moved, but only if it is **still byte-for-byte the
  copy you are keeping**, checked again at the moment it moves (a missing or changed keeper means it
  stays). The keeper is named in History.
- **No date, Move to _trash**: the ticked photos go there.
- **Zip files**: once unpacked and every file is checked, the zip goes there (see below).
- **Immich's trash, Move to _trash**: the default for files Immich trashed.
- A Live Photo half is never moved while its other half stays.

The one way to remove a file for good is **Delete** on an Immich trash plan. It needs the word `DELETE`
typed in the confirmation (the API refuses without `confirm: "DELETE"`), a file is removed only if it
is **still the exact file Immich trashed** (its SHA-1 matches Immich's recorded checksum) and is never a
symlink, and History records the SHA-1 and says it cannot be undone.

## Immich's trash

Immich never deletes the files of a folder it only reads, so photos you delete in Immich
stay on disk. The **Immich trash** tab reads Immich's trash (it needs an API key with the
`asset.read` permission and changes nothing in Immich) and shows each asset with where its
file is in the library: **still on disk**, **not on disk** (already gone), or **in Immich's
own storage** (not this folder, so it is removed by emptying Immich's trash). A Live Photo's
still is shown with its clip, and they are removed together. The clip is the one Immich
linked to the still, whatever it is called (`IMG_6093.JPG` with `IMG_0239.MP4`), or failing
that the `.MOV` of the same name. A clip that a photo you kept also plays (you trashed
`IMG_1.jpeg` and kept `IMG_1.HEIC`) stays where it is, and the row says so. You can **move** the files to
`_trash/` (undo puts them back) or **delete** them for good.

The path Immich reports (`/mnt/mahir-personal/...`) is mapped to this folder with
`IMMICH_MEDIA_PREFIX`. Both the current Immich search (a `trashedAt` filter) and the older one
(`withDeleted`) are supported.

## Surviving a deploy

A scan runs in the service's own process, so replacing the container ends it. Three things make
that harmless instead of guarded against:

- **Data is on a volume.** Plans, runs, the activity log and the hash cache live in `STATE_DIR`
  (a bind mount on the NAS), so nothing is lost with the container.
- **Hashes are remembered.** `STATE_DIR/hashes.db` keeps each file's SHA-1 by path, size and
  modified time, so a restarted scan does not read a file it already read. Deleting a duplicate
  never uses the cache; it re-reads the bytes first.
- **An interrupted scan resumes itself.** A job still marked running at startup is logged as
  interrupted and, if it was a scan, started again (once; a scan that was already a resume is not
  resumed again, so a crash cannot loop). An apply is never restarted by itself; its plan stays
  open and re-applying skips what was already moved.

The compose file runs the service under an init process so `docker stop` is immediate instead of
waiting ten seconds for a Python that ignores SIGTERM as PID 1.

## Activity and live results

History lists every scan and apply with when it ran, how long it took and what it found. A
duplicates scan saves what it has found every few seconds, so the Duplicates tab shows the groups
as they appear (read-only until it finishes) and **Stop** keeps them. Each scan tab says when it was
last scanned and why its button is disabled when another job is running.

## Find & edit

**Why not edit in Immich:** Immich reads the media folder read-only, so a date or place changed in
its UI lives only in its database, and a rescan reads the files again and undoes it. A `.xmp`
sidecar beside a photo also wins over the photo's own tags. The edit that lasts is in the files.

The **Find & edit** tab searches every photo and video in the media folder (every word must be in
the path; filter by folder and photos or videos), shows each file's date and location, and writes:

- a **date** and time (or only the day, so each photo keeps its own time of day),
- a **location** pasted as `30.6280, -96.3344` (a link opens it in a map),
- a **description**,

into the ticked files, up to 500 at once. **Copy from one** picks a reference photo with "Use as
reference" and copies its location, date and/or description to the ticked files. Photos, HEIC and
videos are supported; a sidecar next to a file is updated too. A file that cannot hold the change is
left exactly as it was and reported. After writing, Immich is asked to rescan the library. Each
edit records the values it replaced, and **Undo** in History puts them back, removing a value that
was not there before.

## Looking inside an event

An event row in the Inbox has **Look inside**: every photo in the folder with the date it carries
and which tag it came from, the month the folder name says, when the files were last changed, and
a count by month you can click to filter. Use it when the "CHECK: name says …" note appears. If the
dates inside the files are wrong (a camera clock reset to 2016), **Fix the dates in these files…**
opens Find & edit on that folder, where the real date can be written into them; scan the Inbox
again and the event files under its new month.

## Events: a second look at what is filed

The **Events** tab lists every event folder in the library, newest first, and the folders under
`_other/`, each with a cover and a count. The cover is the first photo (the first video's frame for
an event with only videos); its address carries a version, so the browser keeps it until it changes.
Open one to see its photos oldest first, with a chip per day (per year in `_other/`) to look at one
alone. A Live Photo is one tile, whether its clip is Apple's `.MOV` or Google Takeout's `.MP4`.

Above the cards, **Suggested for your events** offers renames, splits and merges worked out from the dates
and places inside each folder: a one-day event gets its day (`2025_05_Houston` → `2025_05_20_Houston`, as the
sorter now names a one-day event), a name with a day its photos are not from takes the day they
start, and two folders whose days overlap or touch become the bigger one. An event inside a trip
of four days or more (a concert in the middle of it) is left apart. **Apply** is one run in History
with Undo; **Dismiss** keeps that suggestion away for good (`state/tidy-dismissed.json`). A better
word for a place (a trip named after the suburb it started in) still needs you: tick all and Move.

A trip to more than one place is offered as **Split by place**: a folder for each inside the event
(`2026_10_Peru/Cusco`), for places with 20 photos or more. A city counts as one place. The names are
the nearest towns', so a park comes out as a town beside it: correct them before you apply, or empty
one to leave its photos in the trip folder. A photo with no position goes where the one nearest in
time (four hours) was taken. Photos that reach a split trip later are offered for the places it has.
The event stays one event and one album; its page has a **Place** menu, and renaming, merging or
copying the whole event keeps its place folders.

Tick the photos that do not belong and **Move…** sends them to another event (or a place folder in
one, this one too), to a new event
(named `YYYY_MM_Words` like the rest; the month defaults to the earliest ticked photo's), loose
into `library/<year>/<month>` by each photo's own date, to `_other/screenshots` or `_other/saved`,
or to `_trash`. A clip goes with its still and its sidecars with the photo (`.xmp`, Google's
`.json` in any of its names, an iPhone's `.AAE`); a sidecar ticked or sent with its photo is not
refused, it simply travels along. A name already at the
destination gets `_1`. Each move is one run in History with Undo, and Immich is asked to rescan.
This is also the way back for a real photo the sorter took for a saved picture: open
`_other/saved`, tick it, and move it to an event or loose.

**Family** decides photo by photo who an event is for. Mine only is doing nothing. **Both** leaves
the ticked photos where they are, in Immich, and puts a copy in a folder of the family share
(`/media/_family`), an existing one or a new name; on this NAS the copy is a reflink and takes no
extra space. **Family only** moves them there, out of the library and Immich. A photo already in
that family folder (same name, same bytes) is left out. Undo takes a copy away again, unless it
has changed since, and a family folder the run made goes too once it is empty (the family's own
folders are never removed). A new folder in the family share keeps the share's own permissions, so the
family can open it; only folders on the owner's side get the owner's private mode.

## Seeing the photos

Every row with a photo shows a thumbnail; click it to open the photo large. On a duplicate row
(Inbox) or a duplicate group (Duplicates) the viewer shows the copies side by side with their size,
dimensions, taken date and camera, and checks the files byte for byte, so "same photo" is proven
rather than guessed. Thumbnails are made by libvips (it reads HEIC, which most browsers cannot) the
first time they are asked for and kept under `STATE_DIR/thumbs`. Videos show a label in the grid and
play in the viewer when the browser supports their format.

## No date

A photo with no recording date inside it is set aside in `_no_date` by the sorter. The **No date**
tab shows them as a grid. Tick some, pick a day and a time, and **Set date** writes it into each
file (`DateTimeOriginal`, `CreateDate`, `ModifyDate`; videos also get their media dates) with
ExifTool, then moves the file to `_inbox/loose`. The next Inbox scan files it by that date, with the
usual duplicate and Live Photo handling. A file name that contains a date (`20230614`, `2023-06-14`)
offers a one-click **Use** button.

For a big batch: the chips filter to **Date in the name** or **No date in the name**, the box at the
top ticks everything shown, and **Use the date in each name** writes every ticked file its own date
(and the time of day, when the name has one, as in `2018-06-03_17-15-00`; otherwise the time field).
Ticked files with no date in their name are left where they are. The grid can be switched to a **List**
with one line per file. To tick many at once, drag a box across them (Shift or Ctrl/Cmd adds to what is
ticked, Esc cancels; dragging to the top or bottom edge keeps scrolling), or click one and Shift-click
another to tick everything between.

**Move to _trash** puts the ticked photos in `_trash` instead (junk, test shots); Undo in History
brings them back.

A file type that cannot hold a date (an animated GIF, say) is left where it is and reported. Undo in
History moves the files back; the written date stays.

"Set aside" on the Inbox page means exactly this: files an earlier run put in `_no_date` or
`_duplicates`, outside the current plan.

## Albums

The Albums tab looks for event folders at `library/YYYY/MM/<event>`. It matches the folder's
files to scanned Immich assets by their original path. Applying an Inbox sort automatically
queues a scan when it moves files into the library. For files moved outside Photo Jobs, use
**Scan Immich library** in Albums, then **Refresh matches** after Immich finishes. A folder with
no matching assets stays marked **Scan Immich first**. Immich may treat a moved file as a new
asset and lose the old asset's album membership on rescan. Choose one or many events, edit their
album names if needed, then create the albums. If an album with that name already exists, the app
adds only missing assets. Repeated runs are safe and never remove assets from albums. Live Photo
stills and clips are both added. The Immich API key needs `asset.read`, `album.read`,
`album.create`, `albumAsset.create`, `library.read` and `library.update` permissions. The library
permissions are used only to identify and queue a scan for the configured external library;
Immich requires an admin-owned key for those library endpoints.

## Browsing and uploading

Inbox opens to its photos or the last open scan. Switch between Grid,
Table and Moments while reviewing a scan. Use Events for filed photos
and their move actions, and Folders to browse mounted NAS folders.
Folders lists files one level at a time. The Inbox overview also gathers
photos from its subfolders. Folder listings are paged and cached briefly
on the server. Refresh reads the directory again. Photo thumbnails and
video poster frames are generated on demand and cached under
`STATE_DIR/thumbs`.

Upload accepts photos, videos, sidecars and ZIP archives. Select related
files together to keep their names and folder context for the scanner.
Files are streamed in chunks and become visible in `_inbox/loose` after
the whole file arrives. Uploaded files go through the regular scan and
review before filing.

## Running it

```sh
# a made-up library (with a stand-in Immich) to click through, on http://127.0.0.1:8099/
python3 apps/photo-jobs/dev/demo.py /tmp/photo-demo 8099
# open http://127.0.0.1:8099/#albums to try the album review/create flow

# for real (ExifTool for metadata, libvips and FFmpeg for previews)
MEDIA_ROOT=/media STATE_DIR=/state PORT=8099 python3 -m photo_jobs.server
```

| Variable | Meaning | Default |
|---|---|---|
| `MEDIA_ROOT` | the folder holding `library/` and `_inbox/` | `/media` |
| `STATE_DIR` | where plans and run records are kept (JSON files) | `/state` |
| `LIBRARY` | the library folder's name under the media root | `library` |
| `PORT`, `BIND` | where to listen | `8099`, `0.0.0.0` |
| `PHOTO_JOBS_TOKEN` | when set, `/api/*` needs it in `X-Autolab-Photos-Token` | unset |
| `IMMICH_URL`, `IMMICH_API_KEY` | the Immich server and a key with `asset.read`, `album.read`, `album.create`, `albumAsset.create`, `library.read` and `library.update` | unset |
| `IMMICH_MEDIA_PREFIX` | where the media folder appears inside Immich's container | `/mnt/mahir-personal` |

Who may reach it is decided in front of it (Traefik and Pocket ID). The token is
a second lock so that reaching the container's port directly gets nothing.

## API

`GET /api/status`, `GET /api/job`, `GET|POST /api/plans`,
`GET|PATCH /api/plans/<id>`, `GET /api/plans/<id>/moves`,
`GET /api/plans/<id>/groups`, `GET /api/plans/<id>/items` (Immich), `GET /api/immich`,
`POST /api/plans/<id>/apply` (a delete plan needs `{"confirm": "DELETE"}`), `GET /api/runs`,
`GET /api/runs/<id>`, `POST /api/runs/<id>/undo`, `GET /api/filed`, `GET /api/filed/files`,
`POST /api/filed/move`, `GET /api/browse`, `PUT|DELETE /api/upload`. One job (scan, apply or undo)
runs at a time; a second request gets 409.

## Tests

`python3 -m unittest scripts.test_photo_jobs` runs the real planning, apply,
undo and HTTP code against a throwaway library with `dev/fake_exiftool.py`
standing in for ExifTool (dates from a JSON map) and `dev/fake_immich.py` standing in for
Immich's API.

The link between a Live Photo's halves is the name, not Apple's
ContentIdentifier (which needs real ExifTool to read). A pair renamed apart is
treated as two files.
