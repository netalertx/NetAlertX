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
    redirect('index.php');
}

// Load configuration
if (!file_exists(CONFIG_PATH)) {
    die("Configuration file not found in " . CONFIG_PATH);
}
$configLines = file(CONFIG_PATH);

// Handle web protection and password
$nax_WebProtection = strtolower(trim(getConfigLine('/^SETPWD_enable_password.*=/', $configLines)[1] ?? 'false'));

// Auth plugins force web protection when enabled
if (strtolower(trim(getConfigLine('/^LDAP_enabled\s*=/', $configLines)[1] ?? 'false')) === 'true') $nax_WebProtection = 'true';

$nax_Password = getConfigValue('/^SETPWD_password\s*=/', $configLines);
$api_token = getConfigValue('/^API_TOKEN\s*=/', $configLines, "'");

$expectedToken = 'Bearer ' . $api_token;

// Authentication Handling
if ($nax_WebProtection == 'true') {
    if (!empty($api_token) && $authHeader === $expectedToken) {
        $_SESSION['login'] = 1; // User authenticated with bearer token
    } elseif (!empty($authHeader)) {
        echo "[Security] Incorrect Bearer Token";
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
