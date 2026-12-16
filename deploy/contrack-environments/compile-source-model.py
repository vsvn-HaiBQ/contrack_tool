#!/usr/bin/env python3
"""Compile known source-analysis data fields into a non-executable sampling model."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend/app/modules/contrack_environments'))
from source_model import compile_model

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('analysis_directory', type=Path)
parser.add_argument('--schema-version', default='5.2.2')
parser.add_argument('--output', required=True, type=Path)
parser.add_argument('--version-source', type=Path, help='Current-version ConTrack source root; verify ORM and query references against this version.')
args = parser.parse_args()
if args.version_source:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from app.modules.contrack_environments.version_model_compiler import compile_version_model
    model = compile_version_model(args.analysis_directory, args.version_source, args.schema_version)
else:
    model = compile_model(args.analysis_directory, args.schema_version)
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(json.dumps(model, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(f"Compiled {len(model['tables'])} current-server tables; executable source SQL/DDL was not imported.")
