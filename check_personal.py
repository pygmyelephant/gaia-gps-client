"""Gaia v3 personal account checks. No credential or response files."""

import argparse
import getpass
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import requests

from gaiagps.v3 import GaiaError, GaiaV3


def verify_account(client, email):
    profile = client._get('user/', {})
    actual = profile.get('email')
    if not email or not isinstance(actual, str) or (
            actual.strip().casefold() != email.strip().casefold()):
        raise GaiaError('Personal email missing or mismatched. '
                        'Stopped before listing any objects.')
    print('Personal email matched.')


def check(client, email):
    verify_account(client, email)
    for kind in ('routes', 'tracks', 'waypoints', 'folders'):
        rows = list(client.items(kind))
        print(f'{kind}: {len(rows)}')
        if not rows:
            continue
        sample = rows[0]
        detail = client.get(kind, sample['id'],
                            public_link=sample.get('public_link'))
        if kind in ('routes', 'tracks', 'waypoints'):
            if not (detail.get('geometry') or {}).get('coordinates'):
                raise GaiaError(f'{kind}: missing sample geometry')
        if kind in ('routes', 'tracks'):
            stats = detail.get('stats') or {}
            if not all(k in stats for k in ('distance', 'ascent', 'descent')):
                raise GaiaError(f'{kind}: incomplete statistics')
        print(f'{kind}: sample detail passed')


def disposable_folder_id(client):
    folder_ids = {row['id'] for row in client.items('folders')
                  if row.get('name') == 'Codex Gaia write test 2026-12-18'}
    if len(folder_ids) != 1:
        raise GaiaError('Expected exactly one disposable folder')
    return next(iter(folder_ids))


def check_folder_create_rename(client, email):
    verify_account(client, email)
    parent = disposable_folder_id(client)
    name = 'Codex folder API test (Python create)'
    renamed = 'Codex folder API test (Python renamed)'
    if any(row.get('name') in (name, renamed)
           for row in client.items('folders', parent_folder_id=parent)):
        raise GaiaError('Disposable subfolder already exists. No POST sent.')
    created = client.create_folder(name, parent_folder_id=parent)
    folder_id = created['id']
    print('Created disposable subfolder:', folder_id)

    def verify(expected_name):
        for attempt in range(5):
            detail = client.get_folder_summary(folder_id)
            if (detail.get('folder') != parent
                    or detail.get('public') is not False):
                raise GaiaError('Subfolder parent or privacy did not match.')
            if detail.get('title') == expected_name:
                return
            if attempt < 4:
                time.sleep(1)
        raise GaiaError('Subfolder title did not read back after the write.')

    verify(name)
    print(f'Created subfolder name and parent {parent} verified by GET.')
    client.rename_folder(folder_id, renamed)
    verify(renamed)
    print(f'Renamed subfolder name and parent {parent} verified by GET.')


def check_folder_move(client, email, folder_id, destination_id):
    verify_account(client, email)
    folder_id, destination_id = str(folder_id), str(destination_id)
    parent = disposable_folder_id(client)
    if destination_id in (parent, folder_id):
        raise GaiaError('Choose a different destination folder.')
    before = client.get_folder_summary(folder_id)
    destination = client.get_folder_summary(destination_id)
    if (before.get('title') != 'Codex folder API test (Python renamed)'
            or before.get('folder') != parent
            or before.get('public') is not False):
        raise GaiaError('Expected the private disposable subfolder.')
    if destination.get('public') is not False or destination.get('is_shared'):
        raise GaiaError('Expected a private, unshared destination folder.')

    content_fields = ('children', 'folders', 'routes', 'waypoints', 'tracks',
                      'areas', 'maps', 'mapSources', 'photos')

    def content_ids(row):
        contents = {}
        for field in content_fields:
            if field not in row:
                continue
            members = row[field]
            if not isinstance(members, list):
                raise GaiaError(f'Unexpected folder {field} response.')
            ids = [item.get('id') if isinstance(item, dict) else item
                   for item in members]
            if any(not isinstance(uid, str) for uid in ids):
                raise GaiaError(f'Missing IDs in folder {field} response.')
            contents[field] = sorted(ids)
        return contents

    baseline = content_ids(before)
    if not baseline.get('waypoints'):
        raise GaiaError('The disposable subfolder is missing its waypoint.')
    client.move_folder(folder_id, destination_id)
    for attempt in range(5):
        after = client.get_folder_summary(folder_id)
        if after.get('folder') == destination_id:
            break
        if attempt < 4:
            time.sleep(1)
    else:
        raise GaiaError('New folder parent did not read back after the move.')
    if (after.get('title') != before['title']
            or after.get('public') is not False
            or content_ids(after) != baseline):
        raise GaiaError('Folder title, privacy or contents differ after move.')
    for waypoint_id in baseline['waypoints']:
        waypoint = client.get('waypoints', waypoint_id)
        if waypoint.get('parent_folder_id') != folder_id:
            raise GaiaError('Waypoint parent differs after folder move.')
    print(f'Folder {folder_id} moved to {destination_id}, verified by GET.')
    print('Folder title, privacy and child IDs verified unchanged by GET.')
    print('Waypoint parent verified by detail GET.')


def check_waypoint_create(client, email, folder_id):
    verify_account(client, email)
    folder_id = str(folder_id)
    parent = disposable_folder_id(client)
    folder = client.get_folder_summary(folder_id)
    if (folder.get('title') != 'Codex folder API test (Python renamed)'
            or folder.get('folder') != parent
            or folder.get('public') is not False):
        raise GaiaError('Expected the private disposable subfolder.')
    name = 'Codex disposable waypoint (Python create)'
    if any(row.get('name') == name for row in client.items(
            'waypoints', parent_folder_id=folder_id)):
        raise GaiaError('Disposable waypoint already exists. No POST sent.')
    coordinates = [-119.521893, 37.750198]
    created = client.create_waypoint(name, *coordinates, folder_id=folder_id)
    print('Created disposable waypoint:', created['id'])
    detail = client.get('waypoints', created['id'])
    if (detail.get('name') != name
            or detail.get('parent_folder_id') != folder_id
            or detail.get('geometry') != {
                'type': 'Point', 'coordinates': coordinates}
            or detail.get('public') is not False):
        raise GaiaError('Waypoint creation GET verification failed.')
    print(f'Waypoint name, coordinates, privacy and parent {folder_id} '
          'verified by GET.')


def check_waypoint_coordinates(client, email, waypoint_id):
    verify_account(client, email)
    folder_id = '5a3489c5-5028-4b9c-9b81-f2fe7fd1937a'
    before = client.get('waypoints', waypoint_id)
    if (before.get('name') != 'Codex disposable waypoint (Python create)'
            or before.get('public') is not False
            or before.get('parent_folder_id') != folder_id
            or before.get('geometry') != {'type': 'Point', 'coordinates': [
                -119.51459739147964, 37.73492674360173]}):
        raise GaiaError(
            'Expected the disposable waypoint at its HAR position.')

    coordinates = [-119.521893, 37.750198]
    client.update_waypoint_coordinates(waypoint_id, *coordinates)
    after = client.get('waypoints', waypoint_id)
    if (after.get('geometry') != {
            'type': 'Point', 'coordinates': coordinates}
            or after.get('parent_folder_id') != folder_id
            or after.get('name') != before['name']
            or after.get('public') is not False):
        raise GaiaError('Waypoint coordinates or metadata did not read back.')
    print(f'Waypoint {after["id"]} coordinates {coordinates} verified by GET.')
    print(f'Same folder {folder_id}, name and privacy verified by GET.')


def check_route_create(client, email, *, in_folder=False):
    verify_account(client, email)
    test_folder_id = disposable_folder_id(client)
    folder_id = test_folder_id if in_folder else None
    name = ('Codex disposable route (Python create in folder)' if in_folder
            else 'Codex disposable route (Python create)')
    if any(row.get('name') == name for row in client.items('routes')):
        raise GaiaError('Test route already exists. No POST sent.')
    segments = [[[-119.533376, 37.745739, 2684.5],
                 [-119.533330, 37.745732, 2684.6],
                 [-119.533282, 37.745941, 2688.5]]]
    created = client.create_route(
        name, segments, notes='Python v3 POST test', folder_id=folder_id)
    print('Created private route:', created['id'])
    detail = client.get('routes', created['id'])
    fields = ('name', 'notes', 'public', 'privacy_level', 'archived',
              'parent_folder_id', 'sync_to_mobile')
    if (any(k not in detail or detail[k] != created[k] for k in fields)
            or not client._matches_route(detail, segments)
            or not (detail.get('stats') or {}).get('distance')):
        raise GaiaError('Check the created route. GET verification failed.')
    if in_folder:
        print(f'Route folder {folder_id} verified by GET.')
    print('Route privacy, metadata, geometry and distance verified by GET.')


def check_route_edit(client, email, route_id):
    verify_account(client, email)
    folder_id = disposable_folder_id(client)
    before = client.get('routes', route_id)
    original_name = 'Codex disposable route (Python create in folder)'
    new_name = 'Codex disposable route (Python route rename)'
    original_notes = 'Python v3 POST test'
    new_notes = 'Python v3 route notes PATCH test'
    allowed_states = (
        (original_name, original_notes),
        (new_name, original_notes),
        (new_name, new_notes),
    )
    state = (before.get('name'), before.get('notes'))
    if (state not in allowed_states
            or before.get('parent_folder_id') != folder_id
            or before.get('privacy_level') != 'private'
            or before.get('public') is not False
            or before.get('archived') is not False):
        raise GaiaError(
            'Disposable route identity, folder or privacy differs.')

    preserved = ('parent_folder_id', 'geometry', 'public', 'privacy_level',
                 'archived', 'sync_to_mobile')

    def verify(expected_name, expected_notes):
        row = client.get('routes', route_id)
        if (row.get('name') != expected_name
                or row.get('notes') != expected_notes
                or any(row.get(k) != before.get(k) for k in preserved)):
            raise GaiaError('Route edit GET verification failed.')

    if before['name'] != new_name:
        client.rename_route(route_id, new_name)
    verify(new_name, before['notes'])
    print(f'Route name and folder {folder_id} verified by GET.')
    if before['notes'] != new_notes:
        client.update_route_notes(route_id, new_notes)
    verify(new_name, new_notes)
    print('Route notes, name, folder, privacy and geometry verified by GET.')


def check_route_geometry(client, email, route_id):
    verify_account(client, email)
    folder_id = disposable_folder_id(client)
    before = client.get('routes', route_id)
    if (before.get('name') != 'Codex disposable route'
            or before.get('parent_folder_id') != folder_id
            or before.get('public') is not False
            or before.get('archived') is not False):
        raise GaiaError('Expected the private disposable route from the HAR.')

    geometry = before.get('geometry') or {}
    coordinates = geometry.get('coordinates')
    original_endpoint = [-119.468976, 37.762383, 2507.796875]
    if (geometry.get('type') != 'MultiLineString'
            or not coordinates or not coordinates[-1]
            or coordinates[-1][-1][:3] != original_endpoint):
        raise GaiaError('Route endpoint differs from the captured baseline.')
    old_stats = before.get('stats')
    keys = ('distance', 'ascent', 'descent')
    if (not isinstance(old_stats, dict)
            or not all(k in old_stats for k in keys)):
        raise GaiaError('The route baseline is missing statistics.')

    # Change one endpoint while keeping the other points and their measures.
    segments = [list(line) for line in coordinates]
    segments[-1][-1] = [-119.468976, 37.763383, 2527.796875]
    client.update_route_geometry(route_id, segments)

    for delay in (0, 5):
        if delay:
            time.sleep(delay)
        after = client.get('routes', route_id)
        if (after.get('parent_folder_id') != folder_id
                or after.get('public') is not False
                or not client._matches_route(after, segments)):
            raise GaiaError(
                'Route geometry or folder GET verification failed.')
        stats = after.get('stats')
        if not isinstance(stats, dict) or not all(k in stats for k in keys):
            raise GaiaError('Route statistics were absent after the edit.')
        print(f'GET after {delay}s verified ID, geometry and folder.')
        print(f'Stats changed since baseline: {stats != old_stats}')
        for key in keys:
            print(f'{key}: {old_stats[key]} -> {stats[key]}')


def check_route_visibility(client, email, route_id):
    verify_account(client, email)
    folder_id = disposable_folder_id(client)
    before = client.get('routes', route_id)
    if (before.get('name') != 'Codex disposable route (Python route rename)'
            or before.get('notes') != 'Python v3 route notes PATCH test'
            or before.get('parent_folder_id') != folder_id
            or before.get('archived') is not False):
        raise GaiaError('Expected the disposable route in the test folder.')

    visibility = (before.get('public'), before.get('privacy_level'))
    if visibility == (False, 'private'):
        client.set_route_public(route_id, True)
    elif visibility != (True, 'public'):
        raise GaiaError('The disposable route has unexpected visibility.')

    after = client.get('routes', route_id)
    if (after.get('public') is not True
            or after.get('privacy_level') != 'public'
            or after.get('parent_folder_id') != folder_id
            or after.get('geometry') != before.get('geometry')):
        raise GaiaError(
            'Route visibility, folder or geometry did not read back.')
    print(f'GET verified public route {after["id"]} in folder {folder_id}.')

    with requests.Session() as anonymous, TemporaryDirectory() as temp_dir:
        anonymous.trust_env = False
        GaiaV3(anonymous).save_route_gpx(
            route_id, Path(temp_dir) / 'disposable-route.gpx')
    print('Route-only GPX downloaded without login.')
    print(GaiaV3.route_gpx_url(route_id))


def check_route_move(client, email, route_id):
    verify_account(client, email)
    folder_id = disposable_folder_id(client)
    before = client.get('routes', route_id)
    expected = {
        'name': 'Codex disposable route (Python create)',
        'notes': 'Python v3 POST test',
        'public': False,
        'privacy_level': 'private',
        'archived': False,
        'sync_to_mobile': False,
    }
    if any(before.get(k) != v for k, v in expected.items()):
        raise GaiaError('Disposable route identity or privacy differs.')
    if 'parent_folder_id' not in before:
        raise GaiaError('Could not determine the current route folder.')
    if before['parent_folder_id'] == folder_id:
        print(f'Disposable route is already in test folder {folder_id}, '
              'verified by GET.')
        return
    if before['parent_folder_id'] is not None:
        raise GaiaError('Disposable route is in a different folder.')

    client.move_route(route_id, folder_id)
    after = client.get('routes', route_id)
    if (after.get('parent_folder_id') != folder_id
            or any(after.get(k) != v for k, v in expected.items())
            or after.get('geometry') != before.get('geometry')):
        raise GaiaError('Route move GET verification failed. '
                        'Check the route.')
    print(f'Disposable route moved into test folder {folder_id} and '
          'verified by GET. Metadata, privacy and geometry match.')


def check_waypoint_edit(client, email, *, rename=False, move=False,
                        archive=False):
    verify_account(client, email)
    folders = {row['id'] for row in client.items('folders')
               if row.get('name') == 'Codex Gaia write test 2026-12-18'}
    if len(folders) != 1:
        raise GaiaError('Expected exactly one disposable folder')
    folder_id = next(iter(folders))
    name = ('Codex disposable waypoint (Python rename)' if move
            else 'Codex disposable waypoint (edited)')
    if archive:
        name = 'Codex disposable waypoint (Python rename)'
    waypoints = {
        row['id'] for row in client.items('waypoints',
                                          parent_folder_id=folder_id)
        if row.get('name') == name
    }
    if len(waypoints) != 1:
        raise GaiaError('Expected exactly one disposable waypoint')
    waypoint_id = next(iter(waypoints))
    before = client.get('waypoints', waypoint_id)
    baseline_notes = ('Python v3 PATCH test' if rename or move
                      else 'HAR edit test')
    expected = {
        'parent_folder_id': folder_id,
        'public': False,
        'name': name,
        'archived': False,
    }
    if not archive:
        expected['notes'] = baseline_notes
    mismatches = [field for field, value in expected.items()
                  if before.get(field) != value]
    if mismatches:
        raise GaiaError('Disposable waypoint baseline differs in: '
                        + ', '.join(mismatches)
                        + '. No update was sent.')
    if move:
        check_waypoint_move(client, before, folder_id)
        return
    if archive:
        check_waypoint_archive(client, before, folder_id)
        return
    if rename:
        field, value = 'name', 'Codex disposable waypoint (Python rename)'
        client.rename_waypoint(waypoint_id, value)
    else:
        field, value = 'notes', 'Python v3 PATCH test'
        client.update_waypoint_notes(waypoint_id, value)
    after = client.get('waypoints', waypoint_id)
    unchanged = ('name', 'notes', 'geometry', 'parent_folder_id', 'public',
                 'sync_to_mobile')
    if after.get(field) != value or any(
            before.get(key) != after.get(key) for key in unchanged
            if key != field):
        raise GaiaError('Waypoint readback did not match the expected edit')
    print(f'Disposable waypoint {field} updated and verified by GET.')


def check_waypoint_move(client, before, folder_id):
    waypoint_id = before['id']
    try:
        client.move_waypoint(waypoint_id, None)
        outside = client.get('waypoints', waypoint_id)
        if ('parent_folder_id' not in outside
                or outside['parent_folder_id'] is not None):
            raise GaiaError('Waypoint did not read back at the top level')
        print('Move out of test folder verified by GET.')
    finally:
        try:
            current = client.get('waypoints', waypoint_id)
            if ('parent_folder_id' in current
                    and current['parent_folder_id'] is None):
                client.move_waypoint(waypoint_id, folder_id)
                current = client.get('waypoints', waypoint_id)
            if current.get('parent_folder_id') != folder_id:
                raise GaiaError('Waypoint folder did not match')
        except GaiaError:
            raise GaiaError('Could not verify restoration. Check the '
                            'disposable waypoint in Gaia.') from None
    fields = ('name', 'notes', 'geometry', 'public', 'sync_to_mobile')
    if any(current.get(key) != before.get(key) for key in fields):
        raise GaiaError('Waypoint returned, but other fields changed')
    print('Move back into test folder verified by GET.')


def check_waypoint_archive(client, before, folder_id):
    waypoint_id = before['id']
    if before.get('archived') is not False:
        raise GaiaError('Disposable waypoint is already archived')
    try:
        archived = client.archive_waypoint(waypoint_id)
        if archived.get('archived') is not True:
            raise GaiaError('Archive response did not confirm the change')
        current = client.get('waypoints', waypoint_id)
        if current.get('archived') is not True:
            raise GaiaError('Archive state did not read back')
        print('Archive verified by GET.')
    finally:
        current = client.get('waypoints', waypoint_id)
        if current.get('archived') is True:
            restored = client.unarchive_waypoint(waypoint_id)
            if restored.get('archived') is not False:
                raise GaiaError('Unarchive response did not confirm restore')
            current = client.get('waypoints', waypoint_id)
        if current.get('archived') is not False:
            raise GaiaError('Could not verify unarchive. Check the waypoint.')
    if current.get('parent_folder_id') != folder_id:
        raise GaiaError('Waypoint is active but no longer in its test folder')
    fields = ('name', 'notes', 'geometry', 'public', 'sync_to_mobile')
    if any(current.get(key) != before.get(key) for key in fields):
        raise GaiaError('Waypoint restored, but other fields changed')
    print('Unarchive and folder membership verified by GET.')


def read_clipboard():
    try:
        result = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive',
             '-Command', 'Get-Clipboard -Raw -ErrorAction Stop'],
            capture_output=True, text=True, timeout=5)
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        sys.exit('Could not read the Windows clipboard.')
    if result.returncode:
        sys.exit('Could not read the Windows clipboard.')
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clipboard', action='store_true',
                        help='Read the sessionid from the Windows clipboard')
    edits = parser.add_mutually_exclusive_group()
    edits.add_argument('--test-waypoint-notes', action='store_true',
                       help='Update and verify the disposable waypoint notes')
    edits.add_argument('--test-waypoint-rename', action='store_true',
                       help='Rename and verify the disposable waypoint')
    edits.add_argument('--test-waypoint-move', action='store_true',
                       help='Move the disposable waypoint out and back')
    edits.add_argument('--test-waypoint-archive', action='store_true',
                       help='Archive and restore the disposable waypoint')
    edits.add_argument('--test-route-create', action='store_true',
                       help='Create and verify one private top-level route')
    edits.add_argument('--test-route-create-in-folder', action='store_true',
                       help='Create and verify a route in the test folder')
    edits.add_argument('--test-route-move', type=UUID, metavar='ROUTE_ID',
                       help='Move the disposable route into the test folder')
    edits.add_argument('--test-route-edit', type=UUID, metavar='ROUTE_ID',
                       help='Rename and edit notes on the disposable route')
    edits.add_argument('--test-folder-create-rename', action='store_true',
                       help='Create and rename a private disposable subfolder')
    edits.add_argument('--test-waypoint-create', type=UUID,
                       metavar='FOLDER_ID',
                       help='Create a waypoint in the disposable subfolder')
    edits.add_argument('--test-route-geometry', type=UUID, metavar='ROUTE_ID',
                       help='Update geometry on the disposable HAR route')
    edits.add_argument('--test-folder-move', type=UUID, nargs=2,
                       metavar=('FOLDER_ID', 'DESTINATION_ID'),
                       help='Move the disposable subfolder and verify it')
    edits.add_argument('--test-waypoint-coordinates', type=UUID,
                       metavar='WAYPOINT_ID',
                       help='Update coordinates on the disposable waypoint')
    edits.add_argument('--test-route-visibility', type=UUID,
                       metavar='ROUTE_ID',
                       help='Publish and verify the disposable route')
    args = parser.parse_args()
    if not sys.stdin.isatty():
        sys.exit('Run in an interactive terminal.')
    email = input('Personal Gaia account email: ').strip()
    if args.clipboard:
        token = read_clipboard()
    else:
        token = getpass.getpass('Personal Gaia sessionid (hidden): ').strip()
    if not token or not token.isascii() or not token.isalnum():
        sys.exit('Expected only the sessionid value.')
    with requests.Session() as session:
        session.trust_env = False
        session.cookies.set('sessionid', token, domain='www.gaiagps.com',
                            path='/', secure=True)
        try:
            client = GaiaV3(session)
            if (args.test_route_create or args.test_route_create_in_folder
                    or args.test_waypoint_create
                    or args.test_waypoint_coordinates
                    or args.test_folder_create_rename or args.test_folder_move
                    or args.test_route_visibility
                    or args.test_route_geometry
                    or args.test_route_move or args.test_route_edit
                    or args.test_waypoint_notes
                    or args.test_waypoint_rename
                    or args.test_waypoint_move
                    or args.test_waypoint_archive):
                # The browser's CSRF cookie must belong to this session.
                if args.clipboard:
                    input('Copy the Gaia csrftoken cookie, then press Enter. ')
                    csrf = read_clipboard()
                else:
                    csrf = getpass.getpass('Gaia csrftoken (hidden): ').strip()
                if not csrf or not csrf.isascii() or not csrf.isalnum():
                    sys.exit('Expected only the csrftoken cookie value.')
                session.cookies.set('csrftoken', csrf, secure=True,
                                    domain='www.gaiagps.com', path='/')
                if args.test_waypoint_coordinates:
                    check_waypoint_coordinates(
                        client, email, args.test_waypoint_coordinates)
                    return
                if args.test_waypoint_create:
                    check_waypoint_create(
                        client, email, args.test_waypoint_create)
                    return
                if args.test_folder_move:
                    check_folder_move(client, email, *args.test_folder_move)
                    return
                if args.test_folder_create_rename:
                    check_folder_create_rename(client, email)
                    return
                if args.test_route_create or args.test_route_create_in_folder:
                    check_route_create(
                        client, email,
                        in_folder=args.test_route_create_in_folder)
                    return
                if args.test_route_move:
                    check_route_move(client, email, args.test_route_move)
                    return
                if args.test_route_visibility:
                    check_route_visibility(
                        client, email, args.test_route_visibility)
                    return
                if args.test_route_geometry:
                    check_route_geometry(client, email,
                                         args.test_route_geometry)
                    return
                if args.test_route_edit:
                    check_route_edit(client, email, args.test_route_edit)
                    return
                check_waypoint_edit(client, email,
                                    rename=args.test_waypoint_rename,
                                    move=args.test_waypoint_move,
                                    archive=args.test_waypoint_archive)
            else:
                check(client, email)
        except GaiaError as exc:
            sys.exit(str(exc))


if __name__ == '__main__':
    main()
