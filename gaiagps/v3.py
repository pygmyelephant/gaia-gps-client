"""Access to the Gaia GPS web client's v3 resources."""

from http.cookies import SimpleCookie
from uuid import UUID

import requests
from requests.cookies import get_cookie_header


class GaiaError(RuntimeError):
    """Gaia rejected a request or returned an unexpected response."""


class SessionExpired(GaiaError):
    """The supplied session needs authentication."""


class GaiaV3:
    """Use an authenticated requests.Session owned by the caller."""

    _base = 'https://www.gaiagps.com/api/v3/'
    _details = ('folders', 'routes', 'tracks', 'waypoints')
    _collections = _details + ('areas', 'photos')

    def __init__(self, session, timeout=(5, 30)):
        self._session = session
        self.timeout = timeout

    def _get(self, path, params):
        # Query strings may contain private sharing keys.
        try:
            response = self._session.get(
                self._base + path, params=params, timeout=self.timeout,
                allow_redirects=False)
        except requests.RequestException:
            raise GaiaError('Gaia request failed') from None
        return self._json_response(response)

    @staticmethod
    def _json_response(response):
        status = response.status_code
        if status == 401 or 300 <= status < 400:
            raise SessionExpired('Check your Gaia session')
        if status != 200:
            raise GaiaError(f'Gaia returned HTTP {status}')
        try:
            data = response.json()
        except ValueError:
            raise GaiaError('Expected JSON from Gaia') from None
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

    def _patch_waypoint(self, waypoint_id, field, value):
        uid = str(UUID(str(waypoint_id)))
        url = f'{self._base}waypoints/{uid}/'
        prepared = requests.Request('PATCH', url).prepare()
        cookies = SimpleCookie(
            get_cookie_header(self._session.cookies, prepared) or '')
        token = cookies.get('csrftoken')
        if token is None or not token.value:
            raise GaiaError('A Gaia csrftoken cookie is required for edits')
        origin = 'https://www.gaiagps.com'
        headers = {
            'X-CSRFToken': token.value,
            'Origin': origin,
            'Referer': f'{origin}/datasummary/waypoint/{uid}/',
        }
        try:
            response = self._session.patch(
                url, json={field: value}, headers=headers,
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
