"""Sync the existing CodexBar-KDE listing without managing downloads."""

import argparse
import base64
import json
import os
import re
import sys
from email.message import Message
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from lxml import etree, html


HOME = 'https://github.com/EvilFreelancer/CodexBar-KDE'
DOWNLOAD = HOME + '/releases/latest/download/org.rpa.codexbar.plasmoid'
LOGIN = 'https://www.opendesktop.org/login/'
LISTING = 'https://www.opendesktop.org/p/2365355/'
EDIT = LISTING + 'edit'
RELEASE = 'https://api.github.com/repos/EvilFreelancer/CodexBar-KDE/releases/latest'
USER_AGENT = f'CodexBar-KDE-release/1 (+{HOME})'
METADATA = Path(__file__).resolve().parents[1] / 'package/metadata.json'
HTTP = {'allow_redirects': False, 'timeout': 30}


class StoreError(Exception):
    pass


def version_key(value):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value):
        raise StoreError('Expected a stable three-part version.')
    return tuple(map(int, value.split('.')))


def new_session():
    session = requests.Session()
    session.trust_env = False  # Ignore .netrc and environment credentials.
    session.headers['User-Agent'] = USER_AGENT
    return session


def public_get(url):
    # Never use the signed-in editor session to verify public data.
    with new_session() as session:
        response = session.get(url, **HTTP)
    if response.status_code != 200:
        raise StoreError(f'Cannot verify {url} (HTTP {response.status_code}).')
    return response


def check_release(version):
    version_key(version)
    expected = DOWNLOAD.replace('latest/download', f'download/v{version}')
    with new_session() as session:
        response = session.head(DOWNLOAD, **HTTP)
    if response.status_code != 302 or response.headers.get('Location') != expected:
        raise StoreError('Latest GitHub download does not match package/metadata.json.')
    release = public_get(RELEASE).json()
    if release['tag_name'] != f'v{version}' or release['draft'] or release['prerelease']:
        raise StoreError('Expected the latest published stable release.')
    names = ['org.rpa.codexbar.plasmoid', f'org.rpa.codexbar-v{version}.plasmoid']
    assets = [a for a in release['assets'] if a['name'] in names]
    if (sorted(a['name'] for a in assets) != sorted(names)
            or any(a['state'] != 'uploaded' or a['size'] <= 0 for a in assets)
            or len({(a['size'], a['digest']) for a in assets}) != 1
            or not re.fullmatch(r'sha256:[a-f0-9]{64}', assets[0]['digest'] or '')):
        raise StoreError('Missing or inconsistent GitHub release packages.')
    return assets[0]['digest']


def gallery(values):
    return [v for k, v in values if re.fullmatch(r'online_picture\[[0-9]+\]', k) and v]


def check_listing(version, values):
    # Read the same data as the public product view, without executing its JS.
    page = public_get(LISTING).content
    matches = re.findall(rb"var productViewDataEncoded\s*=\s*'([^']+)'", page)
    if len(matches) != 1:
        raise StoreError('Cannot identify public store data.')
    view = json.loads(base64.b64decode(matches[0], validate=True))
    info = view['product']
    if (info['project_id'] != '2365355' or info['title'] != 'CodexBar-KDE'
            or info['link_1'] != HOME or info['version'] != version):
        raise StoreError('Check the public product, Homepage and version before retrying.')
    pictures = [url.removeprefix('https://images.pling.com/img/') for url in view['pics']]
    tags = [v for k, v in values if k == 'tagsuser[]']
    if (dict(values)['image_small'] != info['image_small'] or gallery(values) != pictures
            or sorted(tags) != sorted(view['tagsuser'].split(','))):
        raise StoreError('Editor logo, gallery or tags differ from the public product.')
    data = public_get(LISTING + 'loadFiles').json()
    active = [row for row in data['files'] if row['active'] != '0']
    if (data['cntActive'] != 1 or len(active) != 1 or active[0]['active'] != '1'
            or active[0]['ocs_compatible'] != '1' or active[0]['name'] != 'org.rpa.codexbar.plasmoid'
            or active[0]['tags'] != 'link##' + quote(DOWNLOAD, safe='')):
        raise StoreError('Expected a single active Discover download pointing to the stable asset.')


def parse_page(response):
    # Requests defaults text/html to Latin-1 even when HTML declares UTF-8.
    header = Message()
    header['Content-Type'] = response.headers.get('Content-Type', '')
    try:
        page = html.fromstring(response.content.decode('utf-8-sig'))
    except (UnicodeError, etree.LxmlError) as exc:
        raise StoreError('Cannot decode store HTML as UTF-8.') from exc
    charsets = page.xpath('//meta/@charset')
    for meta in page.xpath('//meta[@http-equiv and @content]'):
        if meta.get('http-equiv').lower() == 'content-type':
            header['Content-Type'] = meta.get('content')
    for value in header.get_all('Content-Type'):
        declaration = Message()
        declaration['Content-Type'] = value
        if declaration.get_content_charset():
            charsets.append(declaration.get_content_charset())
    if (header.get_content_type() != 'text/html' or not charsets
            or any(c.lower() not in ('utf-8', 'utf8') for c in charsets)):
        raise StoreError('Missing or conflicting UTF-8 declaration.')
    return page


def get_form(session, url, selector):
    response = session.get(url, **HTTP)
    if response.status_code != 200:
        raise StoreError('Cannot read the store form. Check sign-in and site availability.')
    forms = parse_page(response).xpath(selector)
    if len(forms) != 1:
        raise StoreError('Missing or ambiguous store form.')
    form = forms[0]
    if form.method != 'POST' or urljoin(url, form.get('action') or '') != url:
        raise StoreError('Unexpected form destination or method.')
    return form


def post(session, url, **kwargs):
    # Never follow a redirect with credentials. Fetch the edit page separately.
    response = session.post(url, headers={'Referer': url}, **kwargs, **HTTP)
    if response.status_code not in (200, 302, 303):
        raise StoreError('Store rejected the request. Check the listing before retrying.')


def product(session):
    form = get_form(session, EDIT, '//form[@id="add-product-form"]')
    if (form.get('enctype') != 'multipart/form-data'
            or form.xpath('.//fieldset[@disabled] | .//*[@form] | //*[@form="add-product-form"]')
            or form.xpath('.//option[@disabled and @selected] | .//optgroup[@disabled]//option[@selected]')):
        raise StoreError('Cannot safely serialize this product form.')
    controls = {'project_id': ('hidden',), 'title': ('text',), 'version': ('text',),
                'description': ('textarea',), 'source_url': ('url', 'text'), 'link_1': ('url', 'text'),
                'image_small': ('hidden',), 'project_category_id': ('number', 'hidden'),
                'license_tag_id': ('select',), 'tagsuser[]': ('select',)}
    for key, allowed in controls.items():
        fields = form.xpath('.//*[@name=$key]', key=key)
        if len(fields) != 1 or 'disabled' in fields[0].attrib:
            raise StoreError(f'Unexpected product field: {key}.')
        field = fields[0]
        if (field.type if field.tag == 'input' else field.tag) not in allowed:
            raise StoreError(f'Unexpected control type: {key}.')
    for field in form.xpath('.//input[not(@value)]'):
        if field.type in ('text', 'url', 'email', 'hidden', 'search', 'number'):
            field.value = ''
    values = form.form_values()
    fields = dict(values)
    if (fields['project_id'] != '2365355' or fields['title'] != 'CodexBar-KDE'
            or fields['source_url'] != HOME or not fields['description'].strip()
            or fields['link_1'] not in ('', HOME)):
        raise StoreError('Unexpected listing. Check product identity, description and URLs.')
    if (fields.get('project_category_id') != '706' or not fields.get('license_tag_id')
            or not fields.get('image_small') or not fields.get('tagsuser[]') or not gallery(values)):
        raise StoreError('Incomplete product metadata. Check the editor before saving.')
    return values


def snapshot(values):
    # Preserve the order of repeated keys. Only the form token may rotate.
    fields = {}
    for key, value in values:
        if key != 'csrf':
            fields.setdefault(key, []).append(value)
    return fields


def submission(values, version):
    replacements = {'version': version, 'link_1': HOME}
    result = [(key, replacements.get(key, value)) for key, value in values]
    fields = snapshot(result)
    if any(fields.get(k) != [v] for k, v in replacements.items()):
        raise StoreError('The outgoing form lacks a unique version or Homepage.')
    return result


def sign_in(session, username, password):
    if not username or not password:
        raise StoreError('Set OPENDESKTOP_USERNAME and OPENDESKTOP_PASSWORD.')
    login = get_form(session, LOGIN, '//form[.//input[@name="password"]]')
    for key, types in [('email', ('text', 'email')), ('password', ('password',)), ('csrf', ('hidden',))]:
        controls = login.xpath('.//input[@name=$key]', key=key)
        if len(controls) != 1 or controls[0].type not in types or 'disabled' in controls[0].attrib:
            raise StoreError('Unexpected sign-in form. No credentials sent.')
    if not login.fields['csrf']:
        raise StoreError('Missing sign-in token. No credentials sent.')
    data = [(k, v) for k, v in login.form_values() if k not in ('email', 'password')]
    data.extend([('email', username), ('password', password)])
    post(session, LOGIN, data=data)


def sync(session, version, username, password, *, apply=False):
    target = version_key(version)
    digest = check_release(version)
    sign_in(session, username, password)
    before = product(session)
    previous = dict(before)['version']
    if version_key(previous) > target:
        raise StoreError('Refusing to downgrade the KDE Store version.')
    check_listing(previous, before)
    if previous == version:
        print('KDE Store already lists', version)
        return
    if not apply:
        submission(before, version)
        print('Dry run: would update KDE Store from', previous, 'to', version)
        return

    # The editor saves the whole product, not just the two submitted changes.
    if check_release(version) != digest:
        raise StoreError('Release changed during the run. Nothing saved.')
    latest = product(session)
    if snapshot(latest) != snapshot(before):
        raise StoreError('Listing changed during the run. Nothing saved.')
    values = submission(latest, version)
    post(session, EDIT, files=[(key, (None, value)) for key, value in values])
    saved = product(session)
    after = snapshot(saved)
    expected = snapshot(values)
    # Only the public view reliably reports Homepage; never fill it on readback.
    if after.get('version') != [version] or after.pop('link_1') not in ([''], [HOME]):
        raise StoreError('Editor did not confirm the requested update. Check the listing.')
    del expected['link_1']
    if after != expected:
        raise StoreError('Store readback differs after save. Inspect the listing manually.')
    check_listing(version, saved)
    if check_release(version) != digest:
        raise StoreError('Release changed during the update. Inspect the listing manually.')
    print('KDE Store now lists', version)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--apply', action='store_true', help='save the form instead of previewing')
    args = parser.parse_args()
    version = json.loads(METADATA.read_text(encoding='utf-8'))['KPlugin']['Version']
    with new_session() as session:
        sync(session, version, os.getenv('OPENDESKTOP_USERNAME'),
             os.getenv('OPENDESKTOP_PASSWORD'), apply=args.apply)


if __name__ == '__main__':
    try:
        main()
    except StoreError as exc:
        sys.exit(str(exc))
    except (requests.RequestException, etree.LxmlError, ValueError, KeyError, TypeError):
        sys.exit('Network or form error. Check the store manually before retrying.')
