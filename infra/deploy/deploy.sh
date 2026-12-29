#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/opt/aerofleet"
APP_DIR="${APP_ROOT}/app"
ENV_FILE="${APP_ROOT}/.env.prod"
TARGET_SHA_FILE="${APP_ROOT}/target_sha"
DEPLOY_STATUS_FILE="${APP_ROOT}/deploy.status"
DATA_MOUNT="/mnt/aerofleet-data"
CADDY_STATE_DIR="/var/lib/caddy"
BACKUP_DIR="${DATA_MOUNT}/backups"

REQUESTED_SHA=""
ROLLBACK_CODE_ONLY=0
CONFIRM_SCHEMA_COMPATIBLE=0
DEPLOY_STAGE="validation"
DEPLOY_FINISHED=0
MIGRATIONS_RUN=0
PREV_SHA="<none>"
TARGET_SHA="<unset>"
CHECKED_OUT_SHA="<unset>"
BACKUP_FILE=""
BACKUP_TMP_FILE=""
BACKUP_CKSUM_TMP_FILE=""
PUBLISHED_DUMP_FILE=""
PUBLISHED_CKSUM_FILE=""
IN_PUBLISH=0
PENDING_SIGNAL=""

usage() {
  cat >&2 <<'USAGE'
Usage:
  sudo /opt/aerofleet/deploy.sh [--sha <40-char-sha>]
  sudo /opt/aerofleet/deploy.sh --sha <40-char-sha> --rollback-code-only --confirm-schema-compatible
USAGE
}

write_deploy_status() {
  local status="$1" rc="$2" tmp_status
  [ -d "${APP_ROOT}" ] || return 0
  tmp_status="$(mktemp "${APP_ROOT}/.deploy_status.XXXXXX" 2>/dev/null || true)"
  [ -n "${tmp_status}" ] || return 0
  if printf 'stage=%s\nstatus=%s\ntarget_sha=%s\nprev_sha=%s\nexit_code=%s\nmigrations_run=%s\nbackup_file=%s\nupdated_at=%s\n' \
    "${DEPLOY_STAGE}" "${status}" "${TARGET_SHA}" "${PREV_SHA}" "${rc}" "${MIGRATIONS_RUN}" "${BACKUP_FILE:-none}" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${tmp_status}" \
    && chmod 0600 "${tmp_status}" \
    && mv -f "${tmp_status}" "${DEPLOY_STATUS_FILE}"; then
    return 0
  fi
  rm -f "${tmp_status}"
  return 0
}

set_stage() {
  DEPLOY_STAGE="$1"
  write_deploy_status "in_progress" "0"
  echo "[deploy] Stage: ${DEPLOY_STAGE}"
}

cleanup_backup_tmp() {
  local p
  for p in "${BACKUP_CKSUM_TMP_FILE}" "${BACKUP_TMP_FILE}" "${PUBLISHED_CKSUM_FILE}" "${PUBLISHED_DUMP_FILE}"; do
    [ -n "${p}" ] || continue
    if [ -e "${p}" ] && ! rm -f "${p}"; then
      echo "WARNING: Failed to remove incomplete backup artifact: ${p}" >&2
    fi
  done
  BACKUP_TMP_FILE=""
  BACKUP_CKSUM_TMP_FILE=""
  PUBLISHED_DUMP_FILE=""
  PUBLISHED_CKSUM_FILE=""
}

print_recovery_guidance() {
  if [[ "${PREV_SHA}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Previous target SHA preserved: ${PREV_SHA}" >&2
  else
    echo "Previous target SHA unavailable (${PREV_SHA}); ${TARGET_SHA_FILE} unchanged." >&2
  fi
  echo "Status: ${DEPLOY_STATUS_FILE} (stage=${DEPLOY_STAGE})." >&2
  if [ "${MIGRATIONS_RUN}" -eq 1 ]; then
    echo "WARNING: Migrations ran (backup: ${BACKUP_FILE:-none}). Do NOT run 'alembic downgrade' or blindly start the old app." >&2
    echo "Recover: fix forward (--sha ${TARGET_SHA}), verified code-only rollback (--sha ${PREV_SHA} --rollback-code-only --confirm-schema-compatible), or restore ${BACKUP_FILE:-<backup>}." >&2
  elif [[ "${PREV_SHA}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "No migrations ran. Check 'docker compose ... ps --all' (HEAD may have moved); rerun --sha ${PREV_SHA} (or --rollback-code-only --confirm-schema-compatible)." >&2
  fi
}

fail_stage() {
  local rc="$1" msg="$2"
  DEPLOY_FINISHED=1
  IN_PUBLISH=0
  cleanup_backup_tmp
  write_deploy_status "failed" "${rc}"
  echo "ERROR [${DEPLOY_STAGE}]: ${msg} (exit ${rc})." >&2
  print_recovery_guidance
  exit "${rc}"
}

on_deploy_err() {
  local rc="$?" line_no="$1"
  [ "${DEPLOY_FINISHED}" -eq 1 ] && exit "${rc}"
  fail_stage "${rc}" "Unexpected failure at line ${line_no}"
}

on_deploy_signal() {
  local sig="$1" rc="$2"
  [ "${DEPLOY_FINISHED}" -eq 1 ] && exit "${rc}"
  if [ "${IN_PUBLISH}" -eq 1 ]; then
    PENDING_SIGNAL="${sig}:${rc}"
    return 0
  fi
  DEPLOY_FINISHED=1
  cleanup_backup_tmp
  write_deploy_status "interrupted" "${rc}"
  echo "ERROR [${DEPLOY_STAGE}]: Interrupted by ${sig}." >&2
  print_recovery_guidance
  exit "${rc}"
}

check_pending_signal() {
  if [ -n "${PENDING_SIGNAL}" ]; then
    IN_PUBLISH=0
    on_deploy_signal "${PENDING_SIGNAL%%:*}" "${PENDING_SIGNAL#*:}"
  fi
}

trap 'on_deploy_err "${LINENO}"' ERR
trap 'on_deploy_signal "SIGINT" 130' INT
trap 'on_deploy_signal "SIGTERM" 143' TERM

while [ "$#" -gt 0 ]; do
  case "$1" in
    --sha)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --sha requires a 40-char lowercase hex SHA." >&2
        usage
        exit 1
      fi
      REQUESTED_SHA="$2"
      shift 2
      ;;
    --rollback-code-only)
      ROLLBACK_CODE_ONLY=1
      shift
      ;;
    --confirm-schema-compatible)
      CONFIRM_SCHEMA_COMPATIBLE=1
      shift
      ;;
    --pull)
      echo "ERROR: --pull removed; use --sha <40-char-sha>." >&2
      usage
      exit 1
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [ "${ROLLBACK_CODE_ONLY}" -eq 1 ] && [ "${CONFIRM_SCHEMA_COMPATIBLE}" -ne 1 ]; then
  echo "ERROR: --rollback-code-only requires --confirm-schema-compatible." >&2
  exit 1
fi
if [ "${CONFIRM_SCHEMA_COMPATIBLE}" -eq 1 ] && [ "${ROLLBACK_CODE_ONLY}" -ne 1 ]; then
  echo "ERROR: --confirm-schema-compatible requires --rollback-code-only." >&2
  exit 1
fi
if [ "${ROLLBACK_CODE_ONLY}" -eq 1 ] && [ -z "${REQUESTED_SHA}" ]; then
  echo "ERROR: --rollback-code-only requires --sha <40-char-sha>." >&2
  exit 1
fi

run_git() {
  if id ubuntu >/dev/null 2>&1; then
    sudo -u ubuntu git -C "${APP_DIR}" "$@"
  else
    git -c safe.directory="${APP_DIR}" -C "${APP_DIR}" "$@"
  fi
}

is_valid_sha() {
  [[ "$1" =~ ^[0-9a-f]{40}$ ]]
}

validate_sha() {
  if ! is_valid_sha "$1"; then
    fail_stage 1 "$2 must be a 40-char lowercase hex SHA, got: $1"
  fi
}

# Prints diagnostics to stderr and returns non-zero without calling fail_stage
# inside command substitutions, preventing duplicate ERROR blocks.
read_target_sha() {
  local file="$1" line="" line_count
  if [ ! -f "${file}" ]; then
    echo "Missing ${file}." >&2
    return 1
  fi
  line_count="$(wc -l < "${file}")"
  if [ "${line_count}" -gt 1 ]; then
    echo "${file} must contain one line." >&2
    return 1
  fi
  if ! IFS= read -r line < "${file}" && [ -z "${line}" ]; then
    echo "${file} is empty." >&2
    return 1
  fi
  if [ -n "$(tail -n +2 "${file}")" ]; then
    echo "${file} must not contain extra lines." >&2
    return 1
  fi
  if ! is_valid_sha "${line}"; then
    echo "${file} must be a 40-char lowercase hex SHA." >&2
    return 1
  fi
  printf '%s' "${line}"
}

write_target_sha_atomic() {
  local sha="$1" tmp_file
  if ! tmp_file="$(mktemp "${APP_ROOT}/.target_sha.XXXXXX")" || [ -z "${tmp_file}" ]; then
    return 1
  fi
  if ! printf '%s\n' "${sha}" > "${tmp_file}" \
    || ! chmod 0644 "${tmp_file}" \
    || ! mv -f "${tmp_file}" "${TARGET_SHA_FILE}"; then
    rm -f "${tmp_file}"
    return 1
  fi
}

[ -d "${APP_DIR}/.git" ] || { echo "ERROR: Missing repo at ${APP_DIR}." >&2; exit 1; }
[ -f "${ENV_FILE}" ] || { echo "ERROR: Missing ${ENV_FILE} (chmod 600)." >&2; exit 1; }

PERMS="$(stat -c '%a' "${ENV_FILE}")"
if [ "${PERMS}" != "600" ] && [ "${PERMS}" != "400" ]; then
  echo "ERROR: ${ENV_FILE} perms are ${PERMS}; expected 600/400." >&2
  exit 1
fi

validate_env_prod() {
  local file="$1"
  env_err() {
    echo "ERROR: $1 in ${file}." >&2
    exit 1
  }
  LC_ALL=C grep -q $'\r' "${file}" && env_err "CRLF line endings"

  local line key val upper_val seen_keys=" "
  local pg_user="" pg_pass="" pg_db="" pepper="" jwt="" cors=""
  local app_env="" debug_val="" fe_bind="" fe_port=""
  local db_mem="" migrate_mem="" backend_mem="" frontend_mem=""
  local has_db_mem=0 has_migrate_mem=0 has_backend_mem=0 has_frontend_mem=0
  local pepper_nw jwt_nw cors_item cors_count=0
  local -a cors_items
  local hostport host port label_count total_steady_bytes
  local PARSED_MEM_BYTES=0 db_bytes migrate_bytes backend_bytes frontend_bytes

  parse_mem_bytes() {
    local var_name="$1" raw_val="$2" lower_val digits unit mult
    lower_val="$(printf '%s' "${raw_val}" | tr '[:upper:]' '[:lower:]')"
    [[ "${lower_val}" =~ ^([1-9][0-9]*)(b|k|kb|m|mb|g|gb)?$ ]] || env_err "${var_name} invalid memory syntax"
    digits="${BASH_REMATCH[1]}"
    unit="${BASH_REMATCH[2]:-b}"
    case "${unit}" in
      b) [ "${#digits}" -le 10 ] || env_err "${var_name} too large"; mult=1 ;;
      k|kb) [ "${#digits}" -le 7 ] || env_err "${var_name} too large"; mult=1024 ;;
      m|mb) [ "${#digits}" -le 4 ] || env_err "${var_name} too large"; mult=1048576 ;;
      g|gb) [ "${#digits}" -le 2 ] || env_err "${var_name} too large"; mult=1073741824 ;;
      *) env_err "${var_name} bad unit" ;;
    esac
    PARSED_MEM_BYTES=$((digits * mult))
  }

  check_mem_range() {
    local var_name="$1" raw_val="$2" min_b="$3" max_b="$4"
    parse_mem_bytes "${var_name}" "${raw_val}"
    if [ "${PARSED_MEM_BYTES}" -lt "${min_b}" ] || [ "${PARSED_MEM_BYTES}" -gt "${max_b}" ]; then
      env_err "${var_name} outside $((min_b / 1048576))m-$((max_b / 1048576))m"
    fi
  }

  validate_hostname() {
    local h="$1" lbl last_lbl octet
    local -a labels
    [ -n "${h}" ] && [ "${#h}" -le 253 ] || return 1
    case "${h}" in .*|*.) return 1 ;; esac
    IFS='.' read -r -a labels <<< "${h}" || return 1
    label_count="${#labels[@]}"
    [ "${label_count}" -ge 1 ] || return 1
    if [[ "${h}" =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
      for lbl in "${labels[@]}"; do
        [[ "${lbl}" =~ ^(0|[1-9][0-9]{0,2})$ ]] || return 1
        octet=$((10#${lbl}))
        [ "${octet}" -le 255 ] || return 1
      done
      return 0
    fi
    for lbl in "${labels[@]}"; do
      [ "${#lbl}" -ge 1 ] && [ "${#lbl}" -le 63 ] || return 1
      [[ "${lbl}" =~ ^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$ ]] || return 1
    done
    last_lbl="${labels[$((label_count - 1))]}"
    [[ "${last_lbl}" =~ ^[0-9]+$ ]] && return 1
    return 0
  }

  while IFS= read -r line || [ -n "${line}" ]; do
    case "${line}" in ""|[[:space:]]*\#*|\#*) continue ;; esac
    [[ "${line}" == *=* ]] || env_err "malformed line without '='"
    key="${line%%=*}"
    val="${line#*=}"
    [[ "${key}" =~ ^[A-Z0-9_]+$ ]] || env_err "invalid var name"
    case "${seen_keys}" in *" ${key} "*) env_err "duplicate ${key}" ;; esac
    seen_keys="${seen_keys}${key} "
    upper_val="$(printf '%s' "${val}" | tr '[:lower:]' '[:upper:]')"
    case "${upper_val}" in *CHANGE_ME*|*REPLACE_ME*|*YOUR_DOMAIN*) env_err "${key} placeholder" ;; esac
    case "${key}" in
      POSTGRES_USER) pg_user="${val}" ;;
      POSTGRES_PASSWORD) pg_pass="${val}" ;;
      POSTGRES_DB) pg_db="${val}" ;;
      API_KEY_PEPPER) pepper="${val}" ;;
      JWT_SECRET_KEY) jwt="${val}" ;;
      CORS_ALLOWED_ORIGINS) cors="${val}" ;;
      APP_ENV) app_env="${val}" ;;
      DEBUG) debug_val="${val}" ;;
      FRONTEND_BIND) fe_bind="${val}" ;;
      FRONTEND_PORT) fe_port="${val}" ;;
      DB_MEM_LIMIT) has_db_mem=1; db_mem="${val}" ;;
      MIGRATE_MEM_LIMIT) has_migrate_mem=1; migrate_mem="${val}" ;;
      BACKEND_MEM_LIMIT) has_backend_mem=1; backend_mem="${val}" ;;
      FRONTEND_MEM_LIMIT) has_frontend_mem=1; frontend_mem="${val}" ;;
    esac
  done < "${file}"

  [ -n "${app_env}" ] || env_err "missing APP_ENV"
  [ -n "${debug_val}" ] || env_err "missing DEBUG"
  [ -n "${fe_bind}" ] || env_err "missing FRONTEND_BIND"
  [ -n "${fe_port}" ] || env_err "missing FRONTEND_PORT"
  [ -n "${pg_user}" ] || env_err "missing POSTGRES_USER"
  [ -n "${pg_pass}" ] || env_err "missing POSTGRES_PASSWORD"
  [ -n "${pg_db}" ] || env_err "missing POSTGRES_DB"
  [ -n "${pepper}" ] || env_err "missing API_KEY_PEPPER"
  [ -n "${jwt}" ] || env_err "missing JWT_SECRET_KEY"
  [ -n "${cors}" ] || env_err "missing CORS_ALLOWED_ORIGINS"

  [ "${app_env}" = "production" ] || env_err "APP_ENV must be production"
  [ "${debug_val}" = "false" ] || env_err "DEBUG must be false"
  [ "${fe_bind}" = "127.0.0.1" ] || env_err "FRONTEND_BIND must be 127.0.0.1"
  [ "${fe_port}" = "8080" ] || env_err "FRONTEND_PORT must be 8080"

  if [ "${has_db_mem}" -eq 1 ]; then [ -n "${db_mem}" ] || env_err "empty DB_MEM_LIMIT"; else db_mem="512m"; fi
  if [ "${has_migrate_mem}" -eq 1 ]; then [ -n "${migrate_mem}" ] || env_err "empty MIGRATE_MEM_LIMIT"; else migrate_mem="256m"; fi
  if [ "${has_backend_mem}" -eq 1 ]; then [ -n "${backend_mem}" ] || env_err "empty BACKEND_MEM_LIMIT"; else backend_mem="512m"; fi
  if [ "${has_frontend_mem}" -eq 1 ]; then [ -n "${frontend_mem}" ] || env_err "empty FRONTEND_MEM_LIMIT"; else frontend_mem="128m"; fi

  check_mem_range "DB_MEM_LIMIT" "${db_mem}" 134217728 805306368; db_bytes="${PARSED_MEM_BYTES}"
  check_mem_range "MIGRATE_MEM_LIMIT" "${migrate_mem}" 67108864 402653184; migrate_bytes="${PARSED_MEM_BYTES}"
  check_mem_range "BACKEND_MEM_LIMIT" "${backend_mem}" 134217728 805306368; backend_bytes="${PARSED_MEM_BYTES}"
  check_mem_range "FRONTEND_MEM_LIMIT" "${frontend_mem}" 33554432 268435456; frontend_bytes="${PARSED_MEM_BYTES}"

  total_steady_bytes=$((db_bytes + backend_bytes + frontend_bytes))
  [ "${total_steady_bytes}" -le 1476395008 ] || env_err "steady-state mem >1408m"
  [ "$((db_bytes + migrate_bytes))" -le 1476395008 ] || env_err "migration mem >1408m"

  [[ "${pg_user}" =~ ^[A-Za-z0-9_.-]+$ ]] || env_err "bad POSTGRES_USER"
  [[ "${pg_db}" =~ ^[A-Za-z0-9_.-]+$ ]] || env_err "bad POSTGRES_DB"
  { [ "${#pg_pass}" -ge 16 ] && [[ "${pg_pass}" =~ ^[A-Za-z0-9._~-]+$ ]]; } || env_err "POSTGRES_PASSWORD must be 16+ URL-safe chars"

  pepper_nw="$(printf '%s' "${pepper}" | tr -d '[:space:]')"
  jwt_nw="$(printf '%s' "${jwt}" | tr -d '[:space:]')"
  [ "${#pepper_nw}" -ge 32 ] || env_err "API_KEY_PEPPER <32 non-ws chars"
  [ "${#jwt_nw}" -ge 32 ] || env_err "JWT_SECRET_KEY <32 non-ws chars"
  [ "${pepper}" != "${jwt}" ] || env_err "JWT_SECRET_KEY equals API_KEY_PEPPER"

  [[ ",${cors}," =~ ,[[:space:]]*, ]] && env_err "CORS_ALLOWED_ORIGINS empty entry"
  IFS=',' read -r -a cors_items <<< "${cors}" || env_err "CORS_ALLOWED_ORIGINS parse failed"
  for cors_item in "${cors_items[@]}"; do
    cors_item="${cors_item#"${cors_item%%[![:space:]]*}"}"
    cors_item="${cors_item%"${cors_item##*[![:space:]]}"}"
    [ -n "${cors_item}" ] || env_err "CORS_ALLOWED_ORIGINS empty entry"
    [[ "${cors_item}" == https://* ]] || env_err "CORS_ALLOWED_ORIGINS must use https://"
    hostport="${cors_item#https://}"
    case "${hostport}" in
      ""|*/*|*\?*|*\#*|*@*|*\**|*\[*|*\]*|*[[:space:]]*) env_err "CORS_ALLOWED_ORIGINS invalid origin" ;;
    esac
    if [[ "${hostport}" == *:* ]]; then
      host="${hostport%%:*}"
      port="${hostport#*:}"
      if [[ "${port}" == *:* ]] || ! [[ "${port}" =~ ^[1-9][0-9]{0,4}$ ]] || [ "${port}" -lt 1 ] || [ "${port}" -gt 65535 ]; then
        env_err "CORS_ALLOWED_ORIGINS invalid port"
      fi
    else
      host="${hostport}"
    fi
    validate_hostname "${host}" || env_err "CORS_ALLOWED_ORIGINS invalid host"
    cors_count=$((cors_count + 1))
  done
  [ "${cors_count}" -ge 1 ] || env_err "CORS_ALLOWED_ORIGINS empty"
}

validate_env_prod "${ENV_FILE}"

DIRTY_STATUS="$(run_git status --porcelain)"
if [ -n "${DIRTY_STATUS}" ]; then
  echo "ERROR: Dirty repo at ${APP_DIR}:" >&2
  echo "${DIRTY_STATUS}" >&2
  exit 1
fi

if [ -f "${TARGET_SHA_FILE}" ]; then
  if ! PREV_CANDIDATE="$(read_target_sha "${TARGET_SHA_FILE}")"; then
    fail_stage 1 "Invalid ${TARGET_SHA_FILE}."
  fi
  PREV_SHA="${PREV_CANDIDATE}"
fi
write_deploy_status "in_progress" "0"

mountpoint -q "${DATA_MOUNT}" || fail_stage 1 "Data volume not mounted at ${DATA_MOUNT}."
mountpoint -q "${CADDY_STATE_DIR}" || fail_stage 1 "Caddy dir not bind-mounted at ${CADDY_STATE_DIR}."
if [ "$(stat -c '%d:%i' "${CADDY_STATE_DIR}")" != "$(stat -c '%d:%i' "${DATA_MOUNT}/caddy")" ]; then
  fail_stage 1 "${CADDY_STATE_DIR} inode mismatch vs ${DATA_MOUNT}/caddy."
fi

if [ -n "${REQUESTED_SHA}" ]; then
  validate_sha "${REQUESTED_SHA}" "--sha"
  TARGET_SHA="${REQUESTED_SHA}"
  CURRENT_HEAD="$(run_git rev-parse HEAD 2>/dev/null || true)"
  if [ "${CURRENT_HEAD}" != "${TARGET_SHA}" ] || run_git symbolic-ref -q HEAD >/dev/null 2>&1; then
    if run_git cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
      LOCAL_COMMIT_SHA="$(run_git rev-parse --verify "${TARGET_SHA}^{commit}")"
      [ "${LOCAL_COMMIT_SHA}" = "${TARGET_SHA}" ] || fail_stage 1 "Local SHA mismatch (${LOCAL_COMMIT_SHA})."
      run_git checkout --detach "${LOCAL_COMMIT_SHA}" || fail_stage 1 "Checkout failed: ${LOCAL_COMMIT_SHA}."
    else
      run_git fetch --depth 1 origin "${TARGET_SHA}" || fail_stage 1 "Fetch failed: ${TARGET_SHA}."
      FETCHED_SHA="$(run_git rev-parse FETCH_HEAD)"
      [ "${FETCHED_SHA}" = "${TARGET_SHA}" ] || fail_stage 1 "Fetched SHA mismatch (${FETCHED_SHA})."
      run_git checkout --detach "${FETCHED_SHA}" || fail_stage 1 "Checkout failed: ${FETCHED_SHA}."
    fi
  fi
else
  if ! TARGET_SHA="$(read_target_sha "${TARGET_SHA_FILE}")"; then
    fail_stage 1 "Invalid ${TARGET_SHA_FILE}."
  fi
fi

CHECKED_OUT_SHA="$(run_git rev-parse HEAD 2>/dev/null || true)"
[ "${CHECKED_OUT_SHA}" = "${TARGET_SHA}" ] || fail_stage 1 "HEAD (${CHECKED_OUT_SHA}) != target (${TARGET_SHA})."
if run_git symbolic-ref -q HEAD >/dev/null 2>&1; then
  fail_stage 1 "${APP_DIR} must be detached HEAD."
fi
[ -z "$(run_git status --porcelain)" ] || fail_stage 1 "Repo dirty after checkout."

for req_file in "${APP_DIR}/docker-compose.yml" "${APP_DIR}/docker-compose.prod.yml" "${APP_DIR}/backend/Dockerfile" "${APP_DIR}/frontend/Dockerfile" "${APP_DIR}/backend/alembic.ini"; do
  [ -f "${req_file}" ] || fail_stage 1 "Missing ${req_file}."
done
[ -d "${APP_DIR}/backend/alembic/versions" ] || fail_stage 1 "Missing alembic/versions."

echo "Deploying ${CHECKED_OUT_SHA} (prev: ${PREV_SHA}, rollback_code_only=${ROLLBACK_CODE_ONLY})..."

COMPOSE=(
  docker compose
  --env-file "${ENV_FILE}"
  -f "${APP_DIR}/docker-compose.yml"
  -f "${APP_DIR}/docker-compose.prod.yml"
)

show_compose_diagnostics() {
  echo "--- Compose status ---" >&2
  "${COMPOSE[@]}" ps --all >&2 || true
  echo "--- migrate/backend logs (tail 50) ---" >&2
  "${COMPOSE[@]}" logs --no-color --tail=50 migrate backend >&2 || true
}

show_caddy_diagnostics() {
  echo "--- Caddy status ---" >&2
  systemctl status caddy --no-pager >&2 || true
  echo "--- Caddy logs (tail 50) ---" >&2
  journalctl -u caddy -n 50 --no-pager >&2 || true
}

check_dns_advisory() {
  local caddyfile="/etc/caddy/Caddyfile" domain="" imds_token="" public_ip="" resolved_ips=""
  [ -f "${caddyfile}" ] || { echo "WARNING: Missing ${caddyfile}." >&2; return 0; }
  domain="$(awk '/^[A-Za-z0-9.-]+[[:space:]]*\{$/{print $1; exit}' "${caddyfile}")"
  [ -n "${domain}" ] || { echo "WARNING: No domain in ${caddyfile}." >&2; return 0; }
  imds_token="$(curl -fsS --max-time 2 -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null || true)"
  if [ -n "${imds_token}" ]; then
    public_ip="$(curl -fsS --max-time 2 -H "X-aws-ec2-metadata-token: ${imds_token}" http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)"
  fi
  if command -v getent >/dev/null 2>&1; then
    resolved_ips="$(getent ahostsv4 "${domain}" 2>/dev/null | awk '{print $1}' | sort -u || true)"
  fi
  if [ -z "${public_ip}" ] || [ -z "${resolved_ips}" ]; then
    echo "WARNING: DNS check inconclusive (${domain}; ip=${public_ip:-na}, dns=${resolved_ips:-none})." >&2
    return 0
  fi
  if ! printf '%s\n' "${resolved_ips}" | grep -Fxq "${public_ip}"; then
    echo "WARNING: DNS mismatch (${domain} -> [${resolved_ips//$'\n'/, }], host ${public_ip}); starting Caddy anyway." >&2
    return 0
  fi
  echo "DNS matched ${domain} -> ${public_ip}."
}

query_db_alembic_revs() {
  local has_tbl
  has_tbl="$("${COMPOSE[@]}" exec -T db sh -eu -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT to_regclass('\''public.alembic_version'\'') IS NOT NULL;"')" || return 1
  has_tbl="$(printf '%s' "${has_tbl}" | tr -d '[:space:]')"
  if [ "${has_tbl}" = "t" ]; then
    DB_INITIALIZED=1
    CURRENT_REVS="$("${COMPOSE[@]}" exec -T db sh -eu -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version ORDER BY version_num;"')" || return 1
    CURRENT_REVS="$(printf '%s\n' "${CURRENT_REVS}" | awk 'NF{gsub(/^[[:space:]]+|[[:space:]]+$/, ""); print}' | sort -u)"
  elif [ "${has_tbl}" = "f" ]; then
    DB_INITIALIZED=0
    CURRENT_REVS=""
  else
    return 1
  fi
}

query_target_alembic_info() {
  local out
  out="$("${COMPOSE[@]}" run --rm --no-deps --entrypoint python migrate -c 'from alembic.config import Config; from alembic.script import ScriptDirectory; s=ScriptDirectory.from_config(Config("alembic.ini")); print("HEADS="+",".join(sorted(s.get_heads()))); print("REVS="+",".join(sorted(r.revision for r in s.walk_revisions())))')" || return 1
  TARGET_HEADS="$(printf '%s\n' "${out}" | sed -n 's/^HEADS=//p' | tr ',' '\n' | awk 'NF' | sort -u)"
  TARGET_REVS="$(printf '%s\n' "${out}" | sed -n 's/^REVS=//p' | tr ',' '\n' | awk 'NF' | sort -u)"
  [ -n "${TARGET_HEADS}" ] && [ -n "${TARGET_REVS}" ]
}

create_and_verify_premigration_backup() {
  local db_bytes free_bytes req_bytes ts base_name final_file checksum_file toc_out digest read_digest read_name
  mountpoint -q "${DATA_MOUNT}" || fail_stage 1 "${DATA_MOUNT} not mounted."
  install -d -o root -g root -m 0700 "${BACKUP_DIR}"
  db_bytes="$("${COMPOSE[@]}" exec -T db sh -eu -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT pg_database_size(current_database());"')" || fail_stage 1 "DB size query failed."
  db_bytes="$(printf '%s' "${db_bytes}" | tr -d '[:space:]')"
  [[ "${db_bytes}" =~ ^[0-9]+$ ]] || fail_stage 1 "Invalid DB size."
  free_bytes="$(df -PB1 "${BACKUP_DIR}" | awk 'NR==2 {print $4}')" || fail_stage 1 "df failed on ${BACKUP_DIR}."
  free_bytes="$(printf '%s' "${free_bytes}" | tr -d '[:space:]')"
  [[ "${free_bytes}" =~ ^[0-9]+$ ]] || fail_stage 1 "Invalid df output."
  req_bytes=$((db_bytes * 2))
  [ "${req_bytes}" -lt 67108864 ] && req_bytes=67108864
  [ "${free_bytes}" -ge "${req_bytes}" ] || fail_stage 1 "Insufficient disk space (${free_bytes}B < ${req_bytes}B)."

  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  base_name="aerofleet_premig_${ts}_${CHECKED_OUT_SHA:0:12}.dump"
  final_file="${BACKUP_DIR}/${base_name}"
  checksum_file="${final_file}.sha256"
  if [ -e "${final_file}" ] || [ -e "${checksum_file}" ]; then
    base_name="aerofleet_premig_${ts}_$$_${CHECKED_OUT_SHA:0:12}.dump"
    final_file="${BACKUP_DIR}/${base_name}"
    checksum_file="${final_file}.sha256"
    if [ -e "${final_file}" ] || [ -e "${checksum_file}" ]; then
      fail_stage 1 "Backup collision: ${final_file}."
    fi
  fi

  umask 077
  if ! BACKUP_TMP_FILE="$(mktemp "${BACKUP_DIR}/.${base_name}.XXXXXX.tmp")" || [ -z "${BACKUP_TMP_FILE}" ]; then
    fail_stage 1 "Temp backup creation failed."
  fi
  "${COMPOSE[@]}" exec -T db sh -eu -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-acl' > "${BACKUP_TMP_FILE}" || fail_stage 1 "pg_dump failed."
  chmod 0600 "${BACKUP_TMP_FILE}"
  [ -s "${BACKUP_TMP_FILE}" ] || fail_stage 1 "Backup archive is empty."
  toc_out="$("${COMPOSE[@]}" exec -T db pg_restore --list < "${BACKUP_TMP_FILE}")" || fail_stage 1 "pg_restore --list failed."
  { [ -n "${toc_out}" ] && printf '%s\n' "${toc_out}" | grep -q 'Format: CUSTOM'; } || fail_stage 1 "Backup TOC not custom-format."
  if [ "${DB_INITIALIZED}" -eq 1 ] && ! printf '%s\n' "${toc_out}" | grep -Eq 'TABLE public alembic_version '; then
    fail_stage 1 "Backup TOC missing public.alembic_version."
  fi
  if ! BACKUP_CKSUM_TMP_FILE="$(mktemp "${BACKUP_DIR}/.${base_name}.sha256.XXXXXX.tmp")" || [ -z "${BACKUP_CKSUM_TMP_FILE}" ]; then
    fail_stage 1 "Temp checksum creation failed."
  fi
  if ! digest="$(sha256sum "${BACKUP_TMP_FILE}" | awk '{print $1}')" || ! [[ "${digest}" =~ ^[0-9a-f]{64}$ ]]; then
    fail_stage 1 "SHA-256 generation failed."
  fi
  printf '%s  %s\n' "${digest}" "${base_name}" > "${BACKUP_CKSUM_TMP_FILE}" || fail_stage 1 "Temp checksum write failed."
  chmod 0600 "${BACKUP_CKSUM_TMP_FILE}"
  if ! read -r read_digest read_name < "${BACKUP_CKSUM_TMP_FILE}" \
    || [ "${read_digest}" != "${digest}" ] \
    || [ "${read_name}" != "${base_name}" ]; then
    fail_stage 1 "Temp checksum readback mismatch."
  fi
  printf '%s  %s\n' "${read_digest}" "${BACKUP_TMP_FILE}" | sha256sum -c - >/dev/null || fail_stage 1 "SHA-256 verification failed."

  # Defer INT/TERM only across non-overwriting ln + tracking assignment to avoid
  # leaving an untracked published artifact on a mid-step signal.
  IN_PUBLISH=1
  if ! ln "${BACKUP_TMP_FILE}" "${final_file}"; then
    IN_PUBLISH=0
    fail_stage 1 "Publish dump failed: ${final_file}."
  fi
  PUBLISHED_DUMP_FILE="${final_file}"
  check_pending_signal
  if ! ln "${BACKUP_CKSUM_TMP_FILE}" "${checksum_file}"; then
    IN_PUBLISH=0
    fail_stage 1 "Publish checksum failed: ${checksum_file}."
  fi
  PUBLISHED_CKSUM_FILE="${checksum_file}"
  check_pending_signal
  chmod 0600 "${final_file}" "${checksum_file}"
  rm -f "${BACKUP_CKSUM_TMP_FILE}" "${BACKUP_TMP_FILE}"
  BACKUP_CKSUM_TMP_FILE=""
  BACKUP_TMP_FILE=""
  PUBLISHED_CKSUM_FILE=""
  PUBLISHED_DUMP_FILE=""
  BACKUP_FILE="${final_file}"
  IN_PUBLISH=0
  check_pending_signal
  echo "Verified backup: ${BACKUP_FILE} (same EBS volume; copy off-instance for DR)."
}

# Retain the 5 newest valid prior premigration pairs plus the current backup.
prune_old_premig_backups() {
  local keep_file="$1" keep_n=5 f base cksum line digest idx=0
  local -a valid=()
  local -a sorted=()
  [ -d "${BACKUP_DIR}" ] || return 0
  for f in "${BACKUP_DIR}"/aerofleet_premig_*.dump; do
    [ -f "${f}" ] && [ ! -L "${f}" ] && [ -s "${f}" ] || continue
    base="${f##*/}"
    [[ "${base}" =~ ^aerofleet_premig_[0-9]{8}T[0-9]{6}Z_([0-9]+_)?[0-9a-f]{12}\.dump$ ]] || continue
    [ "${f}" != "${keep_file}" ] && [ "${base}" != "${keep_file##*/}" ] || continue
    cksum="${f}.sha256"
    [ -f "${cksum}" ] && [ ! -L "${cksum}" ] && [ -s "${cksum}" ] || continue
    [ "$(wc -l < "${cksum}")" -le 1 ] && [ -z "$(tail -n +2 "${cksum}")" ] || continue
    line=""
    IFS= read -r line < "${cksum}" || [ -n "${line}" ] || continue
    [[ "${line}" =~ ^([0-9a-f]{64})\ \ (.+)$ ]] && [ "${BASH_REMATCH[2]}" = "${base}" ] || continue
    digest="${BASH_REMATCH[1]}"
    printf '%s  %s\n' "${digest}" "${f}" | sha256sum -c - >/dev/null 2>&1 || continue
    valid+=("${base}")
  done
  [ "${#valid[@]}" -gt "${keep_n}" ] || return 0
  mapfile -t sorted < <(printf '%s\n' "${valid[@]}" | LC_ALL=C sort -r)
  for ((idx = keep_n; idx < ${#sorted[@]}; idx++)); do
    f="${BACKUP_DIR}/${sorted[idx]}"
    if ! rm -f "${f}"; then
      echo "WARNING: Failed to prune old backup: ${f}" >&2
      continue
    fi
    if ! rm -f "${f}.sha256"; then
      echo "WARNING: Failed to prune old checksum: ${f}.sha256" >&2
    fi
  done
}

check_compose_version() {
  local raw_ver parsed maj min pat pre
  raw_ver="$(docker compose version --short 2>/dev/null)" || fail_stage 1 "Missing 'docker compose' (need >= 2.24.4)."
  raw_ver="$(printf '%s' "${raw_ver}" | tr -d '[:space:]')"
  parsed="${raw_ver#v}"
  if ! [[ "${parsed}" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)(-([0-9A-Za-z.-]+))?(\+[0-9A-Za-z.-]+)?$ ]]; then
    fail_stage 1 "Malformed Compose version '${raw_ver:-empty}' (need >= 2.24.4)."
  fi
  maj=$((10#${BASH_REMATCH[1]}))
  min=$((10#${BASH_REMATCH[2]}))
  pat=$((10#${BASH_REMATCH[3]}))
  pre="${BASH_REMATCH[5]:-}"
  if [ "${maj}" -lt 2 ] \
    || { [ "${maj}" -eq 2 ] && [ "${min}" -lt 24 ]; } \
    || { [ "${maj}" -eq 2 ] && [ "${min}" -eq 24 ] && [ "${pat}" -lt 4 ]; } \
    || { [ "${maj}" -eq 2 ] && [ "${min}" -eq 24 ] && [ "${pat}" -eq 4 ] && [ -n "${pre}" ]; }; then
    fail_stage 1 "Unsupported Compose version '${raw_ver}' (need >= 2.24.4)."
  fi
}

check_compose_version

set_stage "build"
"${COMPOSE[@]}" build migrate backend frontend || fail_stage 1 "Image build failed; running stack untouched."

if ! "${COMPOSE[@]}" up -d --wait db; then
  show_compose_diagnostics
  fail_stage 1 "PostgreSQL failed to become healthy."
fi

set_stage "migration-check"
DB_INITIALIZED=0
CURRENT_REVS=""
TARGET_HEADS=""
TARGET_REVS=""
MIGRATIONS_PENDING=0

query_db_alembic_revs || fail_stage 1 "Failed reading alembic_version."

if [ "${ROLLBACK_CODE_ONLY}" -eq 1 ]; then
  if [ "${DB_INITIALIZED}" -ne 1 ] || [ -z "${CURRENT_REVS}" ]; then
    fail_stage 1 "Cannot run --rollback-code-only on uninitialized DB."
  fi
  echo "Code-only rollback: skipping migrations (DB rev: $(printf '%s' "${CURRENT_REVS}" | tr '\n' ' '))."
else
  query_target_alembic_info || fail_stage 1 "Failed inspecting target Alembic graph."
  head_count="$(printf '%s\n' "${TARGET_HEADS}" | awk 'NF{c++} END{print c+0}')"
  if [ "${head_count}" -ne 1 ]; then
    fail_stage 1 "Target must have 1 Alembic head (found ${head_count}: $(printf '%s' "${TARGET_HEADS}" | tr '\n' ' '))."
  fi
  if [ "${DB_INITIALIZED}" -eq 1 ] && [ -n "${CURRENT_REVS}" ]; then
    while IFS= read -r db_rev; do
      [ -n "${db_rev}" ] || continue
      if ! printf '%s\n' "${TARGET_REVS}" | grep -Fxq "${db_rev}"; then
        fail_stage 1 "DB rev '${db_rev}' unknown in ${CHECKED_OUT_SHA} (head: ${TARGET_HEADS}). Use --rollback-code-only --confirm-schema-compatible only if compatible, or restore backup."
      fi
    done <<< "${CURRENT_REVS}"
    [ "${CURRENT_REVS}" != "${TARGET_HEADS}" ] && MIGRATIONS_PENDING=1
  else
    MIGRATIONS_PENDING=1
  fi
fi

if [ "${MIGRATIONS_PENDING}" -eq 1 ]; then
  set_stage "backup"
  create_and_verify_premigration_backup

  set_stage "stop-app"
  if ! "${COMPOSE[@]}" stop frontend backend; then
    show_compose_diagnostics
    fail_stage 1 "Failed stopping frontend/backend."
  fi

  set_stage "migration"
  MIGRATIONS_RUN=1
  if ! "${COMPOSE[@]}" run --rm --no-deps migrate; then
    show_compose_diagnostics
    fail_stage 1 "Migration failed; new backend not started."
  fi
else
  echo "No migrations pending."
fi

set_stage "startup"
if ! "${COMPOSE[@]}" up -d --no-build --no-deps --remove-orphans backend frontend; then
  show_compose_diagnostics
  fail_stage 1 "Failed starting backend/frontend."
fi

set_stage "health-checks"
echo "Waiting for /healthz and /api/v1/health/ready..."
HEALTHY=0
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8080/healthz >/dev/null \
    && curl -fsS http://127.0.0.1:8080/api/v1/health/ready >/dev/null; then
    HEALTHY=1
    break
  fi
  sleep 3
done
if [ "${HEALTHY}" -ne 1 ]; then
  show_compose_diagnostics
  fail_stage 1 "Health probes failed within 90s."
fi

set_stage "caddy-activation"
check_dns_advisory
if ! caddy validate --config /etc/caddy/Caddyfile; then
  show_caddy_diagnostics
  fail_stage 1 "Caddyfile validation failed."
fi
if ! systemctl enable caddy; then
  show_caddy_diagnostics
  fail_stage 1 "Failed enabling caddy."
fi
if systemctl is-active --quiet caddy; then
  if ! systemctl reload caddy; then
    show_caddy_diagnostics
    fail_stage 1 "Failed reloading caddy."
  fi
else
  if ! systemctl start caddy; then
    show_caddy_diagnostics
    fail_stage 1 "Failed starting caddy."
  fi
fi
if ! systemctl is-active --quiet caddy; then
  show_caddy_diagnostics
  fail_stage 1 "caddy is not active."
fi

set_stage "target-sha-update"
write_target_sha_atomic "${TARGET_SHA}" || fail_stage 1 "Failed updating ${TARGET_SHA_FILE}."

DEPLOY_FINISHED=1
DEPLOY_STAGE="complete"
write_deploy_status "complete" "0"
if [ "${MIGRATIONS_RUN}" -eq 1 ] && [ -n "${BACKUP_FILE}" ]; then
  prune_old_premig_backups "${BACKUP_FILE}" || echo "WARNING: Backup pruning failed; deployment remains complete." >&2
fi
if [ "${ROLLBACK_CODE_ONLY}" -eq 1 ]; then
  echo "AeroFleet code-only rollback (${CHECKED_OUT_SHA}) is healthy on 127.0.0.1:8080 and Caddy is enabled and active (migrations skipped)."
else
  echo "AeroFleet (${CHECKED_OUT_SHA}) is healthy on 127.0.0.1:8080 and Caddy is enabled and active."
fi
