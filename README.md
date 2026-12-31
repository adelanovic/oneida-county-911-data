# Oneida County 911 dispatch dataset and map

This project extracts public county media reports, normalizes agency and call-type names, estimates street locations, and builds a static map with filters and analytical panels. A row is an agency dispatch, not necessarily a distinct emergency. The archive contains 783 PDFs, including daily and combined monthly reports supplied by the Oneida County 911 Director. The dataset has 598,037 dispatches across 1069 days with records (366 in 2024, 365 in 2025, 338 in 2026). Some dates are missing from the archive. Three empty published reports remain in the manifest; recovered combined reports now provide dispatch records for those dates in 2025. Empty reports alone do not establish zero 911 activity.

The dispatch system changed on July 15, 2025. New-format reports use minute-level timestamps and contain none of more than 80 older non-medical call types, led by traffic stops and premise checks. The reports do not say which were dropped or renamed; the 2025 series crosses that reporting change even though every calendar date is covered. Combined PDFs are assigned to each dispatch's `call_datetime`; `report_date` is only the nominal source-file date. The July combined PDF remains in its original `reports/2025/06/` input folder for stable provenance, but its dispatches cover July 15 through 31.

## Explore the map

[Overview](https://adelanovic.github.io/oneida-county-911-data/#overview) opens with the latest week and the interactive map. Use **More filters** for an exact report date, call type or responder. The calendar buttons beside the date lists in filters, coverage, Replay and Surge review let you jump by month or year. Crossed-out days have no report. Other disabled dates are excluded by the current filters. Replay links remember a manually selected day. Open **Location details and downloads** for placement counts and CSV exports.

[Communities](https://adelanovic.github.io/oneida-county-911-data/#communities), [Trends](https://adelanovic.github.io/oneida-county-911-data/#trends) and [Replay](https://adelanovic.github.io/oneida-county-911-data/#replay) show one topic at a time. Changing views keeps your filters. Use **Copy link** to share a topic with those filters. [About](https://adelanovic.github.io/oneida-county-911-data/#about) includes report coverage, source notes and a [full scrolling report](https://adelanovic.github.io/oneida-county-911-data/#report).

## Visit counting

The hosted map counts page views with [GoatCounter](https://www.goatcounter.com/) through [geo/visits.js](geo/visits.js), without cookies or third-party code. It sends a fixed page name, the screen width and the origin of the referring site, never the filters in a shared link. The offline copy counts nothing. To use another account or host, change the addresses in `geo/visits.js` and `geo/make_map_page.py`.

## Rebuild

Use Python 3.13 or 3.14 (tested) and Node.js 24 for browser checks. From the repository root:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -I scripts/download_inputs.py
python -I extract_raw.py
python -I build_dataset.py
python -I geo/geocode.py
python -I geo/attach_geocodes.py
python -I geo/build_map_data.py
python -I geo/make_map_page.py geo/vendor/leaflet-1.9.4.css
```

On macOS/Linux activate the environment with `source .venv/bin/activate`. Public input downloads require network access. Some PDFs supplied directly by the county have no public URL; place those files at their manifest paths before rebuilding. Restoration checks their hashes and stops if one is missing or changed. Existing inputs are reused; PDFs are checked against the SHA-256 hashes in [sources/report_manifest.csv](sources/report_manifest.csv). A changed or unavailable county source stops restoration with an error instead of silently substituting a different report. To restore only part of the inputs, use `--only pdfs` or `--only census`.

The reference-data downloader restores Census TIGER/Line 2024 county roads, address features, alternate road names and water, plus New York municipality boundaries and landmarks. Reviewed locations across 45 reporting areas also use checked-in snapshots of [Oneida County public CAD road geometry](https://maps.oneidacountyny.gov/arcgis/rest/services/E911_CAD/E911_CAD/MapServer/0). The original subsets and [additional municipality catalog](geo/reference/additional_municipalities.json) keep town and village data separate, including Camden town versus Camden village and the two New York Mills reporting areas. Refresh a subset explicitly with `python -I -B scripts/refresh_location_reference.py --city "NEW HARTFORD"`. Use `--add-name "REPORTED STREET"` to add a specific name, or `--include-candidates` to discover unmatched, fuzzy, disconnected and qualified names for review. Inspect the reference diff and rerun spatial checks; ordinary builds use saved files offline. Population is from the [Census 2024 subcounty estimates](https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv). Inputs and intermediate CSVs are ignored by Git; source metadata and scripts are tracked. Population is optional: without its CSV the map builds with population-rate panels marked unavailable.

GitHub Actions builds `docs/` and deploys it directly to Pages after validation. Generated pages and downloads stay out of Git. A fresh checkout needs a rebuild before local preview. Each deployment contains only the current files. If a cached page requests a retired file, reload the page.

The first visit loads compressed metadata and one compressed file per year in parallel for full-history comparisons. Each filename includes a content hash so returning visitors can reuse unchanged years from browser cache. Corrections and backfills can change older files.

The Actions run summary reports the encrypted archive and repository sizes, plus the site and offline download on rebuilds. Warnings start at 50 MB for Pages, 100 MB each for the offline map and archive, and 250 MB for the repository. These are early warnings and do not block publication. Encrypted updates and source history still accumulate.

Download the [standalone offline map](https://github.com/adelanovic/oneida-county-911-data/releases/download/offline/oneida_911_map.html) and open it directly from disk. Each validated publication replaces the release attachment. A local rebuild generates `output/map/oneida_911_map.html`. To preview the hosted version, run `python -m http.server 8000 --directory docs` and open `http://localhost:8000/`. Both versions embed Leaflet CSS and JavaScript, so no map CDN is required. Google Fonts are optional and have system-font fallbacks. Leaflet 1.9.4 is distributed under [its BSD license](geo/vendor/Leaflet-LICENSE.txt).

## Validate

```powershell
python -I -B -m unittest discover -s tests -p "test_*.py" -v
node tests/data_loader.cjs
node tests/network.cjs
python -I -B geo/evaluate_geocoding.py
```

The dataset tests use rebuilt local outputs and compare every hosted binary column with its source. Run the browser tests (`tests/ui.cjs`) with the Actions **verify** mode. **Do not run them on Windows:** each launch can register a failed Windows sign-in, and ten of those can lock your account. On other systems, set `BROWSER_PATH` to a Chromium, Chrome or Edge executable. The tests serve `docs/` over local HTTP with a temporary profile. They check comparisons, incident counts, rate denominators, grouped filters, downloads, shared links, keyboard controls, themes, responsive layout, absent population data, loading/retry behavior and the standalone file. Loader tests also cover compressed and HTTP-decoded responses, corrupt downloads and older-browser handling. The geocoding evaluation compares placement methods on intersection examples; these examples are not a representative accuracy sample. On local data through December 17, 2026 they covered only eight distinct crossings, with 295 of 347 calls at one of them, too few to validate accuracy. Counting each street at each crossing once, the median distance was 668 m with address weighting, 758 m at the midpoint and 1,551 m at the town center.

Generated CSVs are local files. Pulling a published map does not refresh them.
Use the Actions **verify** mode to test the current archive without publishing. It also
adds a made-up January 1 report and repeats the browser tests, so the next year is tested early.
For local checks, rebuild the CSVs and both map formats from the same inputs first.

## Interpretation

- Public street labels and downloadable records omit suspected house numbers and unit or building labels. Versions committed before December 22, 2026 remain in the public Git history, and some of those labels still contain house numbers. The original reports and private rebuild inputs may contain more specific locations. Numbered streets and route identifiers are retained.

- **Weekly summary** compares the seven calendar days ending on the newest dispatch date with the preceding seven. It keeps place, dispatch type and responder filters. Selecting a bar replaces time filters with that date. Missing dates stay blank. Comparisons require records on all 14 dates and a consistent reporting format. A zero previous total suppresses percentage change.
- **Municipality profiles** follow the map filters and include unmapped dispatches. Daily averages use covered dates including those with no matches. Population rates accumulate over the selected period. The busiest hour combines matching timestamps across days. A profile link preserves the selection.

- Coverage counts distinct dates with dispatch records from the earliest through the latest dispatch date, inclusive. A missing day has unknown activity.
- The map share includes estimated locations. **Approximate placements** counts plotted dispatches that use a town estimate or a tentative street match. A dashed circle can also contain other records at the same point. Neighboring-county visibility affects the map, not the matching dispatch count.
- What stands out compares all dispatches in the selected place, responder and period with the entire archive. Selecting a category narrows the displayed groups without changing those denominators. Call types found on only one side of the July 15, 2025 change are left out of period rankings. The reporting change still affects other shares.
- The trend averages available observations within three calendar days on either side, within the selected year and month filters. A single-weekday view shows the individual values only.


- **Surge review** reconstructs a covered date in 15-minute dispatch intervals, with police/fire/EMS agency groups, a slider, interval/cumulative/whole-day details, agency activity, reported destinations and a CSV download. Its descriptive reference is the mean of covered same-weekday dates using the same report format in the same year within six weeks before/after, excluding the selected date and all annotated weather dates. At least four reference dates are required; samples below eight are flagged. Zero matching dispatches on a covered reference day still count in the denominator. Place, responder and call-type filters apply; the review's own date replaces all page time filters. Shared links retain the review date, interval and detail window. Explore and paused Replay replace page time filters with that date. Counts describe agency dispatch activity, not confirmed weather impacts, incident totals, response performance or simultaneous busy units; reported destinations do not use estimated street points.
- Documented weather events are marked on Report coverage and the daily trend chart. Each annotation links to an official NWS account, shows dispatch counts under the current filters, and offers date filtering or a paused Replay near the event. The metadata lives in `sources/weather_events.json`; weather context does not classify individual dispatches as weather-caused.
- **Find the story is temporarily disabled.** Its markup, analysis, styles and browser checks are retained for revisiting the methodology. The preserved implementation compares a place's dispatch mix with the rest of Oneida County, excluding the selected reporting area from the baseline. Time and responder filters apply to both sides; call-type/category filters select candidates while share denominators retain all dispatch types. Only assigned Oneida County places enter the comparison. The best-covered selected year needs 80% eligible-calendar coverage and 28 covered days. Minimum samples are 500 local and 1,000 comparison dispatches, 50 of the highlighted type on each side, and ten local active dates. A finding needs a 1.5 share ratio and a one-percentage-point gap; up to four distinct places/types are ranked by that gap. Routine, administrative and nonspecific types are hidden by default, with an option to include them without changing denominators. Transfer labels are not assumed to mean court transport. Counts, shares, busiest-date concentration and estimated-location caveats accompany each finding. These descriptive leads do not establish resident risk, causes or significance; reporting practices, facilities and agency coverage can affect the mix. Explore applies the precise local type/year selection, and shared links retain the evidence and routine preference. Sparse selections show an empty state instead of weaker findings.
- **Replay a day** follows recorded dispatch timestamps on a separate county map, with play/pause, speed, an hourly timeline, seeking and a recent-dispatch feed. All dashboard filters apply; its date picker changes only the replay. Points summarize the preceding 15 simulated minutes at estimated locations, not vehicle movement, response durations or live activity. Unmapped and hidden outside-county dispatches remain in the counts and feed. Original minute/second precision is retained; simultaneous records have no inferred order. Playback pauses offscreen, when the tab is hidden, when filters change or when a location popup opens. Missing dates are unavailable rather than zero activity.
- Medical urgency describes recorded MPDS dispatch priority, not confirmed patient severity or outcomes. Shares use coded medical dispatches; uncoded counts remain visible. The full-day chart and expandable hourly table ignore the hour filter, while the summary and town ranking apply it. Hour selection preserves weekdays. The town ranking ignores place, requires 150 coded dispatches, and uses an Oneida County benchmark restricted to assigned towns/cities. Hourly comparisons require at least two hours with 20 coded dispatches each. Keyboard focus, arrow keys and touch selection expose hourly counts and shares.

- Information buttons beside chart headings open the detailed definitions and methodology in a keyboard- and touch-accessible dialog. Notes use the current filter state when opened. Short coverage counts, exclusions, unavailable-rate messages and reporting warnings remain visible on the page.
- Compare counts medical dispatches by category and reports Delta/Echo shares only among medical dispatches with a priority code, alongside the count without one. Place comparisons replace the place filter; year comparisons replace year and exact-date filters, with the ignored date disclosed. Year comparisons can use only month/day dates available in both years; weekday filters then apply separately in each year. Monthly coverage is shown separately from activity, and missing-report sides do not draw zero lines. The full-day hourly profile ignores the hour filter, which still applies to summary counts and call mix; hourly values support hover, tap, keyboard inspection and a data table. The reporting-format warning remains visible even for small samples.
- The Seasons panel is temporarily commented out, with its implementation preserved in the map template. When enabled, Seasons uses all selected years and updates when new reports are rebuilt into the map. Monthly rates divide dispatches by matching report days, including days with zero matching calls. A table shows rates and report coverage separately for each year; missing months are not treated as zero. Call-type rankings use only year-months with at least 80% coverage and require six comparable calendar months and 150 dispatches. Sparse coverage and the reporting-system change on July 15, 2025 can distort comparisons. The month filter applies across years; Seasons keeps all months visible for context.
- [Response network](https://adelanovic.github.io/oneida-county-911-data/#network) builds an agency graph in the browser. Two agencies are linked once per inferred incident with matching rows for both. Place, date, time and call filters apply to both sides. Responder and agency filters set the focus. Automatic focus chooses the agency with the most shared incidents, breaking ties by dispatch volume and then name. A three-agency incident contributes one shared incident per agency and one link per pair. Top six shows the strongest links for the focus agency. [Full network](https://adelanovic.github.io/oneida-county-911-data/?network=all#network) shows all matching agencies and all pairs, with the ranked list below. By default, each agency follows its most frequent partner to a central pair, with alphabetical tie breaking. The groups update with filters. Select a group heading to zoom in and label its agencies. Names also appear for filtered selections and connected agencies as space allows. Faint lines connect groups, and agencies with no shared incidents appear separately. Clear **Group by strongest ties** to return to the free layout. Hover to trace links, select an agency to highlight its connections, and use Full screen for more space. Positions reflect graph layout and have no geographic meaning. These are estimates of co-dispatch, not evidence of mutual aid or attendance.
- **Find a path** shows one shortest chain between two agencies and lists their common connections. The minimum applies to each link separately. The agencies along a path may never have attended a single event together.
- On published builds, Actions runs `python -I -B geo/build_network.py` immediately after building map data. A temporary Neo4j Community container processes counts grouped by sets of agency IDs. Only the aggregate graph is added to the existing metadata. The build checks every link against the browser calculation before deployment. Filtered views and local builds without this step compute the graph in JavaScript. No database is required on visitors’ devices.
- Response connections link each agency's most-served town (largest dispatch count across all available reports, before filters) to other response towns. Town-center connections are not vehicle journeys, verified station locations, service boundaries, or confirmed mutual aid. Routine coverage can cross town lines, including New York Mills FD's coverage in New Hartford and Whitestown.
- Agency coverage percentages use all known destinations under the time, call-type and responder filters; a place selection only limits which agencies appear. Each agency shows its missing-location count, with a warning when at least 20% are unknown. The list initially shows 12 agencies, can expand to all eligible agencies, and retains the selected agency. Percentages require at least 40 known destinations.
- Identical whole-report copies are counted once, even when the county publishes them under different filenames. The reviewed July 15 Rome Police overlap is counted once; unmatched old-system dispatches are retained, including the separate Sheriff response. Superseded versions are also excluded; all original rows and PDFs remain available for audit.
- Coordinates printed in reports are published to three decimals (about 100 m), so they cannot single out a house. Local rebuild files keep the original precision. Missing locations stay unmapped. Named streets that cannot be matched may receive an explicitly approximate municipality point.
- Street matching checks local exact names, ordinals and spelling variants before fuzzy matches, allowing a 200 m boundary tolerance. It does not place an entire out-of-town road network merely because one segment is nearby. Without a known municipality, only short, connected road matches receive a tentative estimate.
- Circles and the busiest-point ranking combine dispatches at the same displayed coordinates. Select a point to see its original reported locations and counts. Unmatched streets share a clearly labeled approximate municipality point. Places downloads include each grouped point's reported-location breakdown; dispatch downloads preserve the individual source fields. Shared point links include coordinates to distinguish coordinate-only locations; ambiguous older links do not select an arbitrary point.
- Address weighting uses house-number ranges along the matched road, under any of its names, as a proxy. It counts each range once, rejects segments implying over 1,000 addresses or more than one address per meter, and preserves density when clipping at boundaries. These checks do not turn TIGER ranges into verified address counts. Landmark matches may add only generic words, which rejects related subfacilities such as a resort's heliport, and do not claim a measured placement error.
- Point details show a modeled mean straight-line distance for each reported street, including grouped municipality fallbacks and tentative street matches. Street models use address-range or road-length sampling, with a 25 m minimum; municipality models assume a uniform spread across the reporting area. These distances describe assumed distributions, not a verified incident error or confidence radius. Facility/access estimates, printed coordinates and intersections have no validated incident distance-error estimate.
- Fuzzy matching rejects conflicting numbers, street types and ambiguous directional alternatives. Modeled expected error describes assumed address/road distributions, not verified distances to actual incidents.
- Incident clusters are a heuristic with a maximum 120-second duration, or five seconds for records with only a municipality. Completely unspecified locations are not merged; coordinates distinguish coordinate-only incidents. Distinct agency counts refer to the complete inferred incident, even when an agency filter is active.
- Population rates default to observed dispatches per 1,000 residents across the matching covered dates; the comparison table also uses observed-period rates. The county benchmark excludes dispatches without an assigned Oneida County town or city, matching the town ranking's location requirement. The place filter is ignored for the ranking. An optional annual equivalent requires one calendar year with at least 90% of its days and 80% of every month's days covered, and no date, month, weekday or hour filter. It scales by that year's 365 or 366 days divided by covered days. Partial coverage and reporting changes from July 15, 2025 can affect comparisons. Population uses a fixed 2024 Census vintage, adjusted to reported areas for Waterville, Remsen and Sherrill; affected towns are labeled reporting areas. Village rates count only explicit village labels, which may miss incidents reported under a town alone.
- Dispatch CSV downloads include every dispatch matching the filters, including mutual aid hidden from the map. Places CSVs describe the currently visible mapped locations. Dispatch exports retain reported streets, coordinates, timestamp precision, agencies and PDF provenance separately from map estimates.

See [output/README.md](output/README.md) for dataset columns.

County CAD matches use exact names (with direction and common abbreviation normalization), restricted to reviewed reported names and clipped to the reporting municipality plus a 200 m tolerance. Ramps, exits and carriageways retain their qualifiers; unresolved qualifiers do not silently become the main road. Fuzzy matching cannot add or remove directions or highway qualifiers, and similarly scored candidates for different features remain unresolved. Spellings of the same road within 150 m of each other are joined; distant ones are flagged as separate stretches. An unqualified route combines its directional sections, and uses the Census road when the county file holds under 5% of it. County and state routes with the same number stay separate. A short reviewed correction list handles specific misspellings without substituting conflicting road types. Rome snapshots retain county CAD district labels; Census clipping does not distinguish inside/outside districts. Points use road-length weighting for county geometry and address-range weights for other streets. Separate matching stretches are flagged in location details and dispatch downloads rather than claimed as one verified site. Named facility/access features remain approximate landmarks, with incident accuracy unknown. Reference geometry is a current snapshot, not a reconstruction of historical street layouts. Original source locations and uncorrected municipality labels are retained in `location_raw` and `city_raw`.

Verona's reviewed Thruway aliases use the county's separate I-90 eastbound, westbound, Exit 33 and parking geometry; the [Thruway Authority exit listing](https://thruway.ny.gov/travelers/interchange-exit-listing) confirms Exit 33 at Verona. Mainline points summarize the matched road stretch inside Verona and can be kilometers from an actual incident. Parking areas, Marion Manor, Turning Stone and Villages at Stoney Creek are approximate facility/access estimates. Generic ramp labels without an exit or direction and ambiguous turnarounds remain at the approximate municipality point.

Westmoreland uses separate county CAD I-90 eastbound, westbound, Exit 32 and named ramp geometry. Stop 7 Road and the reviewed local streets retain their reported numbers and directions. Oneida Service Center and the Thruway service entrance are separate approximate facility/access estimates without incident-accuracy claims. A Thruway ramp label without an exit number or direction remains at the approximate municipality point.

Kirkland and Clinton village use separate reviewed county CAD subsets and reported-area labels. Utica Street is matched separately for each reporting area; Stafford Circle retains north/south qualifiers. New Carriage House Apartments uses an approximate facility/access point and is not substituted for Olde Carriage House Apartments. Clinton's reported W PARK AVE is not assumed to mean the county's WEST PARK ROW. BASSETT remains approximate: the [clinic's published address](https://bassett.org/locations/bassett-health-center-clinton) alone does not establish a verified site coordinate for that name-only dispatch.

Camden village uses a reviewed county CAD subset for Ripley Drive, Florence Hill Road and Delaney Drive. These are road-length estimates scoped to the village boundary, preserving the village reporting label; the gap-fill does not replace the town of Camden's existing road matches.

The October 2026 location audit added reviewed references for the remaining municipal gaps and risky existing matches. Neighboring-county labels are explicitly assigned; unfamiliar place codes remain geographically unassigned instead of defaulting to Oneida. Coordinate pairs printed with a tilde, comma, semicolon or double dash, including wrapped decimal digits, are parsed only when the complete field is a valid latitude/longitude pair. Dispatch totals, dates, agencies, call types and PDF provenance were unchanged by those location corrections.

## Daily county updates

The companion repo-orchestrator command `python orchestrator.py dispatch oneida`
runs the update in a disposable copy. Use the orchestrator for routine runs.
The lower-level `scripts/daily.py` modifies its working manifest and extraction
cache in place. Only run it directly in a staging checkout.

Discovery follows the [county report listing](https://oneidacountyny.gov/departments/emergency-services/911-summary-report/).
It checks SHA-256 hashes, confirms timestamps and counts and skips identical PDFs.
Changed files, overlapping dates, unfamiliar formats and unexpected report links are
set aside with a warning while the other reports continue. A final
page containing only the exact report footer is accepted. The listing is a
rolling window. A successful run does not imply complete historical coverage.

Keep emailed PDFs outside Git. Monthly reports and late corrections require
separate review for overlapping dispatches before adding them to the manifest.
The aggregate summary uses dispatch dates and leaves missing days blank.

## Automated publication

GitHub Actions checks the county listing daily. The requested time is 13:31 UTC, but GitHub often starts scheduled runs hours late. New reports trigger
a rebuild and Python and browser checks before publication. A report that
fails a check is set aside. The others are published, then the run ends red so the problem is noticed.
Any other failed check publishes nothing. Review failed runs under Actions. The separate recovery job is requested for 19:49 UTC and checks up to three
dates per batch with 20 seconds between requests. It checks gaps from January 1 of the earliest year through the latest recorded date, starting with May, June and July 15, then rotating across months. A timeout defers a date for retry. 404
responses for every known filename mean the known URL patterns did not resolve. Reports from the last three
days of a month are also checked in the next month's folder. A miss does not
prove a report is unavailable. These dates become eligible again after 30 days. Legacy misses start that cooldown at the first run after migration. A non-PDF response is recorded for retry and the batch continues. See sources/recovery.json for results.

Push and pull request checks use disposable fixtures without the archive key. Both refresh and redeploy rebuild from the encrypted archive and run the full test suite before publication.
Year filters and coverage summaries expand when the first validated dispatch of a new year is published.
The manual october-november mode covers October 1 through November 4, 2026.

The archive folder contains authenticated encrypted data. PDFs are downloaded and
parsed in a job without the archive key, and new rows travel to the archive job
encrypted. A report with an unusual volume or missing hours is set aside for review. If a run
saves data or page code but cannot publish it, the next scheduled run finishes the job. Original
county-supplied PDFs remain outside Git. [ARCHIVE.md](ARCHIVE.md) covers failed runs,
restore tests and key replacement.

## Missed runs

Four times a day (requested for 14:47, 17:47, 21:17 and 23:17 UTC, though GitHub may delay or skip some) the watchdog checks the latest daily and recovery slots independently, even if GitHub starts it late.
It uses the repository Actions token to dispatch a missing run after a one-hour
grace period. Active work is left alone. A failed or cancelled attempt, or
one that set a report aside, requires review and is not repeated. Both workflows depend on GitHub scheduling. The backup cannot cover a
scheduler-wide outage. Keep the workflow titles and UTC slots in .github/watchdog.py
in sync with the primary workflow.
