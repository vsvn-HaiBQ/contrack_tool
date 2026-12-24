"""Small, valid demo documents. These are fixtures, never reconstructed customer files."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
import re
import unicodedata
from xml.sax.saxutils import escape
import zipfile

FIXTURE_VERSION = 'contrack-demo-1'
SUPPORTED = {'.xlsx', '.docx', '.txt', '.csv', '.md', '.json', '.xml', '.html', '.htm', '.pdf'}


def relative_path(value, *, folder=False):
    """Conservative intersection of SVN paths and Windows working-copy filenames.

    Retain raw Unicode and spaces; callers URL-encode each segment exactly once.
    Reject ambiguous spellings instead of silently changing the DB mapping.
    """
    if not isinstance(value, str):
        raise ValueError('Missing repository path.')
    if folder and value in ('', '/'):
        return ''
    value = value.replace('\\', '/')
    if value.startswith('/') or len(value) > 1800:
        raise ValueError('Repository path must be relative and at most 1800 characters.')
    parts = value.split('/')
    reserved = re.compile(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', re.I)
    for part in parts:
        if (not part or part in ('.', '..') or part.lower() in ('.svn', '.git')
                or part.endswith((' ', '.')) or reserved.match(part)
                or any(ord(c) < 32 or c in '<>:"|?*' for c in part)):
            raise ValueError('Unsafe or Windows-incompatible repository path.')
    return '/'.join(parts)


def collision_key(value):
    return unicodedata.normalize('NFC', value).casefold()


def _zip(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in entries.items():
            # Stable fixture digest across retries and machines.
            item = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, body.encode('utf-8'))
    return output.getvalue()


def document(path, labels=()):
    suffix = Path(path).suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError('No demo template for ' + (suffix or 'a file without an extension') + '.')
    # Strip characters XML 1.0 cannot represent. Never include credentials or full DB rows.
    clean = lambda v: ''.join(c for c in str(v)[:300] if c in '\n\r\t' or ord(c) >= 32)
    lines = ['ConTrack demo document', 'Synthetic content; original customer file is unavailable.',
             'File: ' + path, *[clean(v) for v in labels[:100]]]
    text = '\n'.join(lines) + '\n'
    if suffix == '.xlsx':
        ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        rows = ''.join('<row r="{0}"><c r="A{0}" t="inlineStr"><is><t xml:space="preserve">{1}</t></is></c></row>'.format(i, escape(v))
                       for i, v in enumerate(lines, 1))
        return _zip({
            '[Content_Types].xml': '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
            '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
            'xl/workbook.xml': '<workbook xmlns="' + ns + '" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Demo" sheetId="1" r:id="rId1"/></sheets></workbook>',
            'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
            'xl/worksheets/sheet1.xml': '<worksheet xmlns="' + ns + '"><sheetData>' + rows + '</sheetData></worksheet>'})
    if suffix == '.docx':
        paragraphs = ''.join('<w:p><w:r><w:t xml:space="preserve">' + escape(v) + '</w:t></w:r></w:p>' for v in lines)
        return _zip({
            '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
            '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
            'word/document.xml': '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + paragraphs + '<w:sectPr/></w:body></w:document>'})
    if suffix == '.csv':
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(['No.', 'Demo content'])
        writer.writerows(enumerate(lines, 1))
        return ('\ufeff' + output.getvalue()).encode('utf-8')
    if suffix == '.json':
        return json.dumps({'synthetic': True, 'file': path, 'content': lines}, ensure_ascii=False, indent=2).encode('utf-8')
    if suffix == '.xml':
        return ('<?xml version="1.0" encoding="UTF-8"?><demo>' + ''.join('<line>' + escape(v) + '</line>' for v in lines) + '</demo>').encode('utf-8')
    if suffix in ('.html', '.htm'):
        return ('<!doctype html><html><head><meta charset="UTF-8"><title>ConTrack demo</title></head><body><pre>' + escape(text) + '</pre></body></html>').encode('utf-8')
    if suffix == '.pdf':
        literal = lambda v: v.encode('ascii', 'replace').decode().replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        stream = ('BT /F1 10 Tf 40 800 Td 14 TL ' + ' '.join('(' + literal(v[:100]) + ') Tj T*' for v in lines[:48]) + ' ET').encode()
        objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                   b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
                   b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
                   b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream']
        body, offsets = b'%PDF-1.4\n', [0]
        for i, obj in enumerate(objects, 1):
            offsets.append(len(body))
            body += str(i).encode() + b' 0 obj\n' + obj + b'\nendobj\n'
        start = len(body)
        body += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(f'{v:010d} 00000 n \n'.encode() for v in offsets[1:])
        return body + b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(start).encode() + b'\n%%EOF\n'
    return text.encode('utf-8')


def content_digest(path, labels=()):
    return hashlib.sha256(document(path, labels)).hexdigest()
