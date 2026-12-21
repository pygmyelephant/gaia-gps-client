"""Access to the Gaia GPS web client's v3 resources."""

from datetime import datetime, timezone
from http.cookies import SimpleCookie
from math import isfinite
from pathlib import Path
from uuid import UUID, uuid4
from xml.etree import ElementTree

import requests
from requests.cookies import get_cookie_header


class GaiaError(RuntimeError):
    """Gaia rejected a request or returned an unexpected response."""


class SessionExpired(GaiaError):
    """The supplied session needs authentication."""


class GaiaV3:
    """Use an authenticated requests.Session owned by the caller."""

    _base = 'https://www.gaiagps.com/api/v3/'
    _folder_base = 'https://www.gaiagps.com/api/objects/folder/'
    _details = ('folders', 'routes', 'tracks', 'waypoints')
    _collections = _details + ('areas', 'photos')

    def __init__(self, session, timeout=(5, 30)):
        self._session = session
        self.timeout = timeout

    def _get(self, path, params):
        return self._get_url(self._base + path, params)

    def _get_url(self, url, params):
        # Query strings may contain private sharing keys.
        try:
            response = self._session.get(
                url, params=params, timeout=self.timeout,
                allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Gaia request failed') from None
        return self._json_response(response)

    @staticmethod
    def _check_status(response, expected_status):
        status = response.status_code
        if status == 401 or 300 <= status < 400:
            raise SessionExpired('Check your Gaia session')
        if status != expected_status:
            raise GaiaError(f'Gaia returned HTTP {status}')

    @classmethod
    def _decode(cls, response, expected_status):
        cls._check_status(response, expected_status)
        try:
            data = response.json()
        except ValueError:
            raise GaiaError('Expected JSON from Gaia') from None
        return data

    @classmethod
    def _json_response(cls, response):
        data = cls._decode(response, 200)
        if not isinstance(data, dict):
            raise GaiaError('Expected a JSON object')
        return data

    def get(self, resource, object_id, *, public_link=None):
        """Return a single detail dictionary, including any geometry."""
        if resource not in self._details:
            raise ValueError('Unsupported detail resource')
        params = {}
        if public_link:
            params['public-link'] = public_link
        uid = str(UUID(str(object_id)))
        data = self._get(f'{resource}/{uid}/', params)
        if data.get('id') != uid:
            raise GaiaError('Unexpected object ID')
        return data

    @staticmethod
    def route_gpx_url(route_id):
        """Return Gaia's direct GPX download URL for a route UUID."""
        uid = str(UUID(str(route_id)))
        return f'https://www.gaiagps.com/api/objects/route/{uid}.gpx/'

    def save_route_gpx(self, route_id, destination):
        """Save Gaia's route-only GPX to a new file and return its Path."""
        url = self.route_gpx_url(route_id)
        try:
            response = self._session.get(
                url, timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Gaia GPX download failed') from None
        self._check_status(response, 200)
        data = response.content
        try:
            root = ElementTree.fromstring(data)
        except ElementTree.ParseError:
            raise GaiaError('Expected a GPX file from Gaia') from None

        namespaces = ('{http://www.topografix.com/GPX/1/1}',
                      '{http://www.topografix.com/GPX/1/0}')
        namespace = next((ns for ns in namespaces if root.tag == ns + 'gpx'),
                         None)
        if namespace is None:
            raise GaiaError('Expected a GPX file from Gaia')
        routes = root.findall(namespace + 'rte')
        if (len(routes) != 1
                or routes[0].find(namespace + 'rtept') is None
                or root.find(namespace + 'trk') is not None
                or root.find(namespace + 'wpt') is not None):
            raise GaiaError('Expected one route without tracks or waypoints')

        path = Path(destination)
        with path.open('xb') as output:
            output.write(data)
        return path

    def get_folder_summary(self, folder_id):
        """Read the legacy folder summary, including its parent in folder."""
        uid = str(UUID(str(folder_id)))
        data = self._get_url(f'{self._folder_base}{uid}/summary/', {})
        if data.get('id') != uid:
            raise GaiaError('Unexpected folder ID')
        return data

    def create_folder(self, name, *, parent_folder_id):
        """Create a private subfolder and return the creation response."""
        self._validate_folder_name(name)
        parent = str(UUID(str(parent_folder_id)))
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        now = now.replace('+00:00', 'Z')
        payload = {
            'localId': str(uuid4()), 'title': name, 'notes': '',
            'time_created': now, 'updated_date': now, 'archived': False,
            'type': 'folder', 'public': False, 'writable': True,
            'sync_to_mobile': True, 'parent_folder_id': parent,
        }
        url = self._folder_base
        headers = self._write_headers('POST', url, '/map/')
        try:
            response = self._session.post(
                url, json=payload, headers=headers,
                timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Folder creation outcome unknown. '
                            'Check the parent before retrying.') from None
        data = self._decode(response, 201)
        props = data.get('properties') if isinstance(data, dict) else None
        if (not isinstance(props, dict)
                or data.get('type') != 'FeatureCollection'
                or not isinstance(data.get('id'), str)
                or props.get('id') != data['id'] or props.get('name') != name):
            raise GaiaError('Gaia did not confirm folder creation. '
                            'Check the parent before retrying.')
        try:
            UUID(data['id'])
        except ValueError:
            raise GaiaError('Gaia returned an invalid folder ID.') from None
        return data

    def rename_folder(self, folder_id, name):
        """Submit a folder rename. Read its summary to confirm the title."""
        self._validate_folder_name(name)
        self._update_folder(folder_id, name=name)

    def move_folder(self, folder_id, parent_folder_id):
        """Submit a move to another folder. Read the summary to confirm."""
        uid = str(UUID(str(folder_id)))
        parent = str(UUID(str(parent_folder_id)))
        if uid == parent:
            raise ValueError('A folder cannot be its own parent')
        self._update_folder(uid, parent=parent)

    def _update_folder(self, folder_id, *, name=None, parent=None):
        uid = str(UUID(str(folder_id)))
        url = f'{self._folder_base}{uid}/'
        headers = self._write_headers('PUT', url, '/map/')
        summary = self.get_folder_summary(uid)
        # Match the web client's PUT fields and preserve server metadata.
        fields = (
            'notes', 'time_created', 'updated_date', 'sync_to_mobile',
            'last_updated_on_server', 'deleted', 'public', 'revision',
            'date_group', 'cover_photo_id', 'path', 'imported', 'folder',
            'is_shared', 'access', 'preferred_link', 'writable',
            'created_by', 'photos', 'trackstats',
        )
        if 'folder' not in summary or 'revision' not in summary:
            raise GaiaError('Folder summary is missing its parent or revision')
        payload = {key: summary[key] for key in fields if key in summary}
        if name is None:
            name = summary.get('title')
            if not isinstance(name, str) or not name.strip():
                raise GaiaError('Folder summary is missing its title')
        # In a move, folder still describes the current parent.
        payload.update(title=name, parent_folder_id=(
            summary['folder'] if parent is None else parent))
        try:
            response = self._session.put(
                url, json=payload, headers=headers,
                timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Folder update outcome unknown. '
                            'Read the folder before retrying.') from None
        self._check_status(response, 202)

    @staticmethod
    def _validate_folder_name(name):
        if not isinstance(name, str):
            raise TypeError('Expected folder name as a string')
        if not name.strip():
            raise ValueError('Folder name cannot be blank')

    def create_waypoint(self, name, longitude, latitude, *, notes='',
                        folder_id=None):
        """Create a private pin using longitude and latitude in degrees."""
        if not isinstance(name, str) or not isinstance(notes, str):
            raise TypeError('Expected name and notes as strings')
        if not name.strip():
            raise ValueError('Waypoint name cannot be blank')
        geometry = self._waypoint_point(longitude, latitude)
        parent = None if folder_id is None else str(UUID(str(folder_id)))
        uid = str(uuid4())
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        now = now.replace('+00:00', 'Z')
        expected = {
            'id': uid, 'name': name, 'notes': notes, 'public': False,
            'archived': False, 'parent_folder_id': parent,
            'geometry': geometry,
            'sync_to_mobile': True,
        }
        waypoint = {
            **expected, 'type': 'waypoint', 'isLocallyCreated': True,
            'access_level': 'OWNER', 'attr': None, 'created_by': None,
            'create_date': now, 'last_updated': now, 'elevation': None,
            'imported': False, 'marker_color': '#F42410',
            'marker_data': 'e30=', 'marker_decoration': '',
            'marker_type': 'pin', 'public_link': None, 'track_id': '',
            'track_order': None,
        }
        url = self._base + 'waypoints/'
        headers = self._write_headers('POST', url, '/map/')
        try:
            response = self._session.post(
                url, json=[waypoint], headers=headers, timeout=self.timeout,
                allow_redirects=False)
            rows = self._decode(response, 201)
        except SessionExpired:
            raise
        except (requests.RequestException, GaiaError) as exc:
            reason = (str(exc) if isinstance(exc, GaiaError)
                      else 'Transport error')
            raise GaiaError(
                f'{reason}. Check waypoint {uid} before retrying.') from None
        if (not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], dict)
                or any(k not in rows[0] or rows[0][k] != v
                       for k, v in expected.items())):
            raise GaiaError(f'Check waypoint {uid}. Creation unconfirmed.')
        return rows[0]

    def update_waypoint_coordinates(self, waypoint_id, longitude, latitude):
        """Replace a waypoint's position using degrees in lon, lat order."""
        geometry = self._waypoint_point(longitude, latitude)
        return self._patch_waypoint(waypoint_id, 'geometry', geometry)

    @staticmethod
    def _waypoint_point(longitude, latitude):
        coordinates = [longitude, latitude]
        if (not all(type(v) in (float, int) for v in coordinates)
                or not -180 <= longitude <= 180
                or not -90 <= latitude <= 90):
            raise ValueError('Expected valid longitude and latitude')
        return {'type': 'Point', 'coordinates': coordinates}

    def update_waypoint_notes(self, waypoint_id, notes):
        """Replace a waypoint's notes and return the updated record."""
        if not isinstance(notes, str):
            raise TypeError('Expected notes as a string')
        return self._patch_waypoint(waypoint_id, 'notes', notes)

    def rename_waypoint(self, waypoint_id, name):
        """Rename a waypoint and return the updated record."""
        if not isinstance(name, str):
            raise TypeError('Expected name as a string')
        if not name.strip():
            raise ValueError('Waypoint name cannot be blank')
        return self._patch_waypoint(waypoint_id, 'name', name)

    def move_waypoint(self, waypoint_id, folder_id):
        """Move a waypoint to a folder, or to the top level with None."""
        target = None if folder_id is None else str(UUID(str(folder_id)))
        return self._patch_waypoint(waypoint_id, 'parent_folder_id', target)

    def rename_route(self, route_id, name):
        """Rename a route and return the updated record."""
        if not isinstance(name, str):
            raise TypeError('Expected name as a string')
        if not name.strip():
            raise ValueError('Route name cannot be blank')
        return self._patch_route(route_id, 'name', name, 'route name')

    def update_route_notes(self, route_id, notes):
        """Replace a route's notes and return the updated record."""
        if not isinstance(notes, str):
            raise TypeError('Expected notes as a string')
        return self._patch_route(route_id, 'notes', notes, 'route notes')

    def set_route_public(self, route_id, public):
        """Set a route's public flag and return the updated record."""
        if not isinstance(public, bool):
            raise TypeError('Expected public as a boolean')
        return self._patch_route(route_id, 'public', public,
                                 'route visibility')

    def move_route(self, route_id, folder_id):
        """Move a route to a folder, or to the top level with None."""
        target = None if folder_id is None else str(UUID(str(folder_id)))
        return self._patch_route(
            route_id, 'parent_folder_id', target, 'route folder')

    def update_route_geometry(self, route_id, segments):
        """Replace the full route path using segments of XYZ or XYZM points."""
        coordinates = self._route_coordinates(segments, dimensions=(3, 4))
        geometry = {'type': 'MultiLineString', 'coordinates': coordinates}
        return self._patch_route(route_id, 'geometry', geometry,
                                 'route geometry')

    def _patch_route(self, route_id, field, value, label):
        uid = str(UUID(str(route_id)))
        url = f'{self._base}routes/{uid}/'
        headers = self._write_headers('PATCH', url, '/map/')
        try:
            response = self._session.patch(
                url, json={'id': uid, field: value},
                headers=headers, timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Route edit outcome unknown. '
                            'Read the route before retrying.') from None
        data = self._json_response(response)
        if field == 'geometry':
            confirmed = self._matches_route(data, value['coordinates'])
        elif field == 'public':
            confirmed = data.get('public') is value
        else:
            confirmed = field in data and data[field] == value
        if data.get('id') != uid or not confirmed:
            raise GaiaError(f'Gaia did not confirm the requested {label}')
        return data

    def set_waypoint_archived(self, waypoint_id, archived):
        """Set a waypoint's archived state."""
        if not isinstance(archived, bool):
            raise TypeError('Expected archived as a boolean')
        return self._patch_waypoint(waypoint_id, 'archived', archived)

    def archive_waypoint(self, waypoint_id):
        """Archive a waypoint."""
        return self.set_waypoint_archived(waypoint_id, True)

    def unarchive_waypoint(self, waypoint_id):
        """Unarchive a waypoint."""
        return self.set_waypoint_archived(waypoint_id, False)

    def _write_headers(self, method, url, referer):
        prepared = requests.Request(method, url).prepare()
        cookies = SimpleCookie(
            get_cookie_header(self._session.cookies, prepared) or '')
        token = cookies.get('csrftoken')
        if token is None or not token.value:
            raise GaiaError('A Gaia csrftoken cookie is required for edits')
        origin = 'https://www.gaiagps.com'
        return {
            'X-CSRFToken': token.value,
            'Origin': origin,
            'Referer': origin + referer,
        }

    def create_route(self, name, segments, *, notes='', folder_id=None):
        """Create a private hike from segments of (lon, lat, elevation_m).

        Pass a folder UUID to create it there, or None for the top level.
        """
        if not isinstance(name, str) or not isinstance(notes, str):
            raise TypeError('Expected name and notes as strings')
        if not name.strip():
            raise ValueError('Route name cannot be blank')
        target = None if folder_id is None else str(UUID(str(folder_id)))
        coordinates = self._route_coordinates(segments)

        uid = str(uuid4())
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        now = now.replace('+00:00', 'Z')
        expected = {
            'id': uid, 'name': name, 'notes': notes, 'archived': False,
            'parent_folder_id': target, 'privacy_level': 'private',
            'public': False, 'sync_to_mobile': False,
        }
        route = {
            **expected, 'type': 'route', 'isLocallyCreated': True,
            'geometry': {'type': 'MultiLineString',
                         'coordinates': coordinates},
            'access_level': 'OWNER', 'activity': ['hiking'],
            'routing_mode': 'pedestrian', 'hex_color': '#4ABD32',
            'create_date': now, 'last_updated': now, 'imported': False,
            'copied_track_id': None, 'cover_photo_id': None,
            'created_by': None, 'public_link': None,
            'stats': {'ascent': 0, 'descent': 0, 'distance': 0,
                      'max_elevation': None, 'min_elevation': None},
        }
        url = self._base + 'routes/'
        headers = self._write_headers('POST', url, '/map/')
        try:
            response = self._session.post(
                url, json=[route], headers=headers, timeout=self.timeout,
                allow_redirects=False)
            rows = self._decode(response, 201)
        except SessionExpired:
            raise
        except (requests.RequestException, GaiaError) as exc:
            reason = (str(exc) if isinstance(exc, GaiaError)
                      else 'Transport error')
            raise GaiaError(
                f'{reason}. Check route {uid} before retrying.') from None
        if (not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], dict)
                or any(k not in rows[0] or rows[0][k] != v
                       for k, v in expected.items())
                or not self._matches_route(rows[0], coordinates)):
            raise GaiaError(
                f'Creation unconfirmed. Check route {uid} before retrying.')
        return rows[0]

    @staticmethod
    def _route_coordinates(segments, *, dimensions=(3,)):
        coordinates = []
        for segment in segments:
            line = []
            for point in segment:
                if (not isinstance(point, (list, tuple))
                        or len(point) not in dimensions
                        or not all(type(v) in (float, int) and isfinite(v)
                                   for v in point)
                        or not -180 <= point[0] <= 180
                        or not -90 <= point[1] <= 90):
                    raise ValueError('Expected longitude, latitude, elevation')
                line.append(list(point))
            if len(line) < 2:
                raise ValueError('Each segment needs at least two points')
            coordinates.append(line)
        if not coordinates:
            raise ValueError('Expected at least one segment')
        return coordinates

    @staticmethod
    def _matches_route(row, coordinates):
        # Gaia appends a fourth ordinate to submitted XYZ points.
        geometry = row.get('geometry')
        if (not isinstance(geometry, dict)
                or geometry.get('type') != 'MultiLineString'):
            return False
        lines = geometry.get('coordinates')
        return (isinstance(lines, list) and len(lines) == len(coordinates)
                and all(isinstance(line, list) and len(line) == len(expected)
                        and all(isinstance(point, list)
                                and point[:len(sent)] == sent
                                for point, sent in zip(line, expected))
                        for line, expected in zip(lines, coordinates)))

    def _patch_waypoint(self, waypoint_id, field, value):
        uid = str(UUID(str(waypoint_id)))
        url = f'{self._base}waypoints/{uid}/'
        payload = {field: value}
        referer = f'/datasummary/waypoint/{uid}/'
        if field == 'geometry':
            payload['id'] = uid
            referer = '/map/'
        headers = self._write_headers('PATCH', url, referer)
        try:
            response = self._session.patch(
                url, json=payload, headers=headers,
                timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Waypoint edit outcome unknown. '
                            'Read the waypoint before retrying.') from None
        data = self._json_response(response)
        if (data.get('id') != uid or field not in data
                or data[field] != value):
            raise GaiaError(f'Gaia did not confirm the requested {field}')
        return data

    def items(self, resource, *, parent_folder_id=None, route_id=None,
              track_id=None, waypoint_id=None, public_link=None,
              archived=None, exclude_geometry=None, limit=500):
        """Yield dictionaries across pages. See doc/source/v3.rst."""
        if resource not in self._collections:
            raise ValueError('Unsupported collection')
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Choose a page size from 1 to 1000')
        params = {'limit': limit, 'offset': 0}
        filters = [
            ('parent-folder-id', parent_folder_id, self._collections),
            ('route-id', route_id, ('waypoints',)),
            ('track-id', track_id, ('waypoints', 'photos')),
            ('waypoint-id', waypoint_id, ('photos',)),
        ]
        related = False
        for key, value, allowed in filters:
            if value is not None:
                if related or resource not in allowed:
                    raise ValueError('Invalid relationship filter')
                related = True
                params[key] = str(UUID(str(value)))
        if public_link:
            params['public-link'] = public_link
        if archived is None and not related and resource in self._details:
            archived = False
        if archived is not None:
            if not isinstance(archived, bool):
                raise ValueError('Expected a boolean for archived')
            params['archived'] = str(archived).lower()
        if exclude_geometry is None:
            exclude_geometry = resource in ('tracks', 'routes') and not related
        if exclude_geometry:
            if resource not in ('routes', 'tracks', 'areas'):
                raise ValueError('Cannot exclude geometry here')
            params['exclude-geometry'] = 'true'

        seen_pages = set()
        while True:
            page = self._get(resource + '/', params.copy())
            rows = page.get('results')
            count = page.get('count')
            if (not isinstance(rows, list) or type(count) is not int
                    or 'next' not in page):
                raise GaiaError('Invalid collection response')
            # Never follow a server-supplied URL with the caller's cookies.
            params['offset'] += len(rows)
            more = params['offset'] < count
            if (params['offset'] > count or more != bool(page['next'])
                    or (more and not rows)):
                raise GaiaError('Inconsistent pagination')
            # Gaia can return multiple folder rows with the same UUID.
            ids = tuple(row.get('id') if isinstance(row, dict) else None
                        for row in rows)
            if not all(isinstance(uid, str) and uid for uid in ids):
                raise GaiaError('Missing object ID')
            if ids in seen_pages:
                raise GaiaError('Repeated page')
            seen_pages.add(ids)
            yield from rows
            if not more:
                return
