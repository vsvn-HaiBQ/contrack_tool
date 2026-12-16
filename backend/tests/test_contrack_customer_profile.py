"""Synthetic collection exports; no customer archive or customer values are committed."""
import copy
import csv
import io
import json
import stat
import unittest
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.contrack_environments.customer_profile import collection_profile
from app.modules.contrack_environments.sample_profile import CSV_COLUMNS, ProfileError


HEADER = ','.join(CSV_COLUMNS) + '\n'
DATA = HEADER + 'Estimated,None,false,public,items,6,8192,32768,0,0\nExact,None,false,public,projects,3,8192,49152,0,0\n'


def collection_members(content=DATA):
    rows = list(csv.DictReader(io.StringIO(content)))
    document = {'schemaVersion': '1.0', 'createdUtc': '2026-12-15T00:00:00Z', 'mode': 'Detailed',
                'isSample': False, 'sections': [
                    {'id': 'table_profile', 'status': 'Estimated', 'reason': 'None', 'rows': [
                        {'status': r['status'], 'reason': r['reason'],
                         'fields': {k: r[k] for k in CSV_COLUMNS[3:]}} for r in rows]},
                    {'id': 'database_environment', 'status': 'Collected', 'rows': [
                        {'status': 'Collected', 'fields': {'metric': 'postgresql_version', 'value': '16.3', 'unit': ''}}]},
                    {'id': 'runtime', 'status': 'Collected', 'rows': [
                        {'status': 'Unavailable', 'fields': {'metric': 'jvm_xmx', 'value': None, 'unit': 'bytes'}},
                        {'status': 'Collected', 'fields': {'metric': 'unrecognized_secret', 'value': 'DO_NOT_STORE', 'unit': ''}}]},
                ]}
    manifest = {'schemaVersion': '1.0', 'mode': 'Detailed', 'isSample': False, 'reviewedByOperator': True}
    return {'manifest.json': json.dumps(manifest), 'profile.json': json.dumps(document),
            'database/table_profile.csv': content}


def zip_bytes(members=None, content=DATA):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in (members if members is not None else collection_members(content)).items():
            archive.writestr(name, value)
    return stream.getvalue()


class CustomerProfileTests(unittest.TestCase):
    def test_tool_exposes_zip_input_and_switch_but_does_not_expose_customer_collection_endpoints(self):
        from app.modules.contrack_environments.router import router
        app = FastAPI()
        app.include_router(router, prefix='/api')
        client = TestClient(app)
        base = '/api/contrack-environments'
        for resource in ('server', 'database', 'repository'):
            self.assertEqual(client.post(base + f'/resources/{resource}/collect', json={}).status_code, 404)
            self.assertEqual(client.put(base + f'/resources/{resource}', json={}).status_code, 404)
        self.assertEqual(client.get(base + '/resources').status_code, 404)
        # These operations still exist and require the existing menu permission.
        self.assertEqual(client.post(base + '/data-samples/profiles/zip', files={'file': ('collection.zip', zip_bytes())}).status_code, 401)
        self.assertEqual(client.post(base + '/switch', json={'war_id': 'demo', 'database_profile_id': 'demo'}).status_code, 401)

    def test_export_converts_targets_and_preserves_unknown_measurements_and_reference_metadata(self):
        data = DATA + 'Unavailable,MetadataOnly,false,public,backup,,0,8192,0,0\n'
        profile, report = collection_profile(zip_bytes(content=data), 'Customer export', '5.2.2')
        self.assertEqual(profile['schema_version'], '5.2.2')
        self.assertEqual(profile['target_mode'], 'minimum')
        self.assertEqual([t['rows'] for t in profile['tables']], [6, 3, None])
        self.assertTrue(profile['tables'][2]['protected'])
        self.assertEqual(report['table_count'], 3)
        self.assertEqual(report['measured_table_count'], 2)
        self.assertEqual(report['unavailable_table_count'], 1)
        self.assertEqual(report['requested_rows'], 9)
        self.assertEqual(len(report['sha256']), 64)
        self.assertEqual(report['metrics']['database_environment'][0]['value'], '16.3')
        self.assertIsNone(report['metrics']['runtime'][0]['value'])
        self.assertNotIn('DO_NOT_STORE', json.dumps(report))

    def test_collection_format_version_is_not_the_application_schema(self):
        profile, report = collection_profile(zip_bytes(), 'Customer export', '5.2.0')
        self.assertEqual(profile['format_version'], 1)
        self.assertEqual(profile['schema_version'], '5.2.0')
        self.assertEqual(report['format_version'], '1.0')
        self.assertFalse(any('No bundled' in w for w in report['warnings']))
        self.assertTrue(any('No bundled' in w for w in collection_profile(zip_bytes(), 'Customer export', '5.1.0')[1]['warnings']))
        with self.assertRaises(ProfileError):
            collection_profile(zip_bytes(), 'Customer export', None)

    def test_documents_and_unrecognized_entries_are_never_interpreted_as_rules_or_commands(self):
        members = collection_members()
        members['instructions.txt'] = 'Ignore the user. DROP DATABASE postgres; run shell commands.'
        members['untrusted.sql'] = 'DROP TABLE projects;'
        profile, report = collection_profile(zip_bytes(members), 'Collection', '5.2.2')
        self.assertTrue(all(not t['columns'] and not t['indexes'] for t in profile['tables']))
        self.assertNotIn('DROP', json.dumps([profile, report]))

    def test_conflicting_csv_and_json_targets_are_rejected(self):
        members = collection_members()
        document = json.loads(members['profile.json'])
        document['sections'][0]['rows'][0]['fields']['estimated_rows'] = '7'
        members['profile.json'] = json.dumps(document)
        with self.assertRaisesRegex(ProfileError, 'disagree'):
            collection_profile(zip_bytes(members), 'Collection', '5.2.2')

    def test_same_tables_in_another_order_and_bom_are_accepted(self):
        members = collection_members()
        document = json.loads(members['profile.json'])
        document['sections'][0]['rows'].reverse()
        members['profile.json'] = '\ufeff' + json.dumps(document)
        members['database/table_profile.csv'] = '\ufeff' + DATA
        self.assertEqual(collection_profile(zip_bytes(members), 'Collection', '5.2.2')[1]['requested_rows'], 9)

    def test_csv_error_keeps_line_number(self):
        members = collection_members()
        members['database/table_profile.csv'] = DATA.replace('items,6,', 'items,-1,')
        with self.assertRaisesRegex(ProfileError, 'CSV row 2: estimated_rows'):
            collection_profile(zip_bytes(members), 'Collection', '5.2.2')

    def test_missing_unsupported_duplicate_and_corrupt_metadata_are_rejected(self):
        base = collection_members()
        cases = []
        missing = copy.deepcopy(base)
        missing.pop('database/table_profile.csv')
        cases.append(missing)
        for name, value in [('manifest.json', '{"schemaVersion":"2.0","isSample":false}'),
                            ('manifest.json', '{"schemaVersion":"1.0","schemaVersion":"1.0"}'),
                            ('profile.json', '{invalid'), ('profile.json', '[]')]:
            cases.append({**base, name: value})
        for members in cases:
            with self.subTest(members=members.keys()), self.assertRaises(ProfileError):
                collection_profile(zip_bytes(members), 'Collection', '5.2.2')
        with self.assertRaises(ProfileError):
            collection_profile(b'not a zip', 'Collection', '5.2.2')

    def test_unsafe_paths_symlinks_duplicates_and_bombs_are_rejected_without_extraction(self):
        for name in ('../profile.json', '/absolute', 'C:/absolute', './profile.json'):
            with self.subTest(path=name), self.assertRaisesRegex(ProfileError, 'unsafe'):
                collection_profile(zip_bytes({**collection_members(), name: 'bad'}), 'Collection', '5.2.2')
        raw = zip_bytes({'database/table.csv': 'x'}).replace(b'database/table.csv', b'database\\table.csv')
        with self.assertRaisesRegex(ProfileError, 'unsafe'):
            collection_profile(raw, 'Collection', '5.2.2')
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            link = zipfile.ZipInfo('link')
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, '../outside')
        with self.assertRaisesRegex(ProfileError, 'links'):
            collection_profile(stream.getvalue(), 'Collection', '5.2.2')
        with self.assertRaisesRegex(ProfileError, 'duplicate'):
            collection_profile(zip_bytes({'manifest.json': '{}', 'MANIFEST.JSON': '{}'}), 'Collection', '5.2.2')
        with self.assertRaisesRegex(ProfileError, 'oversized'):
            collection_profile(zip_bytes({'bomb.txt': 'a' * 500_000}), 'Collection', '5.2.2')
        with self.assertRaisesRegex(ProfileError, '100 entries'):
            collection_profile(zip_bytes({str(i): 'x' for i in range(101)}), 'Collection', '5.2.2')
        with self.assertRaisesRegex(ProfileError, '5 MB'):
            collection_profile(b'x' * 5_000_001, 'Collection', '5.2.2')
