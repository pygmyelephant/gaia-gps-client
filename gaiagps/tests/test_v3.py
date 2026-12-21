"""Synthetic fixtures based on Gaia's observed response shapes."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from unittest.mock import Mock, patch

import requests

from gaiagps.v3 import GaiaError, GaiaV3, SessionExpired


FOLDER = '00000000-0000-4000-8000-000000000001'
ROUTE = '00000000-0000-4000-8000-000000000002'
POINT = '00000000-0000-4000-8000-000000000003'
LINE = {
    'id': ROUTE, 'parent_folder_id': FOLDER, 'name': 'Sample traverse',
    'stats': {'ascent': 12, 'descent': 4, 'distance': 800,
              'moving_speed': None},
    'geometry': {'type': 'MultiLineString', 'coordinates': [
        [[0, 0, 100, 0], [0, 0.001, 112, 1]],
        [[0, 0.001, 112, 1], [0, 0.002, 108, 2]],
    ]},
}
WAYPOINT = {'id': POINT, 'track_id': ROUTE, 'parent_folder_id': FOLDER,
            'geometry': {'type': 'Point', 'coordinates': [0, 0.001]},
            'elevation': 112}


def response(data, status=200):
    result = Mock(status_code=status)
    result.json.return_value = data
    return result


def page(rows, count=None, more=False):
    return response({'results': rows, 'previous': None,
                     'count': len(rows) if count is None else count,
                     'next': 'https://example.invalid/' if more else None})


class TestV3Unit(unittest.TestCase):
    def setUp(self):
        self.session = Mock(spec=requests.Session)
        self.client = GaiaV3(self.session)

    def test_route_gpx_download_saves_original_bytes(self):
        uid = UUID(ROUTE)
        url = f'https://www.gaiagps.com/api/objects/route/{uid}.gpx/'
        self.assertEqual(self.client.route_gpx_url(uid), url)
        self.session.get.assert_not_called()
        gpx = (b'<gpx xmlns="http://www.topografix.com/GPX/1/1">'
               b'<rte><rtept lat="0" lon="0"/></rte></gpx>')
        self.session.get.return_value = Mock(status_code=200, content=gpx)
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'route.gpx'
            self.assertEqual(self.client.save_route_gpx(uid, path), path)
            self.assertEqual(path.read_bytes(), gpx)
            with self.assertRaises(FileExistsError):
                self.client.save_route_gpx(uid, path)
        self.session.get.assert_called_with(
            url, timeout=(5, 30), allow_redirects=False)

    def test_route_gpx_rejects_errors_and_files_with_other_objects(self):
        with self.assertRaises(ValueError):
            self.client.route_gpx_url('../')
        bad_gpx = (b'<gpx xmlns="http://www.topografix.com/GPX/1/1">'
                   b'<rte><rtept lat="0" lon="0"/></rte><trk/></gpx>')
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'route.gpx'
            for status, data in ((403, b''), (200, b'<html/>'),
                                 (200, bad_gpx), (200, b'broken xml')):
                with self.subTest(status=status, data=data):
                    self.session.get.return_value = Mock(
                        status_code=status, content=data)
                    with self.assertRaises(GaiaError):
                        self.client.save_route_gpx(ROUTE, path)
                    self.assertFalse(path.exists())

    def test_pagination(self):
        self.session.get.side_effect = [
            page([WAYPOINT], 2, True), page([{'id': ROUTE}], 2)]
        rows = list(self.client.items('waypoints', route_id=ROUTE,
                                      public_link='sample', limit=1))
        self.assertEqual(rows[0]['track_id'], ROUTE)
        self.assertEqual(len(rows), 2)
        for offset, call in enumerate(self.session.get.call_args_list):
            self.assertEqual(call.args[0],
                             'https://www.gaiagps.com/api/v3/waypoints/')
            self.assertEqual(call.kwargs['params'], {
                'limit': 1, 'offset': offset, 'route-id': ROUTE,
                'public-link': 'sample'})
            self.assertFalse(call.kwargs['allow_redirects'])
            self.assertEqual(call.kwargs['timeout'], (5, 30))

    def test_geometry_and_stats(self):
        self.session.get.return_value = response(LINE)
        for resource in ('routes', 'tracks'):
            obj = self.client.get(resource, ROUTE)
            self.assertEqual(obj['geometry']['coordinates'][1][-1],
                             [0, 0.002, 108, 2])
            self.assertEqual(obj['stats']['ascent'], 12)
            self.assertIsNone(obj['stats']['moving_speed'])

    def test_folder_and_route_lists(self):
        self.session.get.return_value = page([LINE])
        row, = self.client.items('routes', parent_folder_id=FOLDER)
        params = self.session.get.call_args.kwargs['params']
        self.assertEqual(params['parent-folder-id'], row['parent_folder_id'])
        self.assertNotIn('exclude-geometry', params)
        list(self.client.items('routes'))
        params = self.session.get.call_args.kwargs['params']
        self.assertEqual(params['archived'], 'false')
        self.assertEqual(params['exclude-geometry'], 'true')

    def test_duplicate_folder_rows_preserved(self):
        self.session.get.return_value = page([{'id': FOLDER}, {'id': FOLDER}])
        self.assertEqual(len(list(self.client.items('folders'))), 2)

    def test_incomplete_or_repeated_pages(self):
        for replies in ([page([], 1, True)], [page([LINE], 2)],
                        [page([LINE], 2, True), page([LINE], 2)],
                        [response({})], [page([{}])]):
            self.session.get.side_effect = replies
            with self.assertRaises(GaiaError):
                list(self.client.items('routes'))

    def test_errors(self):
        for status in (302, 401, 403, 429, 500):
            self.session.get.return_value = response({}, status)
            error = SessionExpired if status in (302, 401) else GaiaError
            with self.assertRaises(error):
                self.client.get('routes', ROUTE)
        self.session.get.return_value = response(WAYPOINT)
        with self.assertRaises(GaiaError):
            self.client.get('routes', ROUTE)
        self.session.get.return_value.json.side_effect = ValueError()
        with self.assertRaises(GaiaError):
            self.client.get('routes', ROUTE)
        self.session.get.side_effect = requests.Timeout('private')
        with self.assertRaises(GaiaError) as caught:
            self.client.get('routes', ROUTE)
        self.assertNotIn('private', str(caught.exception))

    def test_invalid_queries(self):
        for options in ({'route_id': ROUTE}, {'limit': 0},
                        {'parent_folder_id': '../'}, {'limit': 1001}):
            with self.assertRaises(ValueError):
                list(self.client.items('routes', **options))
        with self.assertRaises(ValueError):
            self.client.get('../', ROUTE)
        self.session.get.assert_not_called()

    def test_patch_waypoint_notes(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        obj = dict(WAYPOINT, notes='')
        self.session.patch.return_value = response(obj)

        self.assertEqual(self.client.update_waypoint_notes(POINT, ''), obj)
        origin = 'https://www.gaiagps.com'
        self.session.patch.assert_called_once_with(
            f'{origin}/api/v3/waypoints/{POINT}/', json={'notes': ''},
            headers={'X-CSRFToken': 'sample', 'Origin': origin,
                     'Referer': f'{origin}/datasummary/waypoint/{POINT}/'},
            timeout=(5, 30), allow_redirects=False)

    def test_patch_requires_csrf_cookie_for_gaia(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='another.example')
        with self.assertRaisesRegex(GaiaError, 'csrftoken'):
            self.client.update_waypoint_notes(POINT, 'test')
        self.session.patch.assert_not_called()

    def test_patch_waypoint_name(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        obj = dict(WAYPOINT, name='New name')
        self.session.patch.return_value = response(obj)

        with self.assertRaises(ValueError):
            self.client.rename_waypoint(POINT, ' ')
        self.session.patch.assert_not_called()
        self.assertEqual(self.client.rename_waypoint(POINT, 'New name'), obj)
        self.assertEqual(self.session.patch.call_args.kwargs['json'],
                         {'name': 'New name'})
        with self.assertRaisesRegex(GaiaError, 'did not confirm'):
            self.client.rename_waypoint(POINT, 'Another name')

    def test_patch_waypoint_folder(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        outside = dict(WAYPOINT, parent_folder_id=None)
        self.session.patch.side_effect = [
            response(outside), response(WAYPOINT), response({'id': POINT})]

        self.assertEqual(self.client.move_waypoint(POINT, None), outside)
        self.assertEqual(self.client.move_waypoint(POINT, FOLDER), WAYPOINT)
        payloads = [call.kwargs['json']
                    for call in self.session.patch.call_args_list]
        self.assertEqual(payloads, [{'parent_folder_id': None},
                                    {'parent_folder_id': FOLDER}])
        with self.assertRaisesRegex(GaiaError, 'did not confirm'):
            self.client.move_waypoint(POINT, None)

    def test_patch_waypoint_archive_state(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        archived = dict(WAYPOINT, archived=True)
        active = dict(WAYPOINT, archived=False)
        self.session.patch.side_effect = [
            response(archived), response(active)]

        self.assertEqual(self.client.archive_waypoint(POINT), archived)
        self.assertEqual(self.client.unarchive_waypoint(POINT), active)
        self.assertEqual(
            [call.kwargs['json']
             for call in self.session.patch.call_args_list],
            [{'archived': True}, {'archived': False}])
        with self.assertRaises(TypeError):
            self.client.set_waypoint_archived(POINT, 1)

    def test_move_route_matches_har_and_supports_top_level(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        origin = 'https://www.gaiagps.com'
        for target in (FOLDER, None):
            updated = dict(LINE, parent_folder_id=target)
            self.session.patch.return_value = response(updated)
            self.assertEqual(self.client.move_route(ROUTE, target), updated)
            self.session.patch.assert_called_with(
                f'{origin}/api/v3/routes/{ROUTE}/',
                json={'id': ROUTE, 'parent_folder_id': target},
                headers={'X-CSRFToken': 'sample', 'Origin': origin,
                         'Referer': f'{origin}/map/'},
                timeout=(5, 30), allow_redirects=False)

    def test_move_route_requires_confirmation(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        for record in ({'id': ROUTE}, dict(LINE, id=POINT),
                       dict(LINE, parent_folder_id=None)):
            self.session.patch.return_value = response(record)
            with self.assertRaisesRegex(GaiaError, 'route folder'):
                self.client.move_route(ROUTE, FOLDER)

    def test_route_metadata_edits_send_only_the_requested_field(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        for edit, field, value in (
                (self.client.rename_route, 'name', 'Updated traverse'),
                (self.client.update_route_notes, 'notes', 'New notes'),
                (self.client.update_route_notes, 'notes', '')):
            with self.subTest(field=field, value=value):
                updated = dict(LINE, **{field: value})
                self.session.patch.return_value = response(updated)
                self.assertEqual(edit(ROUTE, value), updated)
                self.session.patch.assert_called_with(
                    f'https://www.gaiagps.com/api/v3/routes/{ROUTE}/',
                    json={'id': ROUTE, field: value},
                    headers={'X-CSRFToken': 'sample',
                             'Origin': 'https://www.gaiagps.com',
                             'Referer': 'https://www.gaiagps.com/map/'},
                    timeout=(5, 30), allow_redirects=False)
        self.session.patch.return_value = response(LINE)
        with self.assertRaisesRegex(GaiaError, 'route notes'):
            self.client.update_route_notes(ROUTE, 'Unconfirmed notes')

    def test_route_metadata_validation(self):
        with self.assertRaises(ValueError):
            self.client.rename_route(ROUTE, ' ')
        with self.assertRaises(TypeError):
            self.client.rename_route(ROUTE, None)
        with self.assertRaises(TypeError):
            self.client.update_route_notes(ROUTE, None)
        self.session.patch.assert_not_called()

    def test_create_subfolder_with_legacy_post(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        created = {'type': 'FeatureCollection', 'id': FOLDER,
                   'properties': {'id': FOLDER, 'name': 'New folder'},
                   'features': []}
        self.session.post.return_value = response(created, 201)
        with patch('gaiagps.v3.uuid4', return_value=POINT):
            self.assertEqual(self.client.create_folder(
                'New folder', parent_folder_id=ROUTE), created)
        call = self.session.post.call_args
        self.assertEqual(call.args,
                         ('https://www.gaiagps.com/api/objects/folder/',))
        self.assertFalse(call.kwargs['allow_redirects'])
        self.assertEqual(call.kwargs['headers']['X-CSRFToken'], 'sample')
        payload = call.kwargs['json'].copy()
        created_at = payload.pop('time_created')
        self.assertTrue(created_at.endswith('Z'))
        self.assertEqual(payload.pop('updated_date'), created_at)
        self.assertEqual(payload, {
            'localId': POINT, 'title': 'New folder', 'notes': '',
            'type': 'folder', 'parent_folder_id': ROUTE, 'public': False,
            'archived': False, 'writable': True, 'sync_to_mobile': True,
        })

    def test_rename_folder_reads_summary_and_accepts_empty_put_response(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        self.session.get.return_value = response({
            'id': FOLDER, 'folder': ROUTE, 'title': 'Old title',
            'revision': 123, 'notes': 'Keep notes', 'photos': [],
            'tracks': [], 'children': [],
        })
        empty = Mock(status_code=202)
        self.session.put.return_value = empty
        self.assertIsNone(self.client.rename_folder(FOLDER, 'New title'))
        url = f'https://www.gaiagps.com/api/objects/folder/{FOLDER}/'
        self.session.get.assert_called_once_with(
            url + 'summary/', params={}, timeout=(5, 30),
            allow_redirects=False)
        self.session.put.assert_called_once_with(
            url, json={'title': 'New title', 'parent_folder_id': ROUTE,
                       'folder': ROUTE, 'revision': 123,
                       'notes': 'Keep notes', 'photos': []},
            headers={'X-CSRFToken': 'sample',
                     'Origin': 'https://www.gaiagps.com',
                     'Referer': 'https://www.gaiagps.com/map/'},
            timeout=(5, 30), allow_redirects=False)
        empty.json.assert_not_called()

    def test_create_waypoint_in_folder(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        detail = {
            'id': POINT, 'name': 'New waypoint', 'notes': 'Test note',
            'geometry': {'type': 'Point', 'coordinates': [-119.5, 37.75]},
            'archived': False, 'public': False, 'sync_to_mobile': True,
            'parent_folder_id': FOLDER,
        }
        self.session.post.return_value = response([detail], 201)
        with patch('gaiagps.v3.uuid4', return_value=POINT):
            self.assertEqual(self.client.create_waypoint(
                'New waypoint', -119.5, 37.75, notes='Test note',
                folder_id=FOLDER), detail)
            self.session.post.return_value = response(
                [dict(detail, parent_folder_id=None)], 201)
            with self.assertRaisesRegex(GaiaError, POINT):
                self.client.create_waypoint(
                    'New waypoint', -119.5, 37.75, notes='Test note',
                    folder_id=FOLDER)
        call = self.session.post.call_args_list[0]
        self.assertEqual(call.args,
                         ('https://www.gaiagps.com/api/v3/waypoints/',))
        self.assertEqual(call.kwargs['headers']['X-CSRFToken'], 'sample')
        self.assertFalse(call.kwargs['allow_redirects'])
        payload, = call.kwargs['json']
        self.assertEqual({key: payload[key] for key in detail}, detail)
        self.assertEqual(payload['track_id'], '')
        self.assertEqual(payload['marker_type'], 'pin')
        self.session.patch.assert_not_called()

    def test_create_waypoint_validates_inputs_before_post(self):
        for longitude, latitude in ((181, 0), (0, -91), (float('nan'), 0),
                                    (0, float('inf')), (True, 0)):
            with self.assertRaises(ValueError):
                self.client.create_waypoint('Test', longitude, latitude)
        with self.assertRaises(ValueError):
            self.client.create_waypoint(' ', 0, 0)
        with self.assertRaises(ValueError):
            self.client.create_waypoint('Test', 0, 0, folder_id='../')
        self.session.post.assert_not_called()

    def test_update_route_geometry_accepts_server_expanded_points(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        self.session.patch.return_value = response(LINE)
        segments = [[(0, 0, 100), (0, 0.001, 112, 1)],
                    [(0, 0.001, 112), (0, 0.002, 108)]]
        self.assertEqual(self.client.update_route_geometry(ROUTE, segments),
                         LINE)
        self.session.patch.assert_called_once_with(
            f'https://www.gaiagps.com/api/v3/routes/{ROUTE}/',
            json={'id': ROUTE, 'geometry': {
                'type': 'MultiLineString',
                'coordinates': [[list(p) for p in line]
                                for line in segments]}},
            headers={'X-CSRFToken': 'sample',
                     'Origin': 'https://www.gaiagps.com',
                     'Referer': 'https://www.gaiagps.com/map/'},
            timeout=(5, 30), allow_redirects=False)
        segments[0][1] = (0, 0.001, 113, 1)
        with self.assertRaisesRegex(GaiaError, 'route geometry'):
            self.client.update_route_geometry(ROUTE, segments)

    def test_update_route_geometry_validation(self):
        for segments in ([], [[(0, 0, 1)]],
                         [[(0, 0, 0), (0, 0, 0, float('inf'))]]):
            with self.assertRaises(ValueError):
                self.client.update_route_geometry(ROUTE, segments)
        self.session.patch.assert_not_called()

    def test_move_folder_sends_new_parent_and_keeps_current_metadata(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        self.session.get.return_value = response({
            'id': FOLDER, 'folder': ROUTE, 'title': 'Original title',
            'revision': 123, 'notes': 'Original notes', 'photos': [],
            'waypoints': [POINT],
        })
        empty = Mock(status_code=202)
        self.session.put.return_value = empty
        self.assertIsNone(self.client.move_folder(FOLDER, POINT))
        url = f'https://www.gaiagps.com/api/objects/folder/{FOLDER}/'
        self.session.get.assert_called_once_with(
            url + 'summary/', params={}, timeout=(5, 30),
            allow_redirects=False)
        self.session.put.assert_called_once_with(
            url, json={'title': 'Original title', 'parent_folder_id': POINT,
                       'folder': ROUTE, 'revision': 123,
                       'notes': 'Original notes', 'photos': []},
            headers={'X-CSRFToken': 'sample',
                     'Origin': 'https://www.gaiagps.com',
                     'Referer': 'https://www.gaiagps.com/map/'},
            timeout=(5, 30), allow_redirects=False)
        empty.json.assert_not_called()

    def test_move_folder_rejects_self_as_parent(self):
        with self.assertRaises(ValueError):
            self.client.move_folder(FOLDER, FOLDER)
        self.session.get.assert_not_called()
        self.session.put.assert_not_called()

    def test_update_waypoint_coordinates_matches_captured_patch(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        geometry = {'type': 'Point', 'coordinates': [-119.5, 37.75]}
        updated = dict(WAYPOINT, geometry=geometry)
        self.session.patch.return_value = response(updated)
        self.assertEqual(self.client.update_waypoint_coordinates(
            POINT, -119.5, 37.75), updated)
        self.session.patch.assert_called_once_with(
            f'https://www.gaiagps.com/api/v3/waypoints/{POINT}/',
            json={'id': POINT, 'geometry': geometry},
            headers={'X-CSRFToken': 'sample',
                     'Origin': 'https://www.gaiagps.com',
                     'Referer': 'https://www.gaiagps.com/map/'},
            timeout=(5, 30), allow_redirects=False)
        self.session.patch.return_value = response(WAYPOINT)
        with self.assertRaisesRegex(GaiaError, 'geometry'):
            self.client.update_waypoint_coordinates(POINT, -119.5, 37.75)

    def test_update_waypoint_coordinates_validates_before_patch(self):
        for lon, lat in ((181, 0), (0, 91), (False, 0), (0, float('nan'))):
            with self.assertRaises(ValueError):
                self.client.update_waypoint_coordinates(POINT, lon, lat)
        self.session.patch.assert_not_called()

    def test_set_route_public_sends_captured_patch(self):
        self.session.cookies = requests.cookies.RequestsCookieJar()
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        for public in (True, False):
            with self.subTest(public=public):
                updated = dict(LINE, public=public)
                self.session.patch.return_value = response(updated)
                self.assertEqual(self.client.set_route_public(ROUTE, public),
                                 updated)
                self.session.patch.assert_called_with(
                    f'https://www.gaiagps.com/api/v3/routes/{ROUTE}/',
                    json={'id': ROUTE, 'public': public},
                    headers={'X-CSRFToken': 'sample',
                             'Origin': 'https://www.gaiagps.com',
                             'Referer': 'https://www.gaiagps.com/map/'},
                    timeout=(5, 30), allow_redirects=False)
        self.session.patch.return_value = response(dict(LINE, public=False))
        with self.assertRaisesRegex(GaiaError, 'route visibility'):
            self.client.set_route_public(ROUTE, True)

    def test_set_route_public_requires_boolean(self):
        with self.assertRaises(TypeError):
            self.client.set_route_public(ROUTE, 1)
        self.session.patch.assert_not_called()


class TestRouteCreationUnit(unittest.TestCase):
    def setUp(self):
        self.session = requests.Session()
        self.addCleanup(self.session.close)
        self.session.cookies.set('csrftoken', 'sample',
                                 domain='www.gaiagps.com', secure=True)
        self.session.post = Mock()
        self.client = GaiaV3(self.session)
        self.segments = [[p[:3] for p in line]
                         for line in LINE['geometry']['coordinates']]
        self.result = dict(LINE, parent_folder_id=None, archived=False,
                           privacy_level='private', public=False,
                           sync_to_mobile=False, notes='test')
        uid = patch('gaiagps.v3.uuid4', return_value=ROUTE)
        uid.start()
        self.addCleanup(uid.stop)

    def create(self):
        return self.client.create_route(LINE['name'], self.segments,
                                        notes='test')

    def test_create_private_route(self):
        self.session.post.return_value = response([self.result], 201)
        self.assertEqual(self.create(), self.result)
        call = self.session.post.call_args
        self.assertEqual(call.args,
                         ('https://www.gaiagps.com/api/v3/routes/',))
        self.assertFalse(call.kwargs['allow_redirects'])
        self.assertEqual(call.kwargs['timeout'], (5, 30))
        self.assertEqual(call.kwargs['headers'], {
            'X-CSRFToken': 'sample', 'Origin': 'https://www.gaiagps.com',
            'Referer': 'https://www.gaiagps.com/map/'})
        route, = call.kwargs['json']
        self.assertEqual(route['geometry'], {
            'type': 'MultiLineString', 'coordinates': self.segments})
        for key in self.result.keys() - {'geometry', 'stats'}:
            self.assertEqual(route[key], self.result[key])
        self.assertEqual(route['stats']['distance'], 0)
        self.assertEqual(route['activity'], ['hiking'])
        self.assertEqual(route['routing_mode'], 'pedestrian')
        self.assertEqual(route['create_date'], route['last_updated'])
        self.assertTrue(route['create_date'].endswith('Z'))

    def test_create_route_directly_in_folder(self):
        saved = dict(self.result, parent_folder_id=FOLDER)
        self.session.post.return_value = response([saved], 201)
        with patch.object(self.session, 'patch') as move:
            actual = self.client.create_route(
                LINE['name'], self.segments, notes='test',
                folder_id=UUID(FOLDER))
        self.assertEqual(actual, saved)
        route, = self.session.post.call_args.kwargs['json']
        self.assertEqual(route['parent_folder_id'], FOLDER)
        move.assert_not_called()

    def test_create_checks_folder_in_response(self):
        self.session.post.return_value = response([self.result], 201)
        with self.assertRaisesRegex(GaiaError, ROUTE):
            self.client.create_route(
                LINE['name'], self.segments, notes='test', folder_id=FOLDER)

    def test_invalid_input_never_posts(self):
        for segments in ([], [[]], [[[1, 2, 3]]],
                         [[[0, 0], [1, 1]]], [[[0, 0, 0], [0, 91, 0]]],
                         [[[0, 0, 0], [0, 0, float('nan')]]]):
            with self.assertRaises(ValueError):
                self.client.create_route('test', segments)
        with self.assertRaises(ValueError):
            self.client.create_route(' ', self.segments)
        with self.assertRaises(ValueError):
            self.client.create_route('test', self.segments, folder_id='../')
        self.session.post.assert_not_called()

    def test_requires_gaia_csrf(self):
        self.session.cookies.clear()
        with self.assertRaisesRegex(GaiaError, 'csrftoken'):
            self.create()
        self.session.post.assert_not_called()

    def test_unconfirmed_creation(self):
        row = self.result
        for data in (row, [], [row, row], [None], [dict(row, id=POINT)],
                     [dict(row, public=True)], [dict(row, geometry={})]):
            self.session.post.return_value = response(data, 201)
            with self.assertRaisesRegex(GaiaError, ROUTE):
                self.create()
        self.session.post.return_value = response([row], 200)
        with self.assertRaisesRegex(GaiaError, 'HTTP 200'):
            self.create()
        self.session.post.return_value = response({}, 302)
        with self.assertRaises(SessionExpired):
            self.create()

    def test_timeout_reports_id_without_retry(self):
        self.session.post.side_effect = requests.Timeout('sensitive')
        with self.assertRaisesRegex(GaiaError, ROUTE) as error:
            self.create()
        self.assertNotIn('sensitive', str(error.exception))
        self.session.post.assert_called_once()
