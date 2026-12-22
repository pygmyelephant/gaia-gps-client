# gaiagpsclient

![CI](https://github.com/kk7ds/gaiagpsclient/actions/workflows/test.yaml/badge.svg)
[![Coverage](https://coveralls.io/repos/github/kk7ds/gaiagpsclient/badge.svg?branch=master&killcache=3)](https://coveralls.io/github/kk7ds/gaiagpsclient?branch=master)

A Python API and CLI client for GaiaGPS. I wrote this for myself, but it may be useful for others. Gaia does not have a published API, so this was developed by reverse engineering the browser client and thus may be incomplete or poorly behaved. It is possible to use this to put undue strain on gaiagps.com, so please be judicious with its use. This client is not supported or blessed by Gaia, so do not complain about it to them or ask them for help.

## Gaia v3 API

`GaiaV3` lists routes, tracks, folders, and waypoints with automatic
pagination. It can filter by parent folder, list waypoints associated
with a route or track, and fetch individual records by UUID. Route and
track details include geometry and statistics when Gaia provides them.

Pass a `requests.Session` authenticated to `www.gaiagps.com`. If you
already use `GaiaClient`, pass its session as `GaiaV3(legacy.s)`.
The caller closes the session. Create and edit methods also require the
Gaia `csrftoken` cookie.

```python
from gaiagps.v3 import GaiaV3

def list_folder_routes(session, folder_id):
    gaia = GaiaV3(session)
    for route in gaia.items("routes", parent_folder_id=folder_id):
        print(route["name"], GaiaV3.route_gpx_url(route["id"]))
```

* **Routes.** Use `create_route()` to create a private hiking route at
  the top level or in a folder. Use `rename_route()`,
  `update_route_notes()`, `move_route()`, `update_route_geometry()`,
  and `set_route_public()` to edit it. Route geometry uses segments
  with at least two points each, in longitude, latitude, elevation
  (metres) order. Geometry edits replace the full path and accept the
  optional fourth coordinate returned by Gaia. Read the route after an
  edit to check the saved statistics.
* **Route GPX.** Use `route_gpx_url()` to build a direct download URL or
  `save_route_gpx(route_id, destination)` to download and validate the
  GPX using your session. The destination must be a new file.
  `set_route_public(route_id, True)` makes a route public. Verify the
  download works without Gaia cookies before sharing the URL.
* **Folders.** Use `create_folder()` with a parent folder UUID to create
  a private subfolder. Use `rename_folder()` or `move_folder()` to
  submit changes and `get_folder_summary()` to confirm the saved title
  and parent.
* **Waypoints.** Use `create_waypoint()` to create a private pin at the
  top level or in a folder. Use `rename_waypoint()`,
  `update_waypoint_notes()`, `update_waypoint_coordinates()`,
  `move_waypoint()`, `archive_waypoint()`, and `unarchive_waypoint()`
  to manage it. Coordinate methods take longitude followed by latitude,
  both in decimal degrees.

See the [v3 Python client guide](doc/source/v3.md) for request
examples, response formats, and limitations.

## Installation

See the [installation guide](doc/source/install.md) for platform-specific
instructions.

```bash
python -m pip install git+https://github.com/kk7ds/gaiagpsclient
```

## CLI Usage

See the [CLI guide](doc/source/cli.md) and [cookbook](doc/source/cookbook.md)
for more examples.

Sign in to Gaia GPS in your browser and copy the `sessionid` cookie from
that session using the browser's developer tools. Replace `SESSION_ID`
with the cookie value when you test the CLI.

```console
$ gaiagps --sessionid SESSION_ID test
Success!
```

Repeat this step when your Gaia session expires.

Run these commands for the current CLI options and subcommands.

```bash
gaiagps --help
gaiagps waypoint --help
gaiagps waypoint add --help
```

### Examples

These examples add, list, and organize waypoints and tracks.

```console
# Add a waypoint by coordinates (i.e. specifying a latitude and longitude)
$ gaiagps waypoint add 'My Campsite' 45.123 -122.9876

# Show the waypoints so far
$ gaiagps waypoint list
+--------------------------------+----------------------+------------------+
|              Name              |       Updated        |      Folder      |
+--------------------------------+----------------------+------------------+
|          My Campsite           | 19 Apr 2019 03:41:53 |                  |
+--------------------------------+----------------------+------------------+

# Create a folder and move our waypoint into that folder
$ gaiagps folder add 'Camping Trip'
$ gaiagps waypoint move 'My Campsite' 'Camping Trip'
$ gaiagps waypoint list
+--------------------------------+----------------------+------------------+
|              Name              |       Updated        |      Folder      |
+--------------------------------+----------------------+------------------+
|          My Campsite           | 19 Apr 2019 03:41:53 |   Camping Trip   |
+--------------------------------+----------------------+------------------+

# Upload a GPX file with a track inside
$ gaiagps upload --existing-folder 'Camping Trip' myhike.gpx
$ gaiagps track list
+--------------------------------+----------------------+------------------+
|              Name              |       Updated        |      Folder      |
+--------------------------------+----------------------+------------------+
|           Cool Hike            | 19 Apr 2019 03:42:17 |   Camping Trip   |
+--------------------------------+----------------------+------------------+

# Dump all data in Gaia account (assuming more has been added), like a filesystem
$ gaiagps tree
/
├── My Trip/
    ├── [W] Backup camp spot
    ├── [W] Backup camp spot in gravel lot
    ├── [W] Barnhouse Campground
    ├── [W] Blue Basin Trail Parking
    ├── [W] Camp spot
    ├── [W] Cell coverage
    ├── [W] Ochoco Divide Campground
    ├── [W] Priest Hole
    ├── [W] Shoe tree
    ├── [T] Burnt Ranch and Twickenham to Priest Hole
    ├── [T] Ochoco Hwy to Priest Hole via Twickenham
    ├── [T] Priest hole to OR218
├── My Hike/
    ├── planning/
        └── [T] Cool Trail
└── [W] My House
```

## Python reference

- [Original Python client](gaiagps/apiclient.py)
- [Utility functions](gaiagps/util.py)

## Testing

Tests are split into unit and functional groups. Unit tests can be run in isolation; functional tests run against gaiagps.com itself and require credentials to be set in the environment to run. As functional testing has the potential to generate potentialy-unwanted load on Gaia's servers, try to avoid running those more than necessary.

Run the style and unit checks locally with tox.

```bash
python -m pip install tox
tox -e style,unit
```
