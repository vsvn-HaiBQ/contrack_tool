#!/usr/bin/env bash
# Run on the Linux host after configuring the restricted SSH host runner.
set -euo pipefail
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)"
mapfile -d '' -t saved_config < <(python3 "$SCRIPT_DIR/configure-version-switch.py" --project "$PROJECT_DIR" --print-nul)
test "${#saved_config[@]}" -eq 5 || exit 1
export CT_ENV_ROOT="${saved_config[0]}" CT_ENV_CONFIG="${saved_config[1]}" CT_SWITCH_SSH_DIR="${saved_config[2]}"
export COMPOSE_FILE="${saved_config[3]}" COMPOSE_PATH_SEPARATOR="${saved_config[4]}"

# Key mode requires id_ed25519; password mode does not. The rebuilt backend validates
# the selected authentication method and its credential before calling the host.
for required in "$CT_ENV_CONFIG" "$CT_SWITCH_SSH_DIR/known_hosts"; do
  test -f "$required" || { printf 'Missing required file: %s\nRead docs/contrack-version-switch.md first.\n' "$required" >&2; exit 1; }
done
test -d "$CT_ENV_ROOT/runtime/server/webapps"
test -f "$CT_ENV_ROOT/runtime/server/conf/server.xml"

cd -- "$PROJECT_DIR"
compose() {
  docker compose --project-directory "$PROJECT_DIR" "$@"
}
compose config --quiet
# The regular multi-stage backend build includes fresh code, bundled assets and opt-in SSH tools.
compose build backend frontend
compose up -d postgres redis
compose up -d --no-deps --force-recreate backend frontend
compose exec -T backend python - <<'PYTHON'
from app.modules.contrack_environments.config import load_settings
from app.modules.contrack_environments.version_switch import VersionSwitchService
settings = load_settings()
if not settings.enabled or settings.operation_mode != "switch_version":
    raise SystemExit("Backend must load enabled switch_version configuration.")
service = VersionSwitchService(settings)
host = service._check_host()
catalog = service.catalog()
print("VERIFIED: switch_version enabled; host runner, JDBC selector, PostgreSQL and shared root checked.")
print("SSH authentication:", settings.switch_version.auth_method)
print("Database schema verification:", host["schema_verification"])
print("WARs:", len(catalog["wars"]), "database baselines:", len(catalog["databases"]))
PYTHON
printf '\nReload with Ctrl+F5, choose ConTrack WAR and Database Profile, then Validate selection / Switch Version.\n'
printf 'No application WAR or database has been switched by this launcher.\n'
printf 'Deployment paths and Compose selection are saved in project .env; normal docker compose updates retain them.\n'
