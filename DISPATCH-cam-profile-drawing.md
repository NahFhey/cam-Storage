---
status: done
landed: fffb7fe
---
# DISPATCH — cam-profile-drawing

Replace the "Placeholder profile" on the tool card with the cam's real profile, which is a drawing.

Source: demo evaluation 2026-12-08 ("Richer profile / material data on the tool card"); Devin: "It will be a drawing." Original open questions: file types (PDF, image, CAD export); who uploads and where; how it shows on the kiosk touchscreen.

Settled: a re-burn restores the same profile, so the drawing does not change on Refill and needs no per-re-burn versioning (Devin, 2026-12-08).

Settled: one drawing per cam position within a job, shared by that position's cam in every set. Devin's example: S1900's upper enter cam looks the same on all sets (2026-12-08). Check how the app identifies a position (cam number, orientation, enter/exit steel type) and key the drawing to that.

Settled: an admin uploads the drawings when creating the job, one per cam position (Devin, 2026-12-08). The file format is not known yet ("unsure of what they will give me").

## Defaults (stated to Devin)

- **Uploading:** in the New job form, plus a per-position upload or replace on the job's admin edit view, so a missing or wrong drawing can be fixed later. Admin only.
- **Formats:** PDF, PNG, JPG and SVG are shown in the app. Any other file (for example a CAD export) is stored and offered as a download with its filename. Size limit 20 MB per file. Files are stored on disk under the data directory, not in the database, and the database backup and restore covers them.
- **Display:** the tool card shows a thumbnail of its position's drawing in place of "Placeholder profile"; tapping it opens the drawing full screen with pinch or button zoom (touchscreen). No drawing gives a plain "No drawing uploaded" with an admin link to upload one.
- **Demo:** seed a few placeholder drawings so the demo shows the feature.

Done when: upload at job creation and later replace both work, the drawing shows on the tool card and full screen in the browser on the demo, backup/restore includes the files, full `pytest` green, merged (not pushed), demo restarted; DISPATCH done.
