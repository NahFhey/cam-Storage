"""Drawing storage and metadata, shared by uploads, cam reads and backups."""
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree

from fastapi import HTTPException

import config

STORED_NAME = re.compile(r"[0-9]+-[0-9]+-[0-9a-f]{32}\.(?:pdf|png|jpeg|svg|bin)")
CONTENT_TYPES = {'pdf': 'application/pdf', 'png': 'image/png', 'jpeg': 'image/jpeg',
                 'svg': 'image/svg+xml', 'other': 'application/octet-stream'}
SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


def drawings_dir(database_path=None):
    """Resolve on every call so database restores and test overrides are respected."""
    return Path(os.environ.get('CAM_DRAWINGS_DIR') or
                Path(database_path or config.DATABASE_PATH).resolve().parent / 'drawings').resolve()


def drawing_path(stored_name, directory=None):
    root = directory or drawings_dir()
    if not STORED_NAME.fullmatch(stored_name):
        raise HTTPException(404, 'Drawing file not found')
    path = (root / stored_name).resolve()
    if path.parent != root:
        raise HTTPException(404, 'Drawing file not found')
    return path


def delete_drawing_file(stored_name, directory=None):
    try:
        drawing_path(stored_name, directory).unlink(missing_ok=True)
    except HTTPException:
        pass  # An untrusted restored row must never delete outside storage.


def sanitize_filename(filename):
    name = (filename or '').replace('\\', '/').rsplit('/', 1)[-1]
    name = ''.join(c for c in name if unicodedata.category(c)[0] != 'C' and c not in '/\\')[:200]
    return name.strip() or 'drawing'


def content_disposition(kind, filename):
    name = sanitize_filename(filename)
    fallback = name.encode('ascii', 'ignore').decode().replace('"', '_').replace('\\', '_') or 'drawing'
    mode = 'attachment' if kind == 'other' else 'inline'
    return f'{mode}; filename="{fallback}"; filename*=UTF-8\'\'{quote(name, safe="")}'


def _compact_svg_value(value):
    return ''.join(c for c in value if not c.isspace() and unicodedata.category(c)[0] != 'C').lower()


def _local_svg_reference(value):
    value = _compact_svg_value(value)
    return value.startswith('#') or value.startswith('data:image/')


def _check_svg_style(value):
    # Decode CSS escapes as well as the XML entities decoded by ElementTree.
    value = re.sub(r'/\*.*?\*/', '', value, flags=re.S)
    def unescape(match):
        code = match.group(1)
        return chr(int(code, 16)) if code and 0 < int(code, 16) <= 0x10ffff else (match.group(2) or '')
    value = re.sub(r'\\(?:([0-9a-fA-F]{1,6})\s?|([^\r\n])|\r?\n)', unescape, value)
    if '@import' in value.lower():
        raise HTTPException(400, 'SVG style @import is not allowed')
    for match in re.finditer(r'url\s*\((.*?)\)', value, re.I | re.S):
        if not _local_svg_reference(match.group(1).strip().strip('\'"')):
            raise HTTPException(400, 'SVG style external url() is not allowed')


def _check_svg_tree(root):
    for node in root.iter():
        local = node.tag.rsplit('}', 1)[-1].lower()
        if local in ('script', 'foreignobject'):
            raise HTTPException(400, f'SVG {local} elements are not allowed')
        if local == 'style':
            _check_svg_style(''.join(node.itertext()))
        for name, value in node.attrib.items():
            attr = name.rsplit('}', 1)[-1].lower()
            if attr.startswith('on'):
                raise HTTPException(400, 'SVG event attributes are not allowed')
            compact = _compact_svg_value(value)
            if (compact.startswith(('javascript:', 'vbscript:')) or
                    compact.startswith('data:') and not compact.startswith('data:image/')):
                raise HTTPException(400, 'SVG unsafe URL scheme is not allowed')
            if attr == 'href' and not _local_svg_reference(value):
                raise HTTPException(400, 'SVG external href is not allowed')
            if attr == 'style':
                _check_svg_style(value)


def sniff_kind(content, filename):
    ext = Path(filename).suffix.lower()
    prefix = content.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
    if ext in {'.html', '.htm', '.xhtml', '.js', '.mjs'} or re.match(
            br'<(?:!doctype\s+html|html\b|script\b)', prefix):
        raise HTTPException(400, 'HTML/XHTML/JavaScript drawings are not allowed')
    claimed = {'.pdf': 'pdf', '.png': 'png', '.jpg': 'jpeg', '.jpeg': 'jpeg', '.svg': 'svg'}.get(ext)
    kind = 'other'
    if content.startswith(b'%PDF-'):
        kind = 'pdf'
    elif content.startswith(b'\x89PNG\r\n\x1a\n'):
        kind = 'png'
    elif content.startswith(b'\xff\xd8\xff'):
        kind = 'jpeg'
    else:
        # XML is parsed only after rejecting entity declarations (including for .bin).
        try:
            xml = content.decode('utf-8')
        except UnicodeDecodeError:
            xml = ''
        if '<!doctype' in xml.lower() or '<!entity' in xml.lower():
            raise HTTPException(400, 'SVG DOCTYPE and ENTITY declarations are not allowed')
        try:
            root = ElementTree.fromstring(xml) if xml.strip() else None
        except ElementTree.ParseError:
            root = None
        if root is not None and root.tag.rsplit('}', 1)[-1].lower() == 'svg':
            if (re.search(r'<\s*(?:[\w.-]+:)?script\b', xml, re.I) or
                    re.search(r'javascript\s*:', xml, re.I) or
                    any(attr.rsplit('}', 1)[-1].lower().startswith('on')
                        for node in root.iter() for attr in node.attrib)):
                raise HTTPException(400, 'SVG script, event attributes and javascript: URLs are not allowed')
            _check_svg_tree(root)
            kind = 'svg'
    if claimed and kind != claimed:
        raise HTTPException(400, f'Drawing content mismatch: {ext} requires {claimed.upper()} content')
    return kind


def drawing_info(row):
    try:
        missing = not drawing_path(row['stored_name']).is_file()
    except HTTPException:
        missing = True
    return {key: row[key] for key in ('cam_no', 'kind', 'original_filename', 'size_bytes', 'uploaded_at')} | {
        'url': f"/api/drawings/{row['id']}/file", 'file_missing': missing}


async def attach_drawings(db, cams):
    """One query for all positions, even when a response includes many sets."""
    job_ids = sorted({cam['job_id'] for cam in cams})
    if not job_ids:
        return cams
    cursor = await db.execute(f"SELECT * FROM cam_drawings WHERE job_id IN ({','.join('?' for _ in job_ids)})", job_ids)
    drawings = {(row['job_id'], row['cam_no']): drawing_info(dict(row)) for row in await cursor.fetchall()}
    for cam in cams:
        cam['drawing'] = drawings.get((cam['job_id'], cam['cam_no']))
    return cams
