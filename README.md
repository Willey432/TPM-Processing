# TPM Processing — drone volumetrics for aggregate sites

TPM Processing is a desktop program for turning RTK drone flights into stockpile inventories and earthwork
quantities:

**images → point cloud / DSM / orthomosaic → stockpile volumes & cut/fill → customer report (CSV, Excel, PDF, map)**

![Stockpiles page](docs/screenshot_stockpiles.png)

It runs on Windows (and Linux/macOS). Photogrammetry is done by the open-source
[OpenDroneMap](https://opendronemap.org) engine. TPM Processing drives it (on this computer, or on another
one such as a desktop at the office), then does all the volumetrics, mapping and reporting itself.

*(The program used to be called Cairn. Everything made with Cairn still opens; see
[Updating from Cairn](#updating-from-cairn).)*

---

## What it does

| Area | Features |
|---|---|
| **Projects** | Every survey in one place, by **customer → site → month**: each month's flight photos, point cloud, surfaces and reports. Select a site to see how each pile changed from month to month; select a survey to compare it with the site's previous one. *New survey…* files a flight in the right folder and links it to last month's survey. |
| **Look** | Rounded cards, a sidebar with icons, the Inter font. **Dark** by default; *View → Appearance* switches to **Light** or **Follow Windows** at once (nothing restarts). Every page has a short **Next:** line saying what to do next. |
| **Photos & processing** | One page, top to bottom. **Photos**: drag the flight's photos (or their folder) onto the page; reads DJI EXIF + XMP (GPS, altitude, gimbal, **RTK fix status and σ accuracy**), flags float/single solutions, mixed cameras and nadir-only flights, estimates GSD, and draws the flight path colored by RTK status. **Survey date**: read automatically from the date the drone stamps on every photo; it sets the report month (typed in only if the photos carry no date). **Ground control points** (optional): import the surveyed coordinates (CSV/TXT, PNEZD/PENZD/NEZ/ENZ, any EPSG coordinate system); the checkerboard targets are **found in the photos automatically**; check the marks photo by photo, click to move one or to mark a target that wasn't found; a `gcp_list.txt` goes to ODM. **Point cloud settings**: quality preset, Advanced for resolutions, DTM, GPS accuracy, extra ODM options. **Process on**: this computer or any processing server, each with what it is running and waiting on, and how long this survey would take there, when it would start and finish. Estimates start as a rough guess and learn each device's speed from finished runs. |
| **Processing** | OpenDroneMap via **Docker**, a **native install**, or a **processing server**: your desktop, reached from anywhere (with [Tailscale](https://tailscale.com)), processes the big sites while the laptop is closed. Presets from Draft to Maximum; DSM/DTM/ortho resolution; GPU; ground control points; crop to flight boundary; live log and progress; resumes interrupted runs and uploads. Or **load** results you already have: a **point cloud** made before (LAS/LAZ/XYZ, by this program, ODM, Pix4D, DJI Terra…), an ODM/WebODM folder, or DSM/DTM/ortho GeoTIFFs. |
| **Stockpiles** | 2D map, 3D, or both. Draw toes on the orthomosaic/hillshade/elevation map **or in 3D** on the surface or the point cloud, where the toe is easier to see; edit vertices in either. With **Edit toe** on, click the ground just outside the selected pile to take its toe out to there, and keep clicking around it for a pile that stops short of the toe. **Detect piles** by clicking one or dragging a box over several (buildings, vehicles, trees, brush and berms are left out), **turn the map** to any angle, measure distance/area, live elevation readout. Piles are numbered 1, 2, 3… and labelled on maps and in reports by number and material ("3 Concrete Sand"); a Name column appears only when you give a pile a name of your own. Per-pile material, colour and base method. Volume, tonnage, ± uncertainty, footprint, max height, toe roughness, and warnings (data voids, rejected toe samples, volume below base…). The uncertainty and the warnings are for you while you work: they never appear on the customer's reports. |
| **Month to month (3D)** | The site's surveys on a **month strip** at the bottom; two of them laid over each other in 3D with a **split you slide** across the view: the earlier month left of it, the later month right of it. Turn and zoom the view and the split stays where you put it. Click a month to compare it with the one before (Shift+click picks the earlier side), ◀ ▶ step through the months. Photo colours, or **height colours on one scale for both months** so a change in height shows as a change in colour. Uses each survey's point cloud, or its surface and photo map when it has none. |
| **Pile changes** | Finds this month's piles from last month's: names, materials and colours carry over; piles that **grew, shrank, moved, split, merged, appeared or were used up** are listed with their volume change. The old toe is kept while the pile still fits inside it. |
| **Base methods** | Chosen per pile from the **Base (toe)** drop-down under Selected pile (**All piles** applies it to every pile, and new piles follow): Automatic (plane or toe surface per pile) · **median of the toe's ground points** (level) · **mode of the toe's ground points** (level: the elevation most of the toe sits at, so a few low or high spots don't move it) · best-fit toe plane · toe TIN (triangulated toe) · lowest toe point · highest toe point · fixed elevation · reference surface (prior survey of the empty pad or the DTM). Equipment parked on the toe line is rejected automatically. A level base on ground that slopes more than 0.3 m along the toe gets a warning. |
| **Cut / fill** | Survey vs **LandXML design TIN** (with optional re-projection from e.g. State Plane), vs a **flat design grade**, or vs an **earlier survey** (monthly change). Boundary, grid cell, on-grade tolerance, per-stockpile regions. Red/blue depth map, depth GeoTIFF export. |
| **Reports** | One click → **CSV** (opens cleanly in Excel, with header block, totals and inventory by material), formatted **Excel** workbook with the map embedded, customer **PDF** (summary tiles, color-coded map, table, method & accuracy notes, your logo), and a standalone **PNG map**. US (ft, yd³, tons) or metric. Optional $ inventory value. |
| **Processing queue** | Surveys sent from Photos & processing wait in a column per device (NodeODM / ClusterODM servers), in the order they will run, each with an **estimated finish time** that adds up everything ahead of it, learnt from each server's finished runs. Reorder with ▲/▼ or move a survey to another device. Survives restarts and lost connections. Finished surveys land in Projects and on the **Status** board. |
| **Check & export** | Checkpoint comparison (PNEZD/PENZD/NEZ/ENZ files) with RMSE/mean/std; **contour maps** (PDF/PNG: lines at a regular step, bold index lines with their elevations, drawn from the bare ground, for quarries and pits); contours to DXF/GeoJSON; pile boundaries to DXF (3D toe lines), GeoJSON and KML. |

Sample deliverables generated from the demo project are in [`sample_output/`](sample_output).

Try it without flying: **File → Open demo project** builds a simulated quarry with seven piles of
exactly known volume, an earlier survey, a design pad and checkpoints.

---

## Installing on Windows

### Giving TPM Processing to someone else (one installer file)

On your computer, double-click **build_installer.bat** (once `setup_windows.bat` has been run there). It builds
the program and makes **`dist\TPM-Processing-Setup-<version>.exe`** (it installs the free Inno Setup for itself
the first time). Give people that one file: they run it, click **Next**, and open TPM Processing from the Start
menu or the desktop. No Python, no administrator rights; a newer setup installs over the old one and keeps
their settings and projects.

To process photos on their own computer they need no Docker either: the first time they press **Start** (or
**Photos & processing ▸ Advanced ▸ Set up processing on this computer…**), TPM Processing offers to download
and install OpenDroneMap for Windows (a few GB, 10–30 minutes, once). Or they send their surveys to your
processing server (with Tailscale, the server shared to their account).

1. Install **Python 3.12** from python.org and tick **"Add python.exe to PATH"**.
2. Copy this folder to your PC (e.g. `C:\TPM Processing`) and double-click **`setup_windows.bat`** (once).
3. Start the program with **`TPM Processing.bat`**, or double-click **`create_shortcut.bat`** once to put a
   *TPM Processing* shortcut on your desktop that opens it without any black window.

To make a standalone `TPM Processing.exe` you can copy to other PCs, run `build_windows.bat` after setup
(output: `dist\TPM Processing\`).

### Updating from Cairn

The program used to be called Cairn. After updating:

* Your **settings, library folders, recent files, processing servers and batch queue carry over**, and the
  folders made under the old name keep being used (e.g. `Documents\Cairn Surveys`, `Documents\Cairn Batch`).
  Keep those folders where they are: surveys link to last month's survey by its path.
* Projects saved as **`.cairn` files still open** and show on the Projects page. New surveys are saved as
  **`.tpm`** files.
* Run **`create_shortcut.bat`** again: it puts a *TPM Processing* shortcut on the desktop and removes the old
  *Cairn* one. `Cairn.bat` and `cairn\gui\page_view3d.py` (the old 3D page) can be deleted.
* Keep the program's folder where it is (its `.venv` and the shortcut depend on it). The folder's name doesn't
  matter.

### Installing the photogrammetry engine (pick one)

* **Docker (easiest):** install [Docker Desktop](https://www.docker.com/products/docker-desktop/)
  (WSL 2 backend). TPM Processing runs `opendronemap/odm` for you; the first run downloads it (~2.5 GB).
  Docker gets half of the PC's memory by default; for big sites give it more in `%USERPROFILE%\.wslconfig`
  (e.g. `[wsl2]` `memory=56GB` `swap=16GB` on a 64 GB PC), then restart Docker Desktop.
  An NVIDIA GPU can be used with the *Use NVIDIA GPU* option.
* **Native:** install ODM for Windows from the
  [ODM releases page](https://github.com/OpenDroneMap/ODM/releases) and point *ODM folder* at it.
* **Processing server:** another computer does the processing; see
  [Processing on another computer](#processing-on-another-computer-laptop--desktop).

**Hardware guide:** 16 GB RAM handles ~200 images at the Volumetric preset; 32–64 GB for 500–1,000;
128 GB for ~2,500 (or let the batch queue split the site). Processing time is roughly 1–3 hours per
500 images on a modern 8-core CPU. These are planning estimates: time a real site on your hardware.

---

## Status and reports to send (nothing missed)

* After processing, **Photos & processing** asks what the point cloud is for: **Stockpiles**, **Cut / fill**
  or **Contour map**, and opens that page. (Unset: Site Maps surveys count as contour maps.)
* **Contours** page: the **Contour lines** card (step or *Auto*, index line every, draw from, background,
  elevation on every line) redraws the preview as you change it, and the same lines go into the PDF map
  and the DXF / GeoJSON exports. The preview shows the **Page** as it will print or just the **Map**;
  scroll to zoom where the mouse is, drag to move around, double-click (or *Fit*) to see it all; zoomed
  into the Map, what's on screen is drawn again in finer detail. *Save contour map* puts the PDF in the
  survey's Report folder. Also checkpoint accuracy and stockpile boundary exports.
* **Check & export** lists the finished reports (stockpile, cut / fill, contour map) waiting to go out to
  customers.
* **Find piles ▸ In an area**: drag a box over the piles (over the whole site for all of them). In the review,
  click a pile's outline to add it; piles you don't pick are not added. Cancel stops a search.

* **Status** (first page) puts every survey on a board by what it needs next: *In the queue* (photos not
  processed yet, waiting, or processing), *Needs measuring* (point cloud done: stockpiles, cut/fill,
  contours…), *Needs report* (measured), *Ready to send*. Click a survey to open it on the page where that work is done.
* On **Stockpiles**, press the blue **Stockpiles done** once every pile is checked (a cut/fill or contour job
  moves on when its report is exported). Piles the processing server found
  by itself count as not checked until then.
* **Report ▸ Export** saves the report into the survey's own *Report* folder (no folder to pick). The
  survey's date card on Projects shows its stage and report files (right-click to open them).
* **Check & export** lists finished reports, newest first: open one, send it, then **Mark as sent**.

## Who did what (sign in)

* Sign-in is **switched off for now**: TPM Processing opens straight away and credits work to the last person
  who signed in on that computer, else its Windows user name. **File ▸ Switch user** signs someone in.
  (Set `REQUIRE_SIGNIN = True` in `cairn/gui/signin.py` to ask every time again.)
* With sign-in on, pick your name and enter your password (**New person** adds
  someone). The names and passwords are kept in the projects folder (`.tpm-users.json`, passwords stored
  only as salted hashes), so every computer, phone and tablet shares them.
* Each survey keeps a **history**: processing started and finished, piles changed, *Stockpiles done*, each
  report made and when it was sent, with who did it and when. Status cards and Projects date cards show the
  last step ("Report made · Sam · today 2:40 pm"); right-click a survey ▸ **History…** for the whole list.
  **Check & export** shows who made each report and who sent it.
* Switch person or change your password from your name at the bottom of the sidebar (or the File menu).

## Every device sees every run

The **Status** board and the **Processing queue** on every computer show every survey being processed,
wherever it was started and wherever it runs, with its progress, who started it and when it should be done.

* Each computer sends how its runs are going to the processing server (every few seconds), and reads every
  other computer's back from it. Nothing to set up: it uses the processing server already in the
  **Processing queue** (its address and token).
* Everything the server's NodeODM is running or holding shows too, even a survey sent from a computer with
  an older version: its site and date, and which computer sent it. Clicking it says where it is processed.
* Runs that belong to another device are shown with a dashed outline: move or cancel them on the device
  that sent them. A run that hasn't updated for five minutes says *not heard from*, e.g. when the laptop
  that was uploading went offline.

## On your iPhone or iPad

Measure piles and make reports from a phone or tablet. Point clouds are still made on your computers;
the phone works on the processing server's projects folder through the server.

1. On the processing server (where the projects folder is), run `processing_server.bat` (once as
   administrator, so your own devices get through its firewall). It serves the phone version on port 8765,
   now and whenever Windows starts; `processing_server.bat web` shows the address to open, e.g.
   `http://DESKTOP:8765`.
2. On the iPhone or iPad, open that address in Safari. Away from the office, turn on Tailscale first.
   *Share ▸ Add to Home Screen* makes it an app icon.
3. Sign in with the same name and password as on the computers.

What you can do there, in the same look as the desktop program (light or dark, from your name):

* **Status** board, **Projects** (customer ▸ site ▸ section ▸ date) and **Check & export** (open the report
  files, **Mark sent**).
* Open a survey: the orthomosaic map with the piles, volumes and weights. Pinch to zoom, drag to move.
* **Find piles**: **tap a pile** to find it (it is picked to add), or **drag a box with one finger** over
  several and tap the ones to add; tap or drag again to find more, then *Add*. **Two fingers** pinch to zoom
  and move around the site while finding. A pile found where one is already outlined (a rough box drawn round
  it) shows blue: tap it and *Outline again* to give that pile the outline found (its name, material and
  history stay). **Draw**: tap around a pile's foot.
* Tap a pile to rename it, set its material, **Edit outline** (drag points; tap a small dot to add one) or
  delete it. Volumes are worked out again on the server.
* **Delete points** while editing an outline: tap the points to select them (they turn red), or tap two
  and *Between* to select every point between them the shorter way round, then *Delete points*. The same
  works in 3D. *Save outline* keeps the change.
* **Elevation** (on the map, and with the menu hidden) colours the ground by height instead of the photo, from
  dark blue (lowest) to yellow (highest), with a scale in feet or metres. It makes a pile's foot and the
  ground round it easy to see in 2D while you find piles or edit a toe. Tap it again for the photo. The
  laptop and server apps have the same view on the Stockpiles page: *Background* → *Elevation*.
* **Hide menu** (on the map, and in 3D): just the map and three buttons, **Find stockpiles**, **Edit toe**
  and **Delete stockpile** (tap a pile first for the last two). ☰ brings the menu back; the phone remembers
  which you used. In 3D, Find works the same way (tap, one-finger box, two fingers to move and zoom), and a
  tap on a pile selects it.
* **Stockpiles done** and **Make the report** (PDF, Excel, CSV and map into the survey's *Report* folder).
* Everything is recorded in the survey's history under your name. If the survey is open on a computer,
  the phone tells you who has it, and only looks unless you choose *Edit anyway*.

Keep it on your own network and Tailscale: don't forward port 8765 on your router. Cut / fill and contour
maps stay on the computers for now.

### Send a flight's photos from your phone

Open the web address, tap **Send photos**, pick the customer, site, section and
quality, then **Choose the flight's photos…**. Pick them in the **Files** app
(Browse), not the Photos app: Photos strips the GPS, and the server refuses
photos without it. Keep Safari open; the screen stays awake while it uploads.
If the upload stops, choose the same photos again and it carries on where it
left off. The server then processes them on its own NodeODM and puts the
results in Projects by itself, so every device sees them.

### A run that comes out upside down

Now and then OpenDroneMap's fast alignment builds a site upside down: the 3D view shows two ground
planes far apart (about twice the flight height) and the orthomosaic is blotchy. The program spots this
in the run's log ("flipped Z-axis") before using the results, and processes the photos once more with
the slower, careful alignment (`--sfm-algorithm incremental`) by itself: from the Processing queue, and
on the server for photos sent from a phone.

Since 0.47.1 every run uses the careful alignment from the start, so this shouldn't happen any more;
runs take somewhat longer than with the fast alignment.

### Updating the server from far away

You don't need to be at the server to update it. Download the new
TPM_Processing_update_N.zip, then either:

- **Laptop:** Processing queue > Devices and servers > pick the server > **Update server…** and pick the zip.
- **Phone:** tap your name (bottom menu) > **Update the server** > **Choose the update…** and pick
  the zip in Files.

The server waits until it isn't busy, keeps a copy of the files the update replaces, installs it,
and restarts (about a minute). Surveys already processing in NodeODM carry on. If the new version
doesn't start, the server puts the old files back and restarts the old version, so you can't be
locked out. Updates are accepted only from signed-in people or computers with the server's token,
over your own network or Tailscale.

The server has to have been started by processing_server.bat (or at sign-in), not only by the
TPM Processing window. Version 0.39 itself has to be installed on the server by hand once; every
update after that can be sent this way.

### How Find piles finds a pile

What counts most comes first:

1. **Slopes and the ground level.** From each top it walks down the pile in every direction until
   the slope eases off at the bottom, or the ground starts to rise again. If a walk stops on a bench part
   way down, it goes on down to the ground. A bench means the toe is clearly higher than the pile's other
   toes and the ground keeps falling just past it. On rough or rutted ground, a toe no higher than the
   others stays where it is. The toe is at the bottom of the bend, where the pile's steep face meets flat
   ground at ground level.
   * **An outline fits the ground** when its toe is on the ground all the way round and nothing inside it is
     flat ground. A pile can sometimes be read two ways: the whole pile or only the part clicked, or what a
     close look finds and what a wider look finds. The reading that fits the ground better is kept.
   * **On a raised yard** (a pad with a bank down to lower ground, or a ramp or road beside it), the ground
     level is the yard. A pile there is measured from the yard around it. Its outline goes down to its toe on
     the yard, not part way up the pile where the yard's bank or a ramp begins, and not out over the yard.
   * A search over an area or the whole site also looks for piles on a ground level about as wide as a pile.
     So piles beside a plant, a building or a ramp on the yard are each found on their own.
2. **Colour, texture and shadows make sure.** The photo map never adds to a pile; it only confirms what the
   slopes found, or takes away what is clearly something else:
   * Flat ground at ground level round the foot of a steep face, which the outline took in but which looks
     like another material (mud, standing water), is taken back off, up to the slope break. A gentle skirt
     of the pile's own material stays. Without a photo map, nothing is taken off this way.
   * Anything else at the foot that looks like another material is left out. A pile usually has one or two
     looks, its sunlit side and its shaded side. So a pile half in shadow is one pile wherever it is tapped,
     and something else at its foot is left out whether the tap was in the sun or the shade.
3. **Straight lines and walls tell a bunker.** A straight, near-vertical face standing above the pile is a
   wall. The outline's points sit just inside the face, and the volume is measured straight down at the
   face. The ground at the open front sets the floor (see *Bunkers and walls* below). A wall must be seen
   standing: along its line the surface drops at least about half a metre within a metre. So the straight
   steep side of a dozed pile, or a row of stones along it, is not taken for a bunker's wall.
4. **A tree's branch over the toe.** Where a tree's leaves (green in the photo map, 2 m or more above the
   ground) hang over the outline, the outline there followed the leaves, not the toe. It is replaced by a straight
   line between the two points either side of the branch, just outside the leaves, where the toe is on the
   ground. That line is the pile's assumed toe (dashed white). The volume is measured to it, with the pile
   under the leaves worked out from what can be seen (see *A toe hidden under a tree*). Grass or a low bush
   at the foot is no tree.
5. **Is it a pile at all?** A pile stands on the ground on its own. When a search over an area or the whole site
   finds a mound, it is left out (shown as not a pile, with the reason) if:
   * **higher ground is on most sides of it.** Half or more of the ground 1 to 6 m outside it stands a metre or
     more above its foot. Then it is a bank or the foot of a slope. A bunker's walls, and what is heaped in the
     next bay, don't count as higher ground.
   * **it is a long, narrow, low bank: a berm** along a road or the edge of a yard. It is at most 14 m wide,
     at least three times as long as it is wide, and at most 4 m tall.
   * **it is trees or brush.** At least an eighth of it is clearly greener than the survey's own bare ground,
     and some of that green stands up off the ground more steeply than any pile's face. Weeds lying flat on an
     old pile leave it a pile.
   * **its surface is lumpy like brush, with a tint of colour or green.**
   * **it is small and off the level:** under 100 m² with its toe mostly off level ground (a hump on a slope,
     a stump).
   * **it is green brush on a hillside:** a tenth or more of it is brush-green and the ground round it slopes
     more than 4°.

   A big box (a whole yard or site) can hold hundreds of humps. Each one's rough outline is checked first.
   Trees, brush, buildings and equipment are measured last, so they don't use up the search before the piles
   are reached. Every hump that might be a pile is measured properly (up to 120 of them), not just the tallest.

### Bunkers and walls

**Piles in bunkers: straight on three sides.** A pile pushed into a bunker (two side walls and a back wall,
one open face) is outlined straight along its three walls, just inside them, with its natural toe kept only
across the open face; its volume is measured straight down at the walls, from the ground at the open face
carried back under the pile. Bunker walls are often lower than the pile heaped over them, and the surface
rounds them off: they show only as thin straight ridges, mostly where the bunker is empty past the pile. They
are found as those ridges (a side wall seen only in part runs on square to the back wall), and the bunker is
kept with the pile, drawn as a heavy grey line along its walls.
* **Find piles** squares a pile to its bunker by itself when it finds the three walls.
* For a pile already outlined: right-click it ▸ *In a bunker* ▸ *Square it to the bunker's walls* (desktop),
  or *Square to its walls* in the pile's card (phone).
* Where the walls can't be seen (buried, or too low): *Click the bunker's walls…* (desktop) or *Tap the
  walls…* (phone): the open end of one side wall, the back corner along it, the other back corner, then the
  open end of the other side wall.
* *Not in a bunker* takes the walls off (the outline stays as it is).

Two bunkers side by side are two piles, even when the next one is filled almost to the top of the wall
between them: where a wall's face can be seen along part of it, the wall is followed on along its line
(its top still a ridge, or a step) and the two are never taken for one pile across it. (Before, the lower
pile was taken for part of the taller one next door, and a box dragged round it alone found nothing.)

A pile pushed into a concrete bunker has its outline along the wall tops, metres above the floor it stands
on, so a base made from the outline loses a large part of the volume. **Automatic** now notices when much of
an outline (15% or more) sits well above the ground just outside it (on bunker walls, or against a
structure) and measures that pile down to **the ground around it** instead: the yard level at the bunker's
open front. Ground readings well off the yard's general level (a ditch or drain beside the bunkers, a road
below a back wall) are left out. Only the ground straight out of the opening counts: stretches of the
outline on a wall, or behind one where the land rises (a ramp, a bank, another level), are treated purely as
the pile's edge, and the floor under the whole pile is carried in from the open side. This works the same
for a pile against one wall, two walls (a corner) or three (a bunker). An outline that sits above the
ground all the way round has no opening; that is a toe drawn up the pile, not walls, so it is measured as usual.

Against a wall the outline's points sit **on the pile, just inside the wall's face** (about 0.3 m in), never
on the wall's top or its edge; **Find piles** draws them there, and the toe check shows them brown ("on a
wall"), not as points to move. The wall is used only as the pile's side: the volume is measured straight
down at the face, from the pile's height at the outline to the floor carried in from the open front. A face
only counts as a wall where it stands above the pile beside it; a steep face the pile itself stands on (a
loader's cut) is the pile's own edge. Tapping a pile against a wall with a ramp or higher ground behind it
finds the pile, not the ramp: an outline that misses the spot tapped is never the answer. Toe points on a wall show brown ("on a wall or structure") and are not
flagged to move. (The outline on the wall tops still includes the walls' own concrete inside it: draw it
along the walls' inner faces for the closest volume.)

### One material: the outline stops where the material changes

A stockpile is one material, so **Find piles** also looks at the photo map: it learns the pile's own colour
and texture from well inside it, and where the ground at its foot looks different (another material, a
concrete pad, fill, grass), that part is left out of the outline, even where the shape alone runs on. The
suggestion says how much it left out. Works when the survey has its photo map.
Shadow is not another material: in a wall's or a pile's shadow the same material is darker and bluer but
keeps its grain, so shadowed parts stay in the outline (a darker, smoother patch is still left out). The
pile's look is learnt in the sun and in the shade, so a pile can be tapped on either side. It is never
learnt from ground the outline only reached by going on down past a bench.

**Where the sun was.** From the time the photos were taken and where the site is, the app works out where
the sun was during the flight, and from the surface, where every wall, pile and machine cast its shadow. It
checks this against the shadows in the photo map: the drone's clock has no time zone and may be wrong, so
when the photos' time doesn't match, the sun is found from the shadows alone (and on an overcast day, with no
clear shadows, nothing is assumed). Detection then excuses a dark patch as shadow only where a shadow falls
(or right at its edge): a dark patch in full sun is another material and is left out of the outline. This is
worked out once per survey (a few seconds) the first time piles are found.

### Moving the outline in 3D on the phone

In a pile's 3D view, drag the outline's points over the surface (one finger elsewhere turns the view, two
pinch and move). **Save outline** keeps the change and works out the volume and the toe check again;
**Undo** puts it back.

### Piles touching each other: one pile or two, and measured from the ground

Where two piles run into each other, the outline between them sits up on the material, and a base made from
the outline's points cuts the volume under that line off. A pile touching another is now measured down to
**the ground around the piles** (base "Ground around the pile"): the yard just outside the outlines, leaving
out the other piles, vehicles and equipment, so under the dividing line the base is at ground level. The
volume between the ground and the dividing line is split between the two piles along that line. **Automatic**
uses it for any pile within about a metre of another; it can also be picked for any pile. Toe points on the
line between two piles show purple ("on the line to the next pile") and are not flagged.

To decide whether it is one pile or two: on the phone, the pile's card lists the piles it touches with
**One pile with …** (join) and **Split in two…** (tap a line across it, e.g. along the low point between
them). On a computer, right-click the pile in the Stockpiles list: **One pile, not two: join with** and
**Split in two…** (click along the dividing line, double-click to finish). Touching piles' volumes are worked
out again whenever either outline changes.

### 3D and toe points on the phone

Open a survey and tap **3D** (whole site) or a pile's **3D** button. Drag with one finger to turn, pinch to zoom,
two fingers to move. Each toe point of the outline is a dot: green is at ground level, amber is above the
ground (the outline is up on the pile), blue is below it (in a rut or hole). Tap a dot to see how far off it is.
The pile's card lists the counts, and **Move flagged points to the ground** moves them out (or in) to where the
ground is and works out the volume again. The ground is judged from a plane fitted to the yard just outside the
pile; points within 0.15 m (about half a foot) count as at ground level. Flagged points also show on the map.
The check is kept until the survey changes, so opening 3D again is instant.

## Three pieces: Server app, laptop app, web portal

| Where | What to install | What it does |
|---|---|---|
| The processing PC | **TPM-Processing-Server-Setup-<version>.exe** | Tray icon by the clock, no window. Starts with Windows; runs processing (NodeODM in Docker), shares the projects library with laptops, serves the web portal, brings finished runs in, updates itself. |
| Laptops / other Windows PCs | **TPM-Processing-Setup-<version>.exe** | The full program: projects, piles, reports, sending surveys to the server. Updates itself. |
| iPhone, iPad, Android, Mac | nothing | The web portal: open the server's address in the browser (tray icon > *Addresses for phones and tablets*); Share > *Add to Home Screen* makes it an app icon. |

Both installers are on the repository's **Releases** page; GitHub builds them for every new version. The
server also needs Docker Desktop (set to start when you sign in).

**Updates:** each installed app checks the newest release every few hours. The repository is private, so
give each one a read-only GitHub token once (github.com > Settings > Developer settings > Fine-grained tokens
> only this repository, *Contents: Read-only*): laptop app *Help > GitHub access token*, Server app tray menu
*GitHub access token…*. The Server app installs an update by itself when it isn't busy; the laptop app asks
first. *Update server…* (laptop) makes the server check now.

**Updating the server from the web portal:** tap your name > **Update the server** > **Check now**. The pop-up
stays open while the server checks GitHub and downloads the new version (with a percentage). If a new version
is ready, an **Install Now** button appears: it installs straight away, even if the server is busy (it says
with what; processing in Docker carries on). The pop-up then follows the restart and says *Updated* with the new
version. If the server isn't busy it usually starts installing by itself as soon as the download finishes.

**Checking for updates on the laptop:** click **Check for updates** at the bottom of the sidebar, under your
name; it shows the version you have. (It is also in *Help > Check for updates*.) A window shows the check
and the download as it comes down, and the rest of TPM Processing keeps working meanwhile. If there is a
newer version, choose **Install now** (it saves your survey, closes, and opens again in about a minute) or
**Later** (it installs by itself the next time you close TPM Processing). A version found by the check every
few hours turns the sidebar button into **Install version …**. On a Mac, if a newer version is out but
GitHub hasn't built its Mac app yet, the window says so rather than calling your copy up to date.

**A survey that starts over near the end:** before 0.60.0, the Server app's check every two minutes that
processing is running could mistake a very busy PC (the last steps, elevation surface and photo map, load it
most) for processing having stopped, and restart it, so the survey started over on the server. The check now
asks processing itself and never removes it while it is there. If the server is ever restarted under a survey,
the laptop's queue says *Started over on the server* and its processing_log.txt notes when. *Restart processing
(NodeODM)* in the tray menu asks first when a survey is processing.

**What a survey is doing now:** on the portal's *Status* page, a survey that is processing says which part
it is on, under its progress: *Reading the photos*, *Aligning the photos*, *Generating points*, *Cleaning up
the points*, *Building the 3D mesh*, *Placing it on the map*, *Making the elevation surface*, *Making the
photo map*, then *Finishing up*. Steps the run's settings skip are not shown. It comes from the processing
log, so it works for surveys sent from a laptop and for photos sent from a phone.

**Pausing and resuming from the web portal:** on *Status*, each survey waiting in a computer's processing
queue has a **Pause** button. A paused survey shows **On hold** and won't start until you press **Resume**,
which puts it back in line where it was. The queue belongs to the computer the survey was sent from (the
laptop, or the server PC's own program), so the portal asks that computer: the button says *Pausing…* until
it does it, within a few seconds while it is on. If it is switched off, it does it when it is next opened.
Only a survey that is still waiting can be paused. One that has started processing can only be cancelled,
on the computer that sent it, because the server would have to start it over.

**Moving the server from processing_server.bat to the Server app:** run the Server setup on the server PC
(it asks for administrator rights once, for the firewall). It takes over port 8765 from the old background
copy and stops it starting at sign-in; NodeODM keeps its token and tasks.

### The archive drive (older surveys and photos)

Server app tray icon > **Archive drive (older surveys and photos)…**: pick a folder on an external drive.
Then, every few hours:
* each site keeps its **newest 3 surveys** (choose 1–12) on the main drive; older ones move to
  `<archive>\Surveys`, in the same customer / site / section / date folders. That folder is one of the
  server's library folders, so laptops and phones still list and open them (while the drive is connected);
* once a survey's point cloud is in, its **photos** move to `<archive>\Photos` and the survey points at
  them there, so *Process again* still works.

Nothing moves while a survey is open somewhere, processing, or changed in the last 3 days, or when the
drive isn't plugged in. Each move copies first and removes the original only once the copy is complete.
*Move to the archive now* runs a round at once.

**Server updates with nobody there.** The Server app installer (0.50.2 and later) adds two Windows scheduled
tasks, "TPM Processing Server Update" (administrator rights) and "TPM Processing Server Start" (normal
rights). When an update is downloaded and the server isn't busy, the Server app runs the first to install it
with no Windows prompt; the second starts the Server app again. Uninstalling removes both. The cost: any
program running under that Windows account could use the update task to get administrator rights without a
prompt. If you don't want that, delete the "TPM Processing Server Update" task in Task Scheduler; updates
then wait for someone to click Yes at the server (the portal keeps running meanwhile).

## Projects: customers, sites and sections

The **Projects** page has your **customers** listed on the left. Click a customer and the right side shows
a card for each of its **sites**. Click a site and you see its three **sections** (Stockpiles, Site Maps,
Other Projects), each with a card for every survey **date** under it. Click a date to see that survey.
**← Back** (or Alt+Left) goes up one level: from a survey to its site, from a site to the customer's sites.

* **New surveys are made on the Photos & processing page** (File ▸ New survey, Ctrl+N): add the
  flight's photos, then pick the customer, site, section and date in step 2 (dropdowns and a calendar).
  If the new photos were flown within about 400 m of a survey already in the library, step 2 fills in
  that survey's customer, site and section for you, with the new photos' own date.
* **Right-click** to add things: an empty part of the page ▸ *New customer…*; a customer ▸ *Add a site…*;
  a customer, site or section ▸ *New survey…*, which opens Photos & processing with the customer, site
  and section filled in (add the photos there). New customers and sites can also be added in step 2 of
  Photos & processing (*＋ New…* in the dropdowns).
* **Delete** (buttons on a customer's, site's or survey's page, or right-click a card) **deletes it from this
  computer for good**: photos, point clouds and reports. It can't be undone, so a code is shown and must be
  typed before *Delete* can be pressed. Only folders inside your projects folder can be deleted, and not the
  survey that's open now.

**📁 Projects folder…** chooses where everything is saved. Inside it, folders follow the same order:

```
<Projects folder>\<Customer>\<Site>\<Section>\<YYYY-MM-DD>\
    <Customer>_<Site>_<Section>_<YYYY-MM-DD>.tpm   the project
    Images\                      the flight's photos (when copied in)
    processing\                  OpenDroneMap's working folder and results
    Results\                     a point cloud / DSM / orthomosaic processed before
    Report\                      reports for the customer
```

Surveys filed before sections existed (`<Customer>\<Site>\<date>`) are listed under **Stockpiles**. Saving a
survey that has its customer and site picked files it there without asking.

**New survey…** asks for the customer, site, section and date, and what you have:

* **Flight photos** – copied into the survey's `Images` folder, then processed on this computer (Photos &
  processing page) or **on your processing server** (see below).
* **A point cloud or results processed before** – LAS/LAZ/XYZ, a DSM GeoTIFF or an ODM folder. A point cloud
  is turned into a surface (DSM) automatically. *File → Open point cloud…* does the same from anywhere.
* **Nothing yet** – just the folder.

It also picks the site's **previous survey**. Standing settings (materials, densities, colours, report
details) come from it, and *Find this month's piles from the previous survey's* finds each pile again: names,
materials and colours carry over, and anything that changed is listed on the Stockpiles page's **Changes**
tab (*grew*, *shrank*, *moved*, *split*, *merged*, *new*, *gone*). Check those piles before sending the report.

Select a **site** to see its history: every pile's volume month by month and the change since last time.
Select a **survey** to compare it with the site's previous survey. To **see** the changes, open **Month to
month** in the sidebar: two months of the site in 3D with a split you slide between them.

---

## Workflow

1. **Projects** – *New survey…* (or **File → Open project / Open point cloud…**).
2. **Photos & processing** – drag the photos in and check that RTK fixed is ~100%; check the survey date;
   add GCP coordinates if you set targets; keep the *Volumetric* quality; pick the device; *Start processing*
   (or *Send to Desktop*).
   Engine, resolutions, GPS accuracy, control points and extra options are under **Advanced**.
   Outputs land in `<survey folder>\processing\` and load automatically. With Docker you can close the
   program while it processes: reopen the project later and it follows the run again, or loads the results if
   it finished in the meantime.
4. **Stockpiles** – choose **2D map**, **2D + 3D** or **3D** in the toolbar (the **3** key switches). In 3D,
   show the surface (photo or elevation colours) or the point cloud, and raise *Vertical ×* to make the break
   in slope at the toe stand out. In 3D, left-drag turns the view and right-drag pans it; if you prefer it the
   other way round, pick **Left-drag pans** in the 3D toolbar (or **View → 3D view: left-drag pans,
   right-drag turns**). The choice is remembered. Ctrl-drag and middle-drag always pan; the wheel zooms.
   * **Draw a pile:** press **D** and click around the toe, on the map or in 3D (double-click, right-click or
     Enter to finish, Backspace to undo a point, Esc to cancel). Drag to turn the 3D view while drawing.
   * **Edit a toe:** press **E**. Drag the points on the map or in 3D; click an edge (map) or double-click the
     ground (3D) to add a point, right-click a point to remove it. Map and 3D edit the same toe, and the volume
     is recomputed after each change.
   * **Delete many toe points at once:** with Edit toe on, click a point (it turns red), then **Shift-click**
     another: every point between them is selected, going the shorter way round the outline. **Ctrl-click**
     adds or takes out one point. Press **Delete** (or Backspace, or right-click a red point ▸ *Delete the
     selected points*) to remove them all; **Esc** clears the selection. With no points selected, Delete
     still deletes the pile (asked first). An outline always keeps at least three points.
   * **Find piles with 🎯 Detect:** press **A**, then click a pile (on the map or in 3D) and its toe is
     outlined and measured. To find several at once, drag a box around them on the map (in 3D, hold
     **Shift** and drag). See [Detecting piles](#detecting-piles) below.
   * **After each Detect click** a window shows the outline found over the photo, with its area and volume,
     and any other way the pile could be outlined (two piles that may be one, a pile running into higher
     ground), each numbered. Click the one that follows the toe (or press its number) and *Use this
     outline*, or press **✕ Not a pile** (N) for a truck, a building or brush. A box or whole-site search
     asks only about piles whose outline is in doubt, one after another; *Keep the suggested one* moves on.
     Both are switched in the *Find piles* menu (*Show me the outline after each Detect click*, *Ask me when
     an outline is in doubt*).
   * **Not a pile** is remembered with the survey: box and whole-site searches leave that spot out from then
     on. *Find piles ▸ Forget the spots marked Not a pile* lets them look there again; adding a pile there
     with Detect also clears the mark.
   * *⟲ From last survey…* finds this month's piles from last month's; *✨ On the whole site* finds every pile
     on the site at once, with no settings to change: it measures each pile the way a Detect click would, then
     looks again from every hump no outline covers yet, so a small pile beside a big one is found too (piles
     from about 0.75 m / 2.5 ft tall and 10 m² / 110 ft² up; click smaller ones). It skips the piles already
     outlined and the spots marked Not a pile. It uses all but one of the computer's cores and takes a
     minute or two on a big site. Set each pile's material; the default **Toe TIN** base suits most piles.
   * **Zoom to pile** (under the Selected pile box) is on or off: when it is on (filled, with a ✓), the map
     and the 3D view zoom to each pile you select; when off, they stay where they are. Right-click a pile
     ▸ *Zoom to* zooms once either way.
   * **Colours:** each material has a colour (Project → Materials & densities, click the swatch), and any
     pile can have its own (*Colour* in the Selected pile box, or right-click the pile in the table). The
     same colours are used on the map, in 3D, in the PDF/Excel reports, the report map's colour key and the
     KML export, so customers can match "the yellow pile" on paper to the yard.
   * **Elevation background:** colours are *equalized* by default so the small differences on a flat yard
     show up. Click the elevation legend (or *Colours…* in the map toolbar) to change the stretch, the
     colour scale (Viridis, Cividis, Blue, Gray), the relief shading, or to remove the site's overall tilt.

   ![Drawing a pile in 3D on the Stockpiles page](docs/screenshot_3d.png)

5. **Cut / fill** – choose a LandXML design, a flat grade, or last month's DSM; optionally draw a boundary.
6. **Report** – enter customer details, choose units and map style, *Export report…*.
7. **Check & export** – import checkpoints to document vertical accuracy; export contours/boundaries for CAD.
   **Contour map (PDF/PNG)…** makes a printable contour map of the site: contour lines every few feet
   (**Auto** picks a step that suits the site's height, about 25 lines top to bottom) and a bold **index line**
   every 5th line with its elevation written on it, so benches, faces and the pit floor stand out. It is drawn
   from the ground surface (DTM) when processing made one, so trees, buildings and machines don't clutter it
   with little rings; pick *Surface (DSM)* to draw everything the drone saw. Backgrounds: elevation colours,
   the photo, shaded relief or plain; Letter or Tabloid pages.

### The base under each pile

The base (the ground under a pile, worked out from its toe line) is **chosen automatically for each pile**:
a best-fit plane where the ground around the pile is even (it smooths out stones and small bumps on the toe
line), otherwise a triangulated surface through the toe that follows uneven ground. The Selected pile
panel and the report say which was used. Piles measured before keep the base they had.

### Detecting piles

**Auto-detect** (*Find piles*) searches the whole site, then shows every pile it found, one at a time over
the photo, before anything is added. For each one choose **Add** (A), **Skip** (S), or **Not a pile** (N),
which also leaves that spot out of later searches. *Add all* / *Skip all* set them all at once. Nothing
is added until you press **Add N piles**. The same window opens after a box search with 🎯 Detect.
The search works on every core of the computer at once, and finds the same piles on any computer (the server
and a laptop agree, however many cores each has).

A pile's toe can be fixed in that window before it is added: **drag its white points**, **click the ground
just outside the pile** to take the toe out to there, and **right-click a point** to remove it. Its volume
and area are measured again as you go, an edited pile is added, and *Undo toe changes* puts the toe back
the way it was found.

**🎯 Detect** (Stockpiles toolbar, second row, or the **A** key) finds only the piles you point to:

* **Click a pile** and its toe is outlined and its volume computed. The click can be anywhere on the
  pile, even near its toe. Piles that touch are split along the low line between them, and a pile pushed
  up against a wall or a bench face stops where the higher ground starts.
* **The outline stops at the floor.** Detect walks down the pile from its top in every direction to where
  it meets the ground (its slope eases off, or the ground rises again; past a bench part way down, on down
  to the ground) and measures the pile from the ground right around it, so ruts, tracks and uneven ground around the pile are left out. Clicking ground
  that is only uneven says so instead of adding a "pile". A big pile dozed flat on top (tracks all over it)
  is outlined whole, wherever on it you click.
* **Save a sample…** (on the *Find piles* row) saves the part of the site the map shows now, with its pile
  outlines and the photo, as one small zip file. If Detect gets a pile wrong, zoom in on it and send that
  file in with a screenshot, so the fix can be checked on the real survey.
* **Drag a box** around several piles: every pile whose top is inside the box is outlined (the whole
  pile, even where it reaches outside the box). In 3D, hold **Shift** and drag. On the map, **Ctrl-drag** or
  middle-drag pans while Detect is on. **Esc** leaves the tool.
* **What is not a pile is left out.** Every outline found is checked on a fine grid: a stockpile's
  sides stand at its angle of repose (20–35°), it has no near-vertical faces except perhaps a loader's
  face on one side, and it is smooth at the scale of a metre or two. So trucks, buildings and machines
  (vertical sides all round), trees, brush and rubble (rough, or green in the orthomosaic), rises in the
  ground (sides too gentle), berms (long, thin and low) and anything under 1 m (box) or 0.75 m
  (whole site) tall are left out. Grey rip-rap is rough too, but stays a pile. Nothing is drawn on the
  map for what is left out. If something really is a pile (for example material in a bin
  with walls), click it with Detect: you are asked whether to add it anyway.
* **Clicking a pile that is already outlined** offers to give it the new outline; its name, material and
  base method stay. A detected pile never overlaps the piles already there.
* A pile that runs off the edge of the survey is added with a note in the status bar: only the part that
  was flown is measured.
* New piles are called *Pile 1, Pile 2…* with material *Unassigned*: rename them and set the material in the
  table or the Selected pile box. Delete a wrong one with the **Delete** key.

Where two piles touch, or a pile leans on a wall, the Toe TIN base runs along the line where they meet, so
those volumes come out a little low (5–20%); for those piles choose a different base method, or draw the
toe by hand.

![Detecting piles: a box dragged over the yard; the piles in it are added, everything else is left out](docs/screenshot_detect.png)

### Turning the map

The 2D map can be turned so the site sits the way you know it (along the haul road, the bench, the
fence line). Use **↺ / ↻** in the map toolbar (15° a step, or the **[** and **]** keys), or type an angle
in the box between them. While it is turned, a north arrow shows in the top right corner: click it, or
**North up**, to put north back at the top. Every tool works on the turned map (draw, edit, measure,
Detect); a box dragged with Detect is square to the screen, so it is turned on the ground. The angle is
saved with the project and used on the Cut / fill map too.

![The map turned 30°: north arrow at top right, piles found with a box on the turned map](docs/screenshot_rotate.png)

### Getting accurate volumes with a DJI RTK drone
* Fly with an RTK fix the whole mission (D-RTK 2, NTRIP, or a network RTK service).
* 70–80% front / 65–75% side overlap; 60–90 m AGL for 2–3 cm GSD.
* Add an **oblique / crosshatch pass** (gimbal −60° to −70°) for steep pile faces and highwalls.
* Shoot **3–5 checkpoints** with a rover on hard ground and load them on *Check & export*. With RTK,
  expect 2–4 cm vertical RMSE. If the checkpoints show a consistent offset, add them as GCPs and reprocess.
* Draw the toe slightly outside the pile on clean floor. Don't cut across neighbouring piles: where piles
  touch, use *best-fit plane* or a *reference surface* of the empty pad.
* Calibrate **densities** (Project → Materials & densities) with scale tickets. The defaults are
  typical loose-stockpile values only.
* **Vertical datum:** DJI writes ellipsoidal heights on RTK models. Stockpile volumes are unaffected
  (the base comes from the same surface), but for **cut/fill against a design**, the survey and the
  design must use the same horizontal and vertical datum. Process with GCPs in the design coordinate
  system, or set *Design EPSG* so the LandXML is re-projected.

---

## One library for every computer (the server as your cloud)

The processing server keeps the **projects library**: every survey, surface, pile and report. Every
computer has every survey in its **Projects** page, whichever computer made it.

1. **On the server:** run `processing_server.bat` once more after updating, the first time **as
   administrator** (right-click ▸ *Run as administrator*) so its firewall lets your computers in. It shares
   the library on port 8765 (the same as the phone version), now and every time Windows starts. The server's
   own TPM Processing shares it too while it is open.
2. **On every other computer: nothing.** Each one finds the library on the processing server in its
   **Processing queue**, with the same address and token it sends surveys with, at the office or anywhere
   with Tailscale. No Windows sharing or sign-in.

Then:

* Each computer keeps a copy of the library, brought in step every 45 seconds and right after a save.
  Projects, piles, reports and other small files come down by themselves. **Surfaces, photo maps and point
  clouds come down the first time a survey is opened** (with a progress bar), and again only when they
  changed. A survey opened before keeps working when the server can't be reached.
* **Surveys this computer already had are copied into the library by themselves**; this computer's own copies
  stay where they were as a backup, and are no longer listed. New surveys are saved straight into the
  library and go up to the server.
* The photos and the processing folder stay on the computer that processed the survey; everything you need
  to open, measure and report on a survey goes to the server.
* If a survey was changed on two computers before they caught up, the server's version is kept and this
  computer's is put aside in `.tpm-conflicts` in its copy of the library. A survey deleted on one computer
  goes into the server's `.tpm-trash` folder (not deleted for good), and off the others.
* If a survey is already open on another computer, you're told who has it open before opening it, so two
  people don't overwrite each other's changes. **Closing TPM Processing saves your changes by itself.**

### Every computer can measure every survey (results for everyone)

Whichever computer sends a survey to the processing server, its results end up in the library, so every
computer can measure its piles:

* The run on the server says which survey it is for (its place in the library).
* The computer that sent it brings the results in first, as before, and they go up to the server with the
  rest of the survey. If it hasn't within **30 minutes** of the run finishing (laptop closed, or its copy
  didn't come up), **the server brings them into its library itself**: the surface, photo map and point
  cloud, the quality, and the piles measured on them. Every computer gets them from there. Once the library
  has a run's results the server deletes the run from its NodeODM to free its disk.
* **Get results from server** (on a survey's page in **Projects**, and in its right-click menu) asks for a
  survey's results now, on any computer: the server brings them in at once and they come down. A computer
  that doesn't use the server's library downloads them from the server's NodeODM itself.
* How long each run took is kept with the survey: on its card in **Projects**, and in the **Finished** column of
  the **Processing queue** (the latest ten).
* A run that runs out of memory is sent once more by itself with lighter settings (fewer steps at a time, a
  lighter mesh for the photo map).
* The server keeps finished runs for 14 days. A survey whose results weren't brought in by then, or one sent
  before version 0.36 whose run is gone, has to be processed again.

If a computer doesn't show the server's projects, the **Projects** page says why under its title, and
**Projects ▸ 📁 Projects folder… ▸ Check the connection to the server's library** checks each server it
knows (Processing queue, and the one on Photos & processing) and says what to do: update and run
`processing_server.bat` as administrator on the server (it shows *Library: TPM Processing 0.34.x is sharing
this PC's projects* when it works), fix the token, or connect Tailscale. Every library folder on the server is
shared, not only the first.
Sharing the server's folder in Windows (**Projects ▸ 📁 Projects folder…**) still works too, but isn't needed.

## Processing on another computer (laptop → desktop)

A desktop PC makes the point clouds for the big sites; you make the reports on the laptop. Start a survey on
the laptop, wherever you are: the photos are sent to the desktop, it processes them, and the point cloud,
surfaces and piles come back into that survey on the laptop when they are ready.

**On the desktop (once):**

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/). In its Settings → General,
   tick *Start Docker Desktop when you sign in*. (The server script gives it most of the memory; see 4.)
2. Copy the TPM Processing folder to the desktop (or just `processing_server.bat`). Right-click
   **`processing_server.bat` → Run as administrator**. It starts the processing server (NodeODM, with the
   NVIDIA GPU if there is one), lets your own computers through Windows Firewall, and shows the **address**
   and **token** to enter on the laptop. It starts again by itself whenever Docker Desktop starts.
3. After Windows restarts for an update, sign in once so Docker Desktop starts.
4. **Every survey gets the whole PC.** The server processes one survey at a time (the others wait their
   turn), and OpenDroneMap uses every CPU thread for it. Each time the server starts it also: lets Docker
   (WSL 2) use every CPU thread and all but about 6 GB of the memory (`%USERPROFILE%\.wslconfig`; Docker
   on Windows only gets half the memory otherwise), sets the **High performance** power plan and **never
   sleeps** while plugged in. The first time, Docker has to restart once to take the new memory; the script
   asks. The Processing queue page on the server shows what processing has (e.g. *16 of 16 CPU threads ·
   58 of 64 GB memory · High performance power plan*) and offers **Use all of this PC** if anything is short.
   If Docker uses the Hyper-V engine instead of WSL 2, move its Memory and CPU sliders all the way up in
   Docker Desktop → Settings → Resources.

`processing_server.bat status` shows the address and token again; `update` gets the newest NodeODM; `stop`
stops it; `cpu` starts it without the GPU; `full` sets the PC to give processing everything (as 4).

**On the desktop, in TPM Processing:** **Processing queue → Devices and servers →** *This computer is the
processing server: on* (it switches on by itself on the computer that runs the server). The top of the
Processing queue page then lists every job the server has been sent – from this computer or a laptop – with
who sent it, its progress, and how long it has run. *Copy token* copies the token the server is really
using; *View log* and *Cancel job* act on the selected job; *Start server* shows when the server isn't running.

**On both computers:** install [Tailscale](https://tailscale.com/download) and sign in with the same account
(the free personal plan is enough). It connects the two computers securely from any network – home, office,
hotel or phone hotspot – without changing anything on your router. **Never forward port 3000** on a router:
the server would be open to the internet.

**On the laptop (once):** **Batch queue → Processing servers → Add…**: name *Desktop*, the address shown by
`processing_server.bat` (e.g. `http://100.101.102.103:3000`, the Tailscale address), and the token. *Test
connection* should say *Connected* with the server's version, CPU cores and free memory.

![Batch queue with the desktop as processing server](docs/screenshot_batch.png)

**Each survey:** **Projects → New survey…** → *Flight photos* → **Process them on Desktop**. Or, for a survey
that's already open, pick the server under *Process on* on the Photos & processing page and press *Send to …*.

* The photos are **uploaded while the program is open and the laptop is online**. If the connection drops,
  the upload waits and carries on where it stopped. Once the photos are uploaded, the laptop can be closed.
* The desktop processes the site by itself. The Batch queue page shows its progress whenever the laptop can
  reach it.
* The results are **downloaded the next time the program is open and can reach the desktop**, into the
  survey's own folder, and the piles are found from last month's survey. The site shows *Ready for review*;
  open it from the Batch queue or the Projects page. Results that haven't been fetched yet wait on the desktop
  for 14 days.

Rough transfer times: a 20 MP drone camera's photos are about 10 MB each, so 2,500 photos are about 25 GB – about 3 hours at
20 Mbit/s upload (much faster on the same network as the desktop). The results (point cloud, surfaces and
orthomosaic, a few GB) come back at the speed of the desktop's internet *upload*.

If processing fails on a new graphics card, start the server without the GPU: `processing_server.bat cpu`.

---

## Processing many sites (batch queue)

**Processing queue.** Each device has its own column: what it is running and what waits for it, in order,
with when each survey should be done (adding up everything ahead of it). Use the ▲/▼ arrows to change the
order on a device, **Move to** to send a survey to another device, or ⋯ for hold, cancel, retry and the log.
Servers are added under *Devices and servers*. A finished survey goes into Projects under Customer › Site ›
Section › date, at *Needs measuring*. On Photos & processing, each device card shows this survey's time and
when it would be done, and *Start processing* saves the survey into its folder by itself.

1. On each processing PC, start a processing server once (see above: `processing_server.bat`, or on Linux
   `docker run -d --restart unless-stopped -p 3000:3000 opendronemap/nodeodm`; NVIDIA GPU:
   `docker run -d --restart unless-stopped --gpus all -p 3000:3000 opendronemap/nodeodm:gpu`).
   With several PCs you can put [ClusterODM](https://github.com/OpenDroneMap/ClusterODM) in front of them and
   add only its address, or add each PC separately.
2. Open **Processing queue** (Ctrl+B), open *Devices and servers*, *Add…* each server, and set *Jobs*
   (surveys at once per server; 1 per 128 GB of RAM is a safe start).
3. On **Photos & processing**, add a flight's photos, pick the device under *Process on* and press
   *Start processing*. The survey joins that device's queue.
4. *Start queue* and leave it. Each survey goes: uploading → processing → downloading, then into Projects
   at **Needs measuring** (see the Status page).

Notes:
* Closing the program pauses the queue. Sites already on a server keep processing there and are picked up
  when the program is started again; an interrupted upload carries on where it stopped.
* While a server can't be reached (laptop offline, desktop restarting), its sites wait and try again; they
  don't fail.
* Sites over the *split* size (default 1,500 images) are processed in 400-image sub-models, which keeps
  the RAM needed by a 2,500-image site within a 128 GB machine.
* Failed sites keep their server log in `<site folder>\processing_log.txt`; *Retry* sends them again (or only
  rebuilds the report if the processing had already finished).
* Headless, e.g. on a server: `python -m cairn --batch` runs the queue until it is empty.
* Nothing is sent to customers without someone approving it: auto-detected toes and reused toes from last
  month both need a human look.

---

## How volumes are computed

1. The DSM inside the toe polygon is read at full resolution (or the *Volume grid* in project settings).
2. The surface is sampled every few centimetres along the toe. A 10 m running median rejects samples
   on equipment or debris sitting on the line.
3. A base surface is built (see the base methods above) and *height = surface − base* is summed per cell.
   Material above the base is the **volume**; any volume below the base is reported separately.
4. **Uncertainty (1σ)** = √[(A·σ_toe/√n)² + (A·σ_sys)²], where σ_toe is the toe-profile roughness,
   n ≈ perimeter / 2 m, and σ_sys is the stated vertical accuracy (only when the base is a fixed elevation
   or another survey).

**A toe hidden under a tree:** where a tree hangs over a pile, the survey sees the leaves, not the toe or
the pile under them. **Find piles** marks it by itself (a straight assumed toe under the branch, see *How Find
piles finds a pile*); for a pile outlined by hand, or a branch it missed, mark it yourself. Move the outline out under the tree to where the toe should be (Edit toe, or *Edit
outline* on the portal), then mark that stretch as hidden: on the desktop, right-click the pile in the list,
*Toe hidden under a tree: mark it…*, then click the outline where the tree starts to cover the toe and
double-click where it stops. On the portal, *Mark the hidden toe…* in the pile's card, then tap both ends.
The stretch shows as a dashed white line, and then:
- the toe heights along it are not read from the survey (they would be the leaves); the ground is assumed
  to carry on from the real toe on either side;
- the leaves over the pile are found (green in the photo, or rising more steeply from the hidden toe than
  a pile can), and the pile under them is assumed: a smooth surface carrying on from the part of the pile
  that can be seen, down to the assumed toe;
- the toe check leaves the points on that stretch alone (*assumed (hidden under a tree)*), so *Move
  flagged points to the ground* never moves them up into the tree.
The pile's details show how much of its volume is under the tree (*Under a tree (assumed)*). Mark only what
the tree really hides: the more that is assumed, the more the volume depends on the guess. *Clear the hidden
toe* takes it off again.

The test suite (`tests/`) checks the engine against analytic cone, frustum and windrow volumes on
sloped ground. Toe TIN and best-fit plane agree to within 0.5%. Piles found with 🎯 Detect are checked on a
simulated yard (touching piles, a lumpy pile, a windrow, piles by a truck, a building and a bench face, a
pile cut by the survey edge): their outlines match the true toes closely (about 90–97% overlap) and the
volumes of free-standing piles are within 1–2%.

---

## Development

```
python -m venv .venv && .venv\Scripts\activate       (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt pytest
python -m pytest            # engine tests
python -m cairn             # run the app
python -m cairn.demo DIR    # build the simulated demo project in DIR
python -m cairn --batch     # run the batch queue headless
```

Code layout: `cairn/core` (engine: surfaces, volumes, cut/fill, detection, survey library, month-to-month
matching, reports, maps), `cairn/core/batch.py` (batch queue), `cairn/engine/odm.py` (OpenDroneMap runner and
processing-server client), `cairn/gui` (Qt interface). The Python package keeps its original name, `cairn`.
The product name is set in one place: `cairn/__init__.py` (`APP_NAME`).

## Licenses of the parts

TPM Processing's own code is yours. It uses: Qt for Python / PySide6 (LGPL-3.0), NumPy/SciPy/matplotlib (BSD),
rasterio/GDAL (BSD/MIT), PROJ/pyproj (MIT), shapely (BSD), pyqtgraph (MIT), laspy/lazrs (BSD/Apache-2.0),
ReportLab (BSD), openpyxl (MIT), ezdxf (MIT), pdf.js for the phone's report viewer (Apache-2.0, see `cairn/web/static/pdfjs-LICENSE.txt`), three.js for the phone's 3D view (MIT, see `cairn/web/static/three-LICENSE.txt`), and the Inter typeface (SIL Open Font License 1.1, see
`cairn/gui/fonts/OFL.txt`). **OpenDroneMap is AGPL-3.0.** TPM Processing calls it as a
separate program (also over the network, as NodeODM) and doesn't include or link its code. If you sell or
distribute TPM Processing, keep it that way, and include these license notices.

### A survey in another site's folder

A survey's customer and site come from what is saved in it. One saved into another site's folder (or
whose site was changed after it was saved) showed under its own site while its files sat with the other
site's, so "Open folder" opened the wrong site, and two surveys sharing a folder could show each other's
surface. Since 0.48.0, saving a survey whose customer or site changed moves it into its own site's folder,
and **File › Put surveys in their own site folders…** lists the surveys already in the wrong place and
moves them (a survey sharing its folder gets its own copy of its surface, photo map and point cloud;
photos stay where they are; surveys open on another computer are left for later).

### Deleting surveys

Deleting a customer, site, section or survey on the Projects page (after typing the code shown) takes it
off this computer, the server and every other computer, and off the Processing queue and the Status page.
On the server it goes into a hidden trash folder for 7 days, in case it was deleted by mistake, and is then
deleted for good, freeing the space; photos moved to the archive drive go with it. Server tray ›
**Empty deleted surveys now…** frees the space at once. For surveys deleted before 0.48.0, Processing
queue › **Clear deleted surveys** takes their leftover entries off the queue and the Status page.

### On a Mac

The laptop app runs on a Mac too, with everything it does on Windows (library, Stockpiles, 3D, reports,
Processing queue, sending to the server, updates). GitHub builds **TPM-Processing-Mac-<version>-arm64.dmg**
(Apple silicon, M1 and newer, macOS 14 Sonoma or later) with every release; for Intel Macs set the repository variable
`MAC_INTEL` to `true` (Settings › Secrets and variables › Actions › Variables) and the next release adds
**…-x86_64.dmg** too. Open the disk image and drag TPM Processing into Applications. The app isn't signed
by Apple, so the first time: right-click it › Open › Open (or System Settings › Privacy & Security ›
Open Anyway). After that it updates itself from GitHub like the Windows app (it needs the same read-only
GitHub token: TPM Processing › Help › GitHub access token).

Processing on the Mac itself needs Docker Desktop (OpenDroneMap has no Mac build; on Apple silicon it runs
through Rosetta, slowly): sending surveys to the processing server is the usual way. The Server app stays
on the Windows PC.
