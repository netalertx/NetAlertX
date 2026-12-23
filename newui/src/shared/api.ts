// Single module-level API base for every /server/* GraphQL request - see
// the PRD's "Data path": "the /server prefix lives in a single module-level
// value that every request builds on, not in string literals at call
// sites." The spike uses the relative same-origin value.
export const API_BASE = '/server';

// The two temporary PHP bridge endpoints (scaffolding, not the design - see
// the PRD's "Bridge code"). Absolute paths: the bundle is served from
// /newui/, but these PHP endpoints live at the front root (php/server/...),
// not under /newui/, so a path relative to the current document would
// resolve wrong.
export const APP_CONFIG_PHP_URL = '/php/server/app_config.php';
export const QUERY_JSON_PHP_URL = '/php/server/query_json.php';
export const LANGUAGE_DIR_URL = '/php/templates/language';
