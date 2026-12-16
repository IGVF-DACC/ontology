#!/usr/bin/env python3
"""Download latest ontology OWL files and write per-file metadata JSON.

Uses shared source config from ontology.ontology_assets.

Download:
  Use ONTOLOGY_ASSET_DICT download_uri when set, else uri.
  ChEBI download_uri is the official .owl.gz; VariO download_uri is the
  RDF/XML release OLS loads. file_format comes from the asset.
  OWL, OBO, and XML files are gzipped locally. OncoTree (file_format tar)
  is packaged as .tar.gz.
  Metadata submitted_file_name points at the compressed archive.
  Metadata source_url always uses uri.

Version:
  1. Cellosaurus: https://api.cellosaurus.org/release-info
  2. OncoTree: https://oncotree.mskcc.org/api/versions
     (release_date of api_identifier oncotree_latest_stable)
  3. EBI OLS4 API: version, else parse config.versionIri
  4. Fallback: HTTP Last-Modified of the download URL

Modes:
  default   Resolve release metadata, download OWL files, write metadata JSON.
            Omit an ontology when its version and content_md5sum both match
            the released file in its IGVF curated set.
  --keep    Write metadata even when the portal file is unchanged.
  --dry-run Resolve release metadata and write metadata JSON only.
            Do not download files or compare them with the portal.

A saved file includes reason_to_keep. A file is new when version or content_md5sum
differs from the released portal file, or when that file cannot be compared.

Examples:
  python -m ontology.download_ontology_metadata
  python -m ontology.download_ontology_metadata --keep
  python -m ontology.download_ontology_metadata --dry-run
  python -m ontology.download_ontology_metadata --ontology xco,bao
  python -m ontology.download_ontology_metadata -o ontology_files_metadata.json
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import tarfile
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ontology.ontology_assets import (
    ONTOLOGY_ASSET_DICT,
    get_ols_ontology_id,
    get_ontology_files_dir,
)


DEFAULT_AWARD = '/awards/Community/'
DEFAULT_LAB = '/labs/community/'
IGVF_API_BASE = 'https://api.data.igvf.org'
OLS_ONTOLOGY_URL = 'https://www.ebi.ac.uk/ols4/api/ontologies/{ols_id}'
CELLOSAURUS_RELEASE_INFO_URL = 'https://api.cellosaurus.org/release-info'
ONCOTREE_VERSIONS_URL = 'https://oncotree.mskcc.org/api/versions'
ONCOTREE_LATEST_STABLE_ID = 'oncotree_latest_stable'
# Same retry settings as IGVF checkfiles portal requests.
REQUEST_RETRIES = 5
REQUEST_BACKOFF_FACTOR = 1
REQUEST_TIMEOUT = (10, 300)
REQUEST_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)


class IncompleteDownload(Exception):
    """The response ended before the full file was saved."""


def make_session() -> requests.Session:
    """Session that retries connect, read, and transient HTTP status failures."""
    session = requests.Session()
    retry = Retry(
        total=REQUEST_RETRIES,
        backoff_factor=REQUEST_BACKOFF_FACTOR,
        status_forcelist=REQUEST_RETRY_STATUS_CODES,
        allowed_methods=frozenset({'GET', 'HEAD'}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    return session


def request(method: str, url: str, **kwargs):
    """HTTP request with the checkfiles retry policy. Raises when the response is not ok."""
    session = make_session()
    response = getattr(session, method.lower())(
        url, timeout=REQUEST_TIMEOUT, **kwargs
    )
    if not response.ok:
        print(
            f'{method.upper()} {url} returned {response.status_code}: '
            f'{response.text[:1000]}'
        )
        response.raise_for_status()
    return response


def get_release_info(owl_file_name: str) -> dict:
    """Resolve download URL and version metadata for one ontology.

    How release info is obtained:
    1. source_url: ONTOLOGY_ASSET_DICT uri
       download_url: optional download_uri, else uri
       (BAO: GitHub mirror; ChEBI: official .owl.gz; VariO: RDF/XML release).
    2. version:
       - cellosaurus: GET https://api.cellosaurus.org/release-info
       - oncotree: GET https://oncotree.mskcc.org/api/versions
       - others: OLS4 version, else parse config.versionIri
       - fallback: HTTP Last-Modified
    """
    asset = ONTOLOGY_ASSET_DICT[owl_file_name]
    local_file_name = asset['local_file_name']
    source_url = asset['uri']
    download_url = asset.get('download_uri') or source_url

    if owl_file_name == 'cellosaurus':
        version = get_cellosaurus_version()
    elif owl_file_name == 'oncotree':
        version = get_oncotree_version()
    else:
        version = get_ols_version(owl_file_name)
    if not version:
        print(f'No version found for {owl_file_name}. Using HTTP Last-Modified.')
        version = get_http_last_modified_version(download_url)
    version = format_version(version)

    print(f'{local_file_name}: {download_url}')
    if download_url != source_url:
        print(f'source_url: {source_url}')
    if version:
        print(f'version: {version}')

    return {
        'local_file_name': local_file_name,
        'file_format': asset['file_format'],
        'source_url': source_url,
        'download_url': download_url,
        'version': version,
        'file_set': asset['file_set'],
    }


def get_cellosaurus_version() -> str | None:
    """Return Cellosaurus release version from api.cellosaurus.org."""
    try:
        response = request('GET', CELLOSAURUS_RELEASE_INFO_URL)
        if response.status_code != 200:
            return None
        data = response.json()
    except requests.RequestException:
        return None

    release = (
        data.get('Cellosaurus', {})
        .get('header', {})
        .get('release', {})
    )
    version = release.get('version')
    if version:
        return str(version).strip() or None
    return None


def get_oncotree_version() -> str | None:
    """Return OncoTree latest-stable release_date from oncotree.mskcc.org."""
    try:
        response = request('GET', ONCOTREE_VERSIONS_URL)
        if response.status_code != 200:
            return None
        data = response.json()
    except requests.RequestException:
        return None

    if not isinstance(data, list):
        return None
    for item in data:
        if item.get('api_identifier') == ONCOTREE_LATEST_STABLE_ID:
            release_date = item.get('release_date')
            if release_date:
                return str(release_date).strip() or None
    return None


def get_ols_version(ontology_key: str) -> str | None:
    """Return ontology version from EBI OLS4, if available."""
    ols_id = get_ols_ontology_id(ontology_key)
    if not ols_id:
        return None

    url = OLS_ONTOLOGY_URL.format(ols_id=ols_id)
    try:
        response = request('GET', url)
        if response.status_code != 200:
            return None
        data = response.json()
    except requests.RequestException:
        return None

    config = data.get('config') or {}
    version = data.get('version') or config.get('version')
    if version:
        return str(version).strip() or None

    return version_from_iri(config.get('versionIri'))


def version_from_iri(version_iri: str | None) -> str | None:
    """Extract a release stamp from an OWL versionIRI when version is empty."""
    if not version_iri:
        return None

    match = re.search(r'/releases/([^/]+)/', version_iri)
    if match:
        return match.group(1).lstrip('v')

    match = re.search(r'ORDO_en_([0-9.]+)', version_iri, re.IGNORECASE)
    if match:
        return match.group(1).rstrip('.')

    # e.g. http://purl.obolibrary.org/obo/chebi/253/chebi.owl
    # or    http://purl.obolibrary.org/obo/obi/2026-05-08/obi.owl
    match = re.search(r'/obo/[A-Za-z0-9_]+/([^/]+)/', version_iri)
    if match and match.group(1).lower() != 'releases':
        return match.group(1)

    return None


def get_http_last_modified_version(url: str) -> str | None:
    """Return YYYY-MM-DD from HTTP Last-Modified when OLS has no version."""
    last_modified = None
    try:
        response = request('HEAD', url, allow_redirects=True)
        last_modified = response.headers.get('Last-Modified')
    except requests.RequestException:
        last_modified = None
    if not last_modified:
        # Some hosts do not support HEAD; try a ranged GET
        try:
            response = request(
                'GET',
                url,
                headers={'Range': 'bytes=0-0'},
                allow_redirects=True,
                stream=True,
            )
            try:
                last_modified = response.headers.get('Last-Modified')
            finally:
                response.close()
        except requests.RequestException:
            return None
    if last_modified:
        return last_modified_to_date(last_modified)
    return None


def last_modified_to_date(last_modified: str) -> str | None:
    """Convert an HTTP Last-Modified header to YYYY-MM-DD."""
    try:
        return parsedate_to_datetime(last_modified).date().isoformat()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def tar_gz_file(local_path: str, already_gzipped: bool) -> str:
    """Pack the plain file at local_path into a .tar.gz. Return the archive path.

    A gzip download, such as oncotree.json.gz, is unpacked first. A plain
    download is already the JSON member. The portal file is a tar.gz whose
    member is oncotree.json, for example oncotree.tar.gz.
    """
    if already_gzipped:
        consume_gzip(f'{local_path}.gz', local_path)
    base_no_ext = os.path.splitext(local_path)[0]
    tar_path = f'{base_no_ext}.tar.gz'
    with tarfile.open(tar_path, 'w:gz') as tar:
        tar.add(local_path, arcname=os.path.basename(local_path))
    print(f'Creating tar.gz: {tar_path}')
    return tar_path


def download_ontology_file(url: str, local_path: str) -> bool:
    """Download url. Returns True when the response was saved as local_path.gz.

    If url ends with .gz (ChEBI), or the response Content-Encoding is gzip,
    save those gzip bytes as local_path.gz and skip a second gzip later.
    The saved .gz is read through to confirm it is complete. Nothing is
    unpacked here. OncoTree unpacks oncotree.json.gz later in tar_gz_file.

    Right now the response Content-Encoding is gzip for obi, clo, doid, bao,
    and oncotree.

    A short body or a gzip stream that ends early is downloaded again.
    """
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    gzip_path = f'{local_path}.gz'
    save_gzip = url.rstrip('/').split('?', 1)[0].endswith('.gz')
    last_error = None
    for attempt in range(1, REQUEST_RETRIES + 1):
        try:
            return download_ontology_file_once(url, local_path, gzip_path, save_gzip)
        except IncompleteDownload as exc:
            last_error = exc
        if attempt == REQUEST_RETRIES:
            raise last_error
        wait = REQUEST_BACKOFF_FACTOR * (2 ** (attempt - 1))
        print(
            f'{url} failed ({attempt}/{REQUEST_RETRIES}): {last_error}. '
            f'Retrying in {wait}s.'
        )
        time.sleep(wait)
    raise last_error


def content_encodings(response) -> list[str]:
    """Return Content-Encoding tokens, in header order.

    Examples: 'gzip' -> ['gzip'], no header -> [], 'gzip, deflate' -> ['gzip', 'deflate'].
    """
    header = response.headers.get('Content-Encoding') or ''
    return [token.strip().lower() for token in header.split(',') if token.strip()]


def check_content_length(response, path: str, url: str) -> None:
    """Raise IncompleteDownload when the saved file is not Content-Length bytes."""
    expected = response.headers.get('Content-Length')
    if expected is None:
        return
    actual = os.path.getsize(path)
    if actual != int(expected):
        raise IncompleteDownload(
            f'{url} ended after {actual} bytes; Content-Length is {expected}'
        )


def consume_gzip(gzip_path: str, local_path: str | None) -> None:
    """Read gzip_path to the end. Write local_path when it is set."""
    try:
        with gzip.open(gzip_path, 'rb') as src:
            if local_path is None:
                while src.read(1024 * 1024):
                    pass
            else:
                with open(local_path, 'wb') as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
    except (EOFError, gzip.BadGzipFile) as exc:
        raise IncompleteDownload(
            f'{gzip_path} is not a complete gzip file: {exc}'
        ) from exc
    if local_path is None:
        print(f'Checked gzip {gzip_path}')
    else:
        print(f'Gunzipping {gzip_path} -> {local_path}')


def download_ontology_file_once(
    url: str,
    local_path: str,
    gzip_path: str,
    save_gzip: bool,
) -> bool:
    """Download once. Raise IncompleteDownload when the saved bytes are short.

    A Content-Encoding of gzip is saved as the .gz file instead of being
    decoded and compressed again. Returns True when that .gz is already saved.
    The saved gzip is only read through; it is not unpacked.
    """
    print(f'Downloading {url}')
    response = request('GET', url, stream=True)
    try:
        encodings = content_encodings(response)
        keep_gzip = save_gzip or encodings == ['gzip']
        destination = gzip_path if keep_gzip else local_path
        print(f'Saving to {destination}')
        with open(destination, 'wb') as outfile:
            if encodings == ['gzip'] and not save_gzip:
                response.raw.decode_content = False
                shutil.copyfileobj(response.raw, outfile, length=1024 * 1024)
            else:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        outfile.write(chunk)
        # Skip the size check only when the saved bytes were decoded and
        # Content-Length still describes the encoded transfer. None of the
        # current ontology downloads take that path, so every file is checked.
        if keep_gzip or not encodings:
            check_content_length(response, destination, url)
    finally:
        response.close()
    if not keep_gzip:
        return False
    consume_gzip(gzip_path, None)
    return True


def gzip_ontology_file(local_path: str) -> str:
    """Write a gzipped copy next to local_path (e.g. cl.owl -> cl.owl.gz)."""
    gzip_path = f'{local_path}.gz'
    print(f'Gzipping {local_path} -> {gzip_path}')
    with open(local_path, 'rb') as src, gzip.open(gzip_path, 'wb') as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    return gzip_path


def format_version(version: str | None) -> str | None:
    """Ensure version strings are prefixed with 'v' (e.g. v2026-06-23)."""
    if not version:
        return None
    version = version.strip()
    if version.startswith('v') or version.startswith('V'):
        return 'v' + version[1:]
    return f'v{version}'


def fetch_released_portal_file(file_set: str) -> tuple[dict | None, str | None]:
    """Return the released reference file for a curated set.

    The second value is a reason when there is no single released file to
    compare, or when the portal request fails.
    """
    try:
        response = request(
            'GET',
            f'{IGVF_API_BASE}/curated-sets/{file_set}/',
        )
        response.raise_for_status()
        files = response.json().get('files') or []
    except requests.RequestException as exc:
        return None, f'could not read curated set {file_set}: {exc}'

    released = [item for item in files if item.get('status') == 'released']
    if not released:
        return None, f'no released file in curated set {file_set}'
    if len(released) > 1:
        accessions = ', '.join(item['accession'] for item in released)
        return None, (
            f'curated set {file_set} has {len(released)} released files: {accessions}'
        )

    accession = released[0]['accession']
    try:
        file_response = request(
            'GET',
            f'{IGVF_API_BASE}/reference-files/{accession}/',
        )
        file_response.raise_for_status()
    except requests.RequestException as exc:
        return None, f'could not read released file {accession}: {exc}'
    return file_response.json(), None


def content_md5sum(path: str) -> str:
    """MD5 of the uncompressed submitted file, matching portal content_md5sum."""
    digest = hashlib.md5()
    with gzip.open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def portal_change_reason(
    version: str | None,
    content_md5: str,
    portal_file: dict,
) -> tuple[bool, str]:
    """Return whether the download matches the released portal file, and why.

    The file is the same only when version and content_md5sum are both equal.
    Either difference makes the file new.
    """
    accession = portal_file['accession']
    portal_version = format_version(portal_file.get('version'))
    local_version = format_version(version)
    portal_md5 = portal_file['content_md5sum'].strip().lower()
    local_md5 = content_md5.strip().lower()
    version_same = bool(local_version) and local_version == portal_version
    md5_same = local_md5 == portal_md5
    if version_same and md5_same:
        return True, (
            f'same as released {accession} '
            f'(version {local_version}, content_md5sum {local_md5})'
        )

    parts = []
    if not version_same:
        parts.append(
            f'version differs from released {accession}: '
            f'portal {portal_version or "missing"}, new {local_version or "missing"}'
        )
    if not md5_same:
        parts.append(
            f'content_md5sum differs from released {accession}: '
            f'portal {portal_md5}, new {local_md5}'
        )
    return False, '; '.join(parts)


def build_file_metadata(release_info: dict, submitted_file_name: str) -> dict:
    """Build IGVF-style file metadata for one ontology file."""
    return {
        'content_type': 'ontology terms',
        'file_format': release_info['file_format'],
        'award': DEFAULT_AWARD,
        'lab': DEFAULT_LAB,
        'file_set': release_info['file_set'],
        'source_url': release_info['source_url'],
        'version': release_info['version'],
        'controlled_access': False,
        'submitted_file_name': submitted_file_name,
    }


def expand_ontology_keys(ontology_arg: str | None) -> list[str]:
    """Expand a comma-separated --ontology value into ontology keys."""
    if not ontology_arg:
        return list(ONTOLOGY_ASSET_DICT.keys())

    keys = []
    for part in ontology_arg.split(','):
        key = part.strip()
        if key:
            keys.append(key)
    return keys


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Download latest ontology files and write metadata JSON.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  %(prog)s
  %(prog)s --keep
  %(prog)s --dry-run
  %(prog)s --ontology xco,bao
  %(prog)s -o ontology_files_metadata.json""",
    )
    parser.add_argument(
        '--keep',
        action='store_true',
        help=(
            'Keep metadata even when version and content_md5sum match the '
            'released portal file. By default those unchanged files are omitted.'
        ),
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help=(
            'Resolve release info and write metadata JSON only. '
            'Do not download files or compare them with the portal.'
        ),
    )
    parser.add_argument(
        '-o',
        '--output',
        default=None,
        help='Output metadata JSON path. Defaults to ontology_files_metadata-YYYY-MM-DD.json.',
    )
    parser.add_argument(
        '--ontology',
        default=None,
        help='Limit to ontology key(s), comma-separated, e.g. --ontology xco,bao.',
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    ontology_keys = expand_ontology_keys(args.ontology)

    unknown = [k for k in ontology_keys if k not in ONTOLOGY_ASSET_DICT]
    if unknown:
        raise SystemExit(f'Unknown ontology key(s): {", ".join(unknown)}')

    files_dir = get_ontology_files_dir()
    if not args.dry_run:
        os.makedirs(files_dir, exist_ok=True)

    metadata_by_ontology = {}
    skipped_count = 0
    for key in ontology_keys:
        print(f'=== {key} ===')
        release_info = get_release_info(key)
        local_path = os.path.join(files_dir, release_info['local_file_name'])
        gzip_path = f'{local_path}.gz'
        tar_gz_path = f'{os.path.splitext(local_path)[0]}.tar.gz'
        is_tar = release_info['file_format'] == 'tar'
        if not args.dry_run:
            try:
                already_gzipped = download_ontology_file(
                    release_info['download_url'], local_path
                )
                if is_tar:
                    tar_gz_file(local_path, already_gzipped)
                elif not already_gzipped:
                    gzip_ontology_file(local_path)
            except (IncompleteDownload, requests.RequestException, OSError) as exc:
                reason = f'download failed: {exc}'
                print(f'Skipping {key}: {reason}')
                skipped_count += 1
                continue
        submitted_file_name = tar_gz_path if is_tar else gzip_path
        if args.dry_run:
            reason = 'dry run; not compared with the released portal file'
            print(f'Keeping {key}: {reason}')
            metadata = build_file_metadata(release_info, submitted_file_name)
            metadata['reason_to_keep'] = reason
            metadata_by_ontology[key] = metadata
            continue
        portal_file, portal_problem = fetch_released_portal_file(
            release_info['file_set']
        )
        local_content_md5 = content_md5sum(submitted_file_name)
        if portal_problem:
            is_same = False
            reason = portal_problem
        else:
            is_same, reason = portal_change_reason(
                release_info['version'],
                local_content_md5,
                portal_file,
            )
        if is_same and not args.keep:
            print(f'Skipping {key}: {reason}')
            skipped_count += 1
            continue
        if is_same:
            reason = f'{reason}; kept with --keep'
        print(f'Keeping {key}: {reason}')
        metadata = build_file_metadata(release_info, submitted_file_name)
        metadata['reason_to_keep'] = reason
        metadata_by_ontology[key] = metadata

    today = date.today().isoformat()
    output_path = args.output or f'ontology_files_metadata-{today}.json'
    payload = {
        'generated_on': today,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'ontology_files_dir': files_dir,
        'dry_run': args.dry_run,
        'keep': args.keep,
        'files': metadata_by_ontology,
    }

    with open(output_path, 'w', encoding='utf-8') as outfile:
        json.dump(payload, outfile, indent=2, ensure_ascii=False)
        outfile.write('\n')
    print()
    print(f'Metadata JSON written: {output_path}')
    print(f'Ontology files dir: {files_dir}')
    print(f'Files recorded: {len(metadata_by_ontology)}')
    print(f'Files skipped: {skipped_count}')
    if args.dry_run:
        print('Dry run: no ontology files were downloaded.')


if __name__ == '__main__':
    main()
