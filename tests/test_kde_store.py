import base64
import contextlib
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

import requests

from scripts import kde_store as store


LOGIN = '''<form method="post"><input name="email"><input name="password" type="password">
<input type="hidden" name="csrf" value="test-token"><input type="hidden" name="twit" value="">
<input type="hidden" name="redirect_url" value=""></form>'''
EDIT = '''<form id="add-product-form" method="post" action="" enctype="multipart/form-data">
<input type="hidden" name="project_id" value="2365355">
<input name="title" value="CodexBar-KDE"><input name="version" value="0.5.0">
<input name="link_1" type="url">
<input name="source_url" value="https://github.com/EvilFreelancer/CodexBar-KDE">
<textarea name="description">Тест &amp; B</textarea>
<select multiple name="tagsuser[]"><option selected>kde</option><option selected>widget</option></select>
<input type="hidden" name="project_category_id" value="706">
<select name="license_tag_id"><option value="7" selected>MIT</option></select>
<input type="hidden" name="online_picture[1]" value="panel.png">
<input type="hidden" name="image_small" value="logo.png"><input type="file" name="upload">
</form>'''
UPDATED = EDIT.replace('0.5.0', '0.5.1')


def response(body='', status=200, location=''):
    result = requests.Response()
    result.status_code = status
    result.headers.update({'Location': location, 'Content-Type': 'text/html; charset=UTF-8'})
    result._content = body.encode('utf-8')
    return result


def insert(page, fields):
    return page.replace('</form>', fields + '</form>')


class StoreTest(unittest.TestCase):
    def setUp(self):
        release = patch.object(store, 'check_release')
        self.release = release.start()
        self.addCleanup(release.stop)
        listing = patch.object(store, 'check_listing')
        self.listing = listing.start()
        self.addCleanup(listing.stop)
        self.session = Mock(spec=requests.Session)
        self.session.get.side_effect = [response(LOGIN), response(EDIT), response(EDIT), response(UPDATED)]
        self.session.post.return_value = response(status=302)

    def run_sync(self, apply=True):
        store.sync(self.session, '0.5.1', 'user', 'dummy', apply=apply)

    def test_round_trip(self):
        self.run_sync()
        self.assertEqual(self.release.call_count, 3)
        login, save = self.session.post.call_args_list
        self.assertEqual(login.args[0], store.LOGIN)
        self.assertEqual(dict(login.kwargs['data']), {
            'email': 'user', 'password': 'dummy', 'csrf': 'test-token', 'twit': '', 'redirect_url': '',
        })
        self.assertEqual(save.args[0], store.EDIT)
        self.assertEqual([c.args[0] for c in self.listing.call_args_list], ['0.5.0', '0.5.1'])
        fields = [(k, value) for k, (_, value) in save.kwargs['files']]
        self.assertEqual(dict(fields)['version'], '0.5.1')
        self.assertEqual(dict(fields)['link_1'], store.HOME)
        self.assertEqual(dict(fields)['description'], 'Тест & B')
        self.assertEqual(dict(fields)['image_small'], 'logo.png')
        self.assertNotIn('upload', dict(fields))
        self.assertEqual([v for k, v in fields if k == 'tagsuser[]'], ['kde', 'widget'])
        for call in self.session.method_calls:
            self.assertEqual(call.kwargs['timeout'], 30)
            self.assertFalse(call.kwargs['allow_redirects'])
            self.assertIn(call.args[0], (store.LOGIN, store.EDIT))

    def test_dry_run_and_repeat_only_post_login(self):
        self.run_sync(apply=False)
        self.session.post.assert_called_once()
        self.listing.assert_called_once()
        self.assertEqual(self.listing.call_args.args[0], '0.5.0')
        self.session.reset_mock()
        self.session.get.side_effect = [response(LOGIN), response(UPDATED)]
        self.run_sync()
        self.session.post.assert_called_once()
        self.assertEqual(self.listing.call_args.args[0], '0.5.1')

    def test_outgoing_fields_must_be_unique_and_present(self):
        base = [('version', '0.5.0'), ('link_1', '')]
        for values in [base[:1], base[1:], base + base[:1], base + base[1:]]:
            with self.assertRaises(store.StoreError):
                store.submission(values, '0.5.1')

    def test_refuse_ambiguous_or_unexpected_form_before_save(self):
        for page in [EDIT.replace('2365355', '7'), EDIT.replace('link_1', 'other'),
                     EDIT.replace('name="link_1"', 'name="link_1" value="https://example.org/"'),
                     EDIT.replace('0.5.0', '0.6.0'), EDIT.replace('0.5.0', 'invalid'),
                     EDIT.replace('action=""', 'action="https://example.org/"'),
                     EDIT.replace('selected', 'selected disabled'), EDIT + EDIT]:
            with self.subTest(page=page):
                self.session.reset_mock()
                self.session.get.side_effect = [response(LOGIN), response(page)]
                with self.assertRaises(store.StoreError):
                    self.run_sync()
                self.session.post.assert_called_once()

    def test_no_login_on_unexpected_form(self):
        for page in [LOGIN.replace('<form ', '<form action="/other" '),
                     LOGIN.replace('email', 'other'), LOGIN.replace('test-token', ''),
                     LOGIN.replace('type="password"', 'type="text"')]:
            with self.subTest(page=page):
                self.session.get.side_effect = [response(page)]
                with self.assertRaises(store.StoreError):
                    self.run_sync()
                self.session.post.assert_not_called()

    def test_stop_on_redirect_requiring_post_replay(self):
        self.session.post.return_value = response(status=307)
        with self.assertRaises(store.StoreError):
            self.run_sync()
        self.session.post.assert_called_once()

    def test_verify_save_and_preserved_fields(self):
        for page in [EDIT, UPDATED.replace('logo.png', 'changed.png')]:
            self.session.get.side_effect = [response(LOGIN), response(EDIT), response(EDIT), response(page)]
            with self.assertRaises(store.StoreError):
                self.run_sync()

    def test_missing_editor_content_stops_before_save(self):
        for name in ['tagsuser[]', 'online_picture[1]', 'image_small', 'project_category_id', 'license_tag_id']:
            with self.subTest(field=name):
                page = EDIT.replace(f'name="{name}"', '')
                self.session.get.side_effect = [response(LOGIN)] + [response(page)] * 3
                self.session.reset_mock()
                with self.assertRaises(store.StoreError):
                    self.run_sync()
                self.session.post.assert_called_once()

    def test_release_change_stops_write_or_confirmation(self):
        for results, posts in [(['a', 'b'], 1), (['a', 'a', 'b'], 2)]:
            self.release.side_effect = results
            self.session.reset_mock()
            self.session.get.side_effect = [response(LOGIN), response(EDIT), response(EDIT), response(UPDATED)]
            with self.assertRaises(store.StoreError):
                self.run_sync()
            self.assertEqual(self.session.post.call_count, posts)

    def test_require_exact_apply_flag(self):
        with patch('sys.argv', ['kde_store.py', '--a']), patch.object(store, 'sync') as sync:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                store.main()
            self.assertEqual(exc.exception.code, 2)
            self.release.assert_not_called()
            sync.assert_not_called()

    def test_http_equiv_charset(self):
        r = response('<meta http-equiv="Content-Type" content="text/html; charset=UTF-8">' + EDIT)
        r.headers['Content-Type'] = 'text/html'
        self.assertEqual(store.parse_page(r).xpath('//textarea/text()'), ['Тест & B'])
        r._content = r.content.replace(b'UTF-8', b'latin1')
        r.headers['Content-Type'] = 'text/html; charset=UTF-8'
        with self.assertRaises(store.StoreError):
            store.parse_page(r)

    def test_bad_controls_cannot_silently_change_the_submission(self):
        duplicate = '<input name="version" disabled value="0.5.0"><input name="version"'
        for page in [EDIT.replace('<input name="version"', duplicate),
                     EDIT.replace('type="url"', 'type="file"'),
                     EDIT.replace('0.5.0', '0.05.01'),
                     EDIT.replace('multipart/form-data', 'text/plain'),
                     EDIT.replace('name="title"', 'name="title" form="other"'),
                     insert(EDIT, '<fieldset disabled><input name="other" value="x"></fieldset>'),
                     EDIT + '<input form="add-product-form" name="extra" value="x">']:
            with self.subTest(page=page):
                self.session.reset_mock()
                self.session.get.side_effect = [response(LOGIN)] + [response(page)] * 3
                with self.assertRaises(store.StoreError):
                    self.run_sync()
                self.session.post.assert_called_once()

    def test_form_encoding_and_empty_text_input(self):
        def encoded(page):
            r = response('<meta charset="UTF-8">' + insert(page, '<input name="optional">'))
            r.headers['Content-Type'] = 'text/html'
            r.encoding = 'ISO-8859-1'
            return r
        self.session.get.side_effect = [response(LOGIN), encoded(EDIT), encoded(EDIT), encoded(UPDATED)]
        self.run_sync()
        values = dict(self.session.post.call_args.kwargs['files'])
        self.assertEqual(values['description'][1], 'Тест & B')
        self.assertEqual(values['optional'][1], '')

    def test_unknown_or_invalid_encoding_fails_before_save(self):
        for header, body in [('text/html', EDIT.encode()), ('text/html; charset=UTF-8', b'\xff'),
                             ('text/html; charset=latin1', EDIT.encode())]:
            bad = response()
            bad.headers['Content-Type'] = header
            bad._content = body
            self.session.get.side_effect = [response(LOGIN), bad]
            self.session.reset_mock()
            with self.assertRaises(store.StoreError):
                self.run_sync()
            self.session.post.assert_called_once()

    def test_concurrent_change_aborts_before_save(self):
        for newer in [EDIT.replace('0.5.0', '0.6.0'), EDIT.replace('logo.png', 'changed.png')]:
            self.session.reset_mock()
            self.session.get.side_effect = [response(LOGIN), response(EDIT), response(newer)]
            with self.assertRaises(store.StoreError):
                self.run_sync()
            self.session.post.assert_called_once()

    def test_repeated_values_keep_order_but_csrf_may_rotate(self):
        def page(body, token, order):
            fields = f'<input type="hidden" name="csrf" value="{token}">'
            fields += ''.join(f'<input name="gallery[]" value="{v}">' for v in order)
            return response(insert(body, fields))
        for order in ['12', '21']:
            self.session.get.side_effect = [response(LOGIN), page(EDIT, 1, '12'), page(EDIT, 2, '12'),
                                            page(UPDATED, 3, order)]
            if order == '12':
                self.run_sync()
                self.assertEqual(dict(self.session.post.call_args.kwargs['files'])['csrf'][1], '2')
            else:
                with self.assertRaises(store.StoreError):
                    self.run_sync()

    def test_listing_failure_blocks_save_or_confirmation(self):
        for results, posts in [([store.StoreError('before')], 1), ([None, store.StoreError('after')], 2)]:
            self.listing.side_effect = results
            self.session.reset_mock()
            self.session.get.side_effect = [response(LOGIN), response(EDIT), response(EDIT), response(UPDATED)]
            with self.assertRaises(store.StoreError):
                self.run_sync()
            self.assertEqual(self.session.post.call_count, posts)


class PublicChecks(unittest.TestCase):
    @patch('requests.sessions.get_netrc_auth', return_value=('fixture', 'dummy'))
    @patch('requests.Session.send', return_value=response('OK'))
    def test_public_request_ignores_netrc(self, send, credentials):
        store.public_get(store.LISTING)
        self.assertNotIn('Authorization', send.call_args.args[0].headers)
        credentials.assert_not_called()

    @patch('requests.Session.get')
    @patch('requests.Session.head')
    def test_release_asset_must_match_metadata(self, head, get):
        head.return_value = response(status=302, location=store.DOWNLOAD.replace('latest/download', 'download/v0.5.1'))
        assets = [dict(name=name, state='uploaded', size=123, digest='sha256:' + 'a' * 64)
                  for name in ('org.rpa.codexbar.plasmoid', 'org.rpa.codexbar-v0.5.1.plasmoid')]
        data = dict(tag_name='v0.5.1', assets=assets, prerelease=False, draft=False)
        get.return_value = response(json.dumps(data))
        store.check_release('0.5.1')
        bad_releases = [
            dict(data, assets=assets[:1]), dict(data, draft=True),
            dict(data, assets=[assets[0], dict(assets[1], digest='sha256:' + 'b' * 64)]),
            dict(data, assets=[assets[0], dict(assets[1], state='new')]),
        ]
        for bad in [response(status=404), *(response(json.dumps(item)) for item in bad_releases)]:
            get.return_value = bad
            with self.assertRaises(store.StoreError):
                store.check_release('0.5.1')
        with self.assertRaises(store.StoreError):
            store.check_release('0.5.2')

    @patch('requests.Session.get')
    def test_public_homepage_version_and_only_active_link(self, get):
        product = dict(project_id='2365355', title='CodexBar-KDE', link_1=store.HOME,
                       version='0.5.1', image_small='logo.png')
        editor = [('image_small', 'logo.png'), ('tagsuser[]', 'kde'), ('online_picture[1]', 'panel.png')]
        link = dict(active='1', ocs_compatible='1', name='org.rpa.codexbar.plasmoid',
                    tags='link##' + quote(store.DOWNLOAD, safe=''))

        def check(info, files, fields=editor):
            data = {'product': info, 'tagsuser': 'kde', 'pics': ['https://images.pling.com/img/panel.png']}
            encoded = base64.b64encode(json.dumps(data).encode()).decode()
            get.side_effect = [response(f"<script>var productViewDataEncoded = '{encoded}';</script>"),
                               response(json.dumps({'cntActive': 1, 'files': files}))]
            store.check_listing('0.5.1', fields)

        check(product, [link, dict(active='0')])
        self.assertEqual([c.args[0] for c in get.call_args_list], [store.LISTING, store.LISTING + 'loadFiles'])
        for key in ['image_small', 'tagsuser[]', 'online_picture[1]']:
            with self.assertRaises(store.StoreError):
                check(product, [link], [(k, 'other' if k == key else v) for k, v in editor])
        for info in [dict(product, link_1=''), dict(product, version='0.5.0'), dict(product, project_id='1')]:
            with self.assertRaises(store.StoreError):
                check(info, [link])
        for files in [[], [link, link], [dict(link, tags=link['tags'] + 'old')],
                      [dict(link, ocs_compatible='0')], [dict(link, active='0')]]:
            with self.assertRaises(store.StoreError):
                check(product, files)
