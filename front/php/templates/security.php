<?php

// Start session if not already started
if (session_status() == PHP_SESSION_NONE) {
    session_set_cookie_params(['samesite' => 'Lax', 'httponly' => true]);
    session_start();
}

/**
 * Return this session's CSRF token, generating one on first use.
 */
function getCsrfToken(): string {
    if (empty($_SESSION['csrf_token'])) {
        $_SESSION['csrf_token'] = bin2hex(random_bytes(32));
    }

    return $_SESSION['csrf_token'];
}

/**
 * Halt the request with a 403 JSON response unless $_POST['csrf_token']
 * matches this session's token. Guards every state-changing PHP endpoint
 * that relies on the ambient session cookie rather than a request body
 * credential - without this, a cross-site POST can reuse a logged-in
 * operator's session to trigger the same action (CWE-352).
 */
function requireCsrfToken(): void {
    $submittedToken = $_POST['csrf_token'] ?? '';

    if (!is_string($submittedToken) || !hash_equals(getCsrfToken(), $submittedToken)) {
        http_response_code(403);
        header('Content-Type: application/json');
        echo json_encode(['success' => false, 'error' => 'Invalid CSRF token']);
        exit();
    }
}

// Constants
$configFolderPath = rtrim(getenv('NETALERTX_CONFIG') ?: '/data/config', '/');
$legacyConfigPath = $_SERVER['DOCUMENT_ROOT'] . "/../config/app.conf";

// Use environment variable path, fallback to legacy
if (file_exists($configFolderPath . '/app.conf')) {
    define('CONFIG_PATH', $configFolderPath . '/app.conf');
} else if (file_exists($legacyConfigPath)) {
    define('CONFIG_PATH', $legacyConfigPath);
} else {
    define('CONFIG_PATH', $configFolderPath . '/app.conf'); // default to new location
}

define('COOKIE_SAVE_LOGIN_NAME', "NetAlertX_SaveLogin");

// Must match server/auth/session.py's SESSION_COOKIE_NAME exactly - the two
// runtimes share no import mechanism, so this name is duplicated by
// necessity, not oversight. Defined here (ahead of the logout handler
// below) rather than nearer its other use further down, so both the clear
// on logout and the later bridge-check reference the same constant.
define('NEWUI_SESSION_COOKIE_NAME', 'netalertx_session');

// Utility Functions
function getConfigLine($pattern, $config_lines) {
    $matches = preg_grep($pattern, $config_lines);
    return !empty($matches) ? explode("=", array_values($matches)[0]) : null;
}

function getConfigValue($pattern, $config_lines, $delimiter = "'") {
    $line = preg_grep($pattern, $config_lines);
    if (empty($line)) {
        return '';
    }
    // encode_python_string() (front/php/server/util.php) doubles backslashes
    // before writing to app.conf so they round-trip through the Python-style
    // single-quoted literal unchanged - undo that here, or a password/token
    // containing a literal backslash never compares equal to what was saved.
    return str_replace('\\\\', '\\', explode($delimiter, array_values($line)[0])[1]);
}

function redirect($url) {
    header("Location: $url");
    exit();
}

// Initialization
$protocol = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') ? 'https://' : 'http://';
$url = $protocol . $_SERVER['HTTP_HOST'] . $_SERVER['REQUEST_URI'];

// Parse the URL and extract the path component
// error_log("-------------");
$parsedUrl = parse_url($url, PHP_URL_PATH);

// Normalize the path: treat '/' (root) and '/index.php' as equivalent
$isLogonPage = ($parsedUrl === '/' || $parsedUrl === '/index.php');

$authHeader = apache_request_headers()['Authorization'] ?? '';
$sessionLogin = isset($_SESSION['login']) ? $_SESSION['login'] : 0;


// Handle logout
if (!empty($_REQUEST['action']) && $_REQUEST['action'] == 'logout') {
    // Reachable two ways, neither a POST form, so requireCsrfToken()
    // (which only reads $_POST) doesn't apply here: header.php's own Sign
    // Out link (a plain GET, carrying this PHP session's own csrf_token
    // query param) and newui/'s dual-logout fetch() (same-origin JS with
    // no way to obtain that PHP-specific token, since it's never exposed
    // outside rendered PHP pages - it instead sends the same custom
    // X-NetAlertX-UI header server/auth/session.py's own cookie-auth CSRF
    // check already requires). Either proof is accepted: a plain
    // cross-site <img>/<a>/form - the CWE-352 vector this check exists to
    // block - can supply neither a valid per-session token nor a custom
    // header at all.
    // $_SERVER, not apache_request_headers() - that function reconstructs
    // header names with its own title-case-per-segment convention
    // ("X-Netalertx-Ui", not "X-NetAlertX-UI"), confirmed live under this
    // nginx+php-fpm setup; $_SERVER's HTTP_ prefix is always a reliable,
    // unambiguous uppercase-with-underscores CGI variable regardless of SAPI.
    $uiHeader = $_SERVER['HTTP_X_NETALERTX_UI'] ?? '';
    $submittedLogoutToken = $_REQUEST['csrf_token'] ?? '';
    // is_string() first, matching requireCsrfToken()'s own guard a few
    // lines above - hash_equals() requires both arguments to be strings
    // and throws a TypeError otherwise, so a caller sending csrf_token as
    // an array (csrf_token[]=x via query string) would hit an uncaught
    // fatal error instead of the intended 403.
    $hasValidToken = is_string($submittedLogoutToken) && hash_equals(getCsrfToken(), $submittedLogoutToken);
    if (!$hasValidToken && $uiHeader === '') {
        http_response_code(403);
        exit('Invalid CSRF token');
    }

    session_destroy();
    
    // Determine protocol for secure cookie flag
    $protocol = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') ? 'https://' : 'http://';
    
    setcookie(COOKIE_SAVE_LOGIN_NAME, "", [
        'expires'  => time() - 3600,
        'path'     => '/',
        'httponly'  => true,
        'secure'   => $protocol === 'https://',
        'samesite' => 'Strict',
    ]);

    // A browser that ever signed in through the new UI still holds
    // netalertx_session (up to 24h, server/auth/session.py's
    // SESSION_LIFETIME_SECONDS) - without clearing it too, the bridge below
    // (the $_SESSION['login'] check against /api/auth/session) silently
    // re-establishes a PHP login on the very next page load, so this
    // logout would otherwise not survive a reload. Same attributes as
    // COOKIE_SAVE_LOGIN_NAME above, matching session.py's own
    // _session_cookie_kwargs() exactly - a Path/Secure/SameSite mismatch
    // silently fails to clear a cookie in some browsers.
    setcookie(NEWUI_SESSION_COOKIE_NAME, "", [
        'expires'  => time() - 3600,
        'path'     => '/',
        'httponly'  => true,
        'secure'   => $protocol === 'https://',
        'samesite' => 'Strict',
    ]);
    redirect('index.php');
}

// Load configuration
if (!file_exists(CONFIG_PATH)) {
    die("Configuration file not found in " . CONFIG_PATH);
}
$configLines = file(CONFIG_PATH);

// Handle web protection and password
// app.conf is parsed as Python source on the backend (server/helper.py's
// read_config_file()), where a trailing `# ...` is a real comment stripped
// before the value is seen - getConfigLine() here is a plain string split,
// so a hand-edited line like `LDAP_enabled=True  # comment` would otherwise
// leave "true  # comment" where only the exact string "true" compares
// equal, silently treating that line as disabled.
$nax_SetpwdEnabled = strtolower(trim(preg_replace('/#.*$/', '', getConfigLine('/^SETPWD_enable_password\s*=/', $configLines)[1] ?? 'false')));
$nax_LdapEnabled = strtolower(trim(preg_replace('/#.*$/', '', getConfigLine('/^LDAP_enabled\s*=/', $configLines)[1] ?? 'false')));

$nax_WebProtection = $nax_SetpwdEnabled;
// Auth plugins force web protection when enabled
if ($nax_LdapEnabled === 'true') $nax_WebProtection = 'true';

// Matches server/auth/session.py's _policy_fingerprint() format exactly
// (f"{int(bool(SETPWD_enable_password))}{int(bool(LDAP_enabled))}") - a
// session is bound to both settings separately, not to $nax_WebProtection
// (their collapsed OR): two configurations that both evaluate to
// "protection required" (e.g. password-only, then password+LDAP) are
// still different policies, since enabling LDAP is a real change to
// who/what is trusted even when it doesn't change whether protection is
// nominally on.
$nax_PolicyFingerprint = ($nax_SetpwdEnabled === 'true' ? '1' : '0') . ($nax_LdapEnabled === 'true' ? '1' : '0');

// A session authenticated under a different protection policy than the
// one currently in effect must not continue to be honored - otherwise
// enabling/disabling SETPWD_enable_password or LDAP_enabled after a
// session was already issued would have no effect on that
// already-signed-in visitor for the rest of this PHP session's lifetime
// (see server/auth/session.py's create_session()/validate_session() for
// the equivalent fix on the Flask-session side). Unlike that side, a PHP
// session with no policy_fingerprint at all (one that predates this
// check) is treated as stale here, not grace-passed - this session's
// lifetime isn't bounded the clean way a signed cookie's own exp is, so
// closing the gap immediately is worth a few already-active sessions
// needing to re-authenticate once. Runs unconditionally, before the
// protection-required branch below, not only while protection currently
// happens to be enabled - otherwise disabling protection would freeze a
// stale login in place rather than clearing it, letting it silently
// reappear valid if protection is later re-enabled to a policy whose
// fingerprint happens to match what was stamped before.
if (isset($_SESSION['login']) && $_SESSION['login'] == 1) {
    if (!isset($_SESSION['policy_fingerprint']) || $_SESSION['policy_fingerprint'] !== $nax_PolicyFingerprint) {
        unset($_SESSION['login']);
    }
}

$nax_Password = getConfigValue('/^SETPWD_password\s*=/', $configLines);
$api_token = getConfigValue('/^API_TOKEN\s*=/', $configLines, "'");

$expectedToken = 'Bearer ' . $api_token;

// Format in app.conf is a bare integer - GRAPHQL_PORT=20212 (no quotes).
$gql_line = getConfigLine('/^GRAPHQL_PORT\s*=/', $configLines);
$graphql_port = 20212;
if ($gql_line !== null && isset($gql_line[1])) {
    $parsed_port = (int) preg_replace('/[^0-9]/', '', $gql_line[1]);
    if ($parsed_port >= 1 && $parsed_port <= 65535) {
        $graphql_port = $parsed_port;
    }
}

// Authentication Handling
if ($nax_WebProtection == 'true') {
    if (!empty($api_token) && $authHeader === $expectedToken) {
        $_SESSION['login'] = 1; // User authenticated with bearer token
        $_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint;
    } elseif (!empty($authHeader)) {
        echo "[Security] Incorrect Bearer Token";
    }

    // The new UI's direct-to-backend login (POST /api/auth/login) issues a
    // signed session cookie that only server/auth/session.py can verify -
    // the signing secret is a file that code alone reads, never exposed to
    // PHP - so this delegates the check to the same backend that issued the
    // cookie, the same pattern front/index.php's own LDAP delegation already
    // uses for a different credential. Only attempted when the Bearer check
    // above didn't already establish a session and the cookie is actually
    // present, so a Bearer-authenticated or already-PHP-logged-in request
    // never pays this extra round trip.
    if ((!isset($_SESSION['login']) || $_SESSION['login'] != 1) && !empty($_COOKIE[NEWUI_SESSION_COOKIE_NAME] ?? '')) {
        $session_check_url = "http://127.0.0.1:{$graphql_port}/api/auth/session";
        $stream_opts = [
            'http' => [
                'method'        => 'GET',
                'header'        => 'Cookie: ' . NEWUI_SESSION_COOKIE_NAME . '=' . $_COOKIE[NEWUI_SESSION_COOKIE_NAME] . "\r\n",
                'timeout'       => 5,
                'ignore_errors' => true,
            ],
        ];
        $ctx = stream_context_create($stream_opts);
        $raw = @file_get_contents($session_check_url, false, $ctx);
        $session_resp = ($raw !== false) ? @json_decode($raw, true) : null;

        if (is_array($session_resp) && ($session_resp['authenticated'] ?? false) === true) {
            // Regenerate the PHP session ID before elevating privilege - an
            // attacker who fixed this PHPSESSID in the victim's browser
            // before the bridge ran would otherwise inherit the newly
            // authenticated session (CWE-384). true deletes the old session
            // file too, so the fixed ID can't be replayed afterwards either.
            session_regenerate_id(true);
            $_SESSION['login'] = 1; // User authenticated via the new direct-login session cookie
            $_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint;
        }
    }

    // Safely check if the session login exists before checking its value
    $isLoggedIn = isset($_SESSION['login']) && $_SESSION['login'] == 1;

    // Determine if the user should be redirected
    if ($isLoggedIn || $isLogonPage) {
        // Logged in or stay on this page if we are on the index.php already
    } else {
        // We need to redirect
        $returnUrl = rawurlencode(base64_encode($_SERVER['REQUEST_URI']));
        redirect("/index.php?next=" . $returnUrl);
        exit; // exit is needed to prevent authentication bypass
    }
}

?>
