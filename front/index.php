<?php

require_once $_SERVER['DOCUMENT_ROOT'].'/php/server/db.php';
require_once $_SERVER['DOCUMENT_ROOT'].'/php/templates/language/lang.php';
require_once $_SERVER['DOCUMENT_ROOT'].'/php/templates/security.php';

getCsrfToken();

// if (session_status() === PHP_SESSION_NONE) {
//     session_start();
// }

// session_start();

const DEFAULT_REDIRECT = '/devices.php';

/* =====================================================
   LDAP Configuration
   $configLines and $api_token are already loaded by security.php
===================================================== */

// Config file is the primary source of truth; fall back to SQLite if not yet persisted to file
$ldap_enabled = strtolower(trim(getConfigLine('/^LDAP_enabled\s*=/', $configLines)[1] ?? 'false')) === 'true';
if (!$ldap_enabled) {
    try {
        $db = SQLite3_connect();
        if ($db) {
            $db_ldap = $db->querySingle("SELECT setValue FROM Settings WHERE setKey = 'LDAP_enabled'");
            if (is_string($db_ldap) && strtolower(trim($db_ldap)) === 'true') {
                $ldap_enabled = true;
            }
        }
    } catch (\Throwable $e) {
        // Ignore connection errors if database is uninitialized
    }
}

// Fall back to SQLite for API_TOKEN if not present in app.conf
if (empty($api_token)) {
    try {
        $db = SQLite3_connect();
        if ($db) {
            $db_token = $db->querySingle("SELECT setValue FROM Settings WHERE setKey = 'API_TOKEN'");
            if (!empty($db_token) && is_string($db_token)) {
                $api_token = $db_token;
            }
        }
    } catch (\Throwable $e) {
        // Ignore connection errors if database is uninitialized
    }
}

/**
 * Derive the Python API port from the GRAPHQL_PORT setting in app.conf.
 * Falls back to 20212 (the default) when not set.
 */
$gql_line = getConfigLine('/^GRAPHQL_PORT\s*=/', $configLines);
$graphql_port = 20212;
if ($gql_line !== null && isset($gql_line[1])) {
    $parsed_port = (int) preg_replace('/[^0-9]/', '', $gql_line[1]);
    if ($parsed_port >= 1 && $parsed_port <= 65535) {
        $graphql_port = $parsed_port;
    }
}

$api_login_url = "http://127.0.0.1:{$graphql_port}/api/auth/login";

/* =====================================================
   Helper Functions
===================================================== */

function safe_redirect(string $path): void {
    header("Location: {$path}", true, 302);
    exit;
}

function validate_local_path(?string $encoded): string {
    if (!$encoded) return DEFAULT_REDIRECT;

    $decoded = base64_decode($encoded, true);
    if ($decoded === false) {
        return DEFAULT_REDIRECT;
    }

    // strict local path check (allow safe query strings + fragments)
    // Using ~ as the delimiter instead of #
    if (!preg_match('~^(?!//)(?!.*://)/[a-zA-Z0-9_\-./?=&:%#]*$~', $decoded)) {
        return DEFAULT_REDIRECT;
    }

    return $decoded;
}

function extract_hash_from_path(string $path): array {
    /*
    Split a path into path and hash components.

    For deep links encoded in the 'next' parameter like /devices.php#device-123,
    extract the hash fragment so it can be properly included in the redirect.

    Args:
        path: Full path potentially with hash (e.g., "/devices.php#device-123")

    Returns:
        Array with keys 'path' (without hash) and 'hash' (with # prefix, or empty string)
    */
    $parts = explode('#', $path, 2);
    return [
        'path' => $parts[0],
        'hash' => !empty($parts[1]) ? '#' . $parts[1] : ''
    ];
}

function append_hash(string $url): string {
    // First check if the URL already has a hash from the deep link
    $parts = extract_hash_from_path($url);
    if (!empty($parts['hash'])) {
        return $parts['path'] . $parts['hash'];
    }

    // Fall back to POST url_hash (for browser-captured hashes)
    if (!empty($_POST['url_hash'])) {
        $sanitized = preg_replace('/[^#a-zA-Z0-9_\-]/', '', $_POST['url_hash']);
        if (str_starts_with($sanitized, '#')) {
            return $url . $sanitized;
        }
    }
    return $url;
}

function is_authenticated(): bool {
    return isset($_SESSION['login']) && $_SESSION['login'] === 1;
}

function login_user(): void {
    global $nax_Password, $api_token, $configLines, $nax_PolicyFingerprint;

    $_SESSION['login'] = 1;
    $_SESSION['policy_fingerprint'] = $nax_PolicyFingerprint;
    session_regenerate_id(true);
    $_SESSION['csrf_token'] = bin2hex(random_bytes(32));

    // Set remember-me cookie with HMAC when API_TOKEN is available.
    // On first boot the token may not exist yet - skip the cookie gracefully.
    if (!empty($api_token)) {
        $cookie_value = hash_hmac('sha256', $nax_Password, $api_token);
        setcookie(COOKIE_SAVE_LOGIN_NAME, $cookie_value, [
            'expires'  => time() + 3600 * 24 * 7,
            'path'     => '/',
            'httponly'  => true,
            'secure'   => !empty($_SERVER['HTTPS']),
            'samesite' => 'Strict',
        ]);
    }
}


function logout_user(): void {
    $_SESSION = [];
    session_destroy();
}

/* =====================================================
   Redirect Handling
===================================================== */

$redirectTo = validate_local_path($_GET['next'] ?? null);

/* =====================================================
   Web Protection Disabled
===================================================== */

if ($nax_WebProtection !== 'true') {
    if (!is_authenticated()) {
        login_user();
    }
    safe_redirect(append_hash($redirectTo));
}

/* =====================================================
   Login Attempt
===================================================== */

if (!empty($_POST['loginpassword']) &&
    isset($_POST['csrf_token']) &&
    hash_equals($_SESSION['csrf_token'] ?? '', $_POST['csrf_token'])) {

    // Both LDAP and local-password credentials are validated by relaying to
    // the Python /api/auth/login endpoint - AuthManager already dispatches
    // between LdapProvider/LocalProvider internally based on LDAP_enabled,
    // so this page doesn't need its own duplicate check. This also means
    // both login methods share the endpoint's one per-IP rate limiter
    // (_try_reserve_login_attempt); a prior version of this branch compared
    // the local password's hash directly in PHP with no rate limiting of
    // its own, leaving that specific path open to unlimited guesses even
    // though the LDAP path right next to it was already protected.

    // Resolve API token if empty (may be in SQLite rather than app.conf)
    if (empty($api_token)) {
        try {
            $db = SQLite3_connect();
            if ($db) {
                $db_token = $db->querySingle("SELECT setValue FROM Settings WHERE setKey = 'API_TOKEN'");
                if (!empty($db_token) && is_string($db_token)) {
                    $api_token = $db_token;
                }
            }
        } catch (\Throwable $e) {
            // Ignore connection errors if database is locked or uninitialized
        }
    }

    if (empty($api_token)) {
        error_log('[auth] Login relay error: API_TOKEN is not configured');
    } else {
        $login_payload = json_encode([
            'username' => isset($_POST['loginusername']) ? trim($_POST['loginusername']) : '',
            'password' => $_POST['loginpassword'],
        ]);
        $stream_opts = [
            'http' => [
                'method'        => 'POST',
                // The Bearer header authenticates this server-to-server
                // relay call for the endpoint's own logging/diagnostics -
                // login() is deliberately reachable by any browser (it can't
                // require the credential it exists to issue), so this
                // header is not what gates access to it; that's the
                // endpoint's own Origin check and rate limiter.
                'header'        => "Content-Type: application/json\r\n"
                                 . "Authorization: Bearer " . $api_token . "\r\n"
                                 . "X-Forwarded-For: " . ($_SERVER['REMOTE_ADDR'] ?? '127.0.0.1') . "\r\n",
                'content'       => $login_payload,
                'timeout'       => 15,
                'ignore_errors' => true,
            ]
        ];
        $ctx      = stream_context_create($stream_opts);
        $raw      = @file_get_contents($api_login_url, false, $ctx);
        $api_resp = ($raw !== false) ? @json_decode($raw, true) : null;

        if (is_array($api_resp) && ($api_resp['success'] ?? false) === true) {
            login_user();
            safe_redirect(append_hash($redirectTo));
        } else {
            error_log('[auth] Login failed from API: ' . ($raw !== false ? $raw : 'connection failed to ' . $api_login_url));
        }
    }
    // Fall through to show the login form with an error state.
}

/* =====================================================
   Already Logged In
===================================================== */

if (is_authenticated()) {
    safe_redirect(append_hash($redirectTo));
}

/* =====================================================
   Login UI Variables
===================================================== */

$login_headline = lang('Login_Toggle_Info_headline');
$login_info     = lang('Login_Info');
$login_mode     = 'info';
$login_display_mode = 'display:none;';
$login_icon     = 'fa-info';

if ($nax_Password === '8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92') {
    $login_info = lang('Login_Default_PWD');
    $login_mode = 'danger';
    $login_display_mode = 'display:block;';
    $login_headline = lang('Login_Toggle_Alert_headline');
    $login_icon = 'fa-ban';
}
?>

<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
  <meta http-equiv="Pragma" content="no-cache" />
  <meta http-equiv="Expires" content="0" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <title>NetAlert X | Log in</title>
  <!-- Tell the browser to be responsive to screen width -->
  <meta content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no" name="viewport">
  <!-- Bootstrap 3.3.7 -->
  <link rel="stylesheet" href="lib/bootstrap/bootstrap.min.css">
  <!-- Ionicons -->
  <link rel="stylesheet" href="lib/Ionicons/ionicons.min.css">
  <!-- Theme style -->
  <link rel="stylesheet" href="lib/AdminLTE/dist/css/AdminLTE.min.css">
  <!-- iCheck -->
  <link rel="stylesheet" href="lib/iCheck/square/blue.css">
  <!-- Font Awesome -->
  <link rel="stylesheet" href="lib/font-awesome/all.min.css">

  <!-- Favicon -->
  <link id="favicon" rel="icon" type="image/x-icon" href="img/NetAlertX_logo.png">
  <link rel="stylesheet" href="/css/offline-font.css">
  
  <!-- NetAlertX CSS -->
  <link rel="stylesheet" href="css/app.css">
</head>
<body class="hold-transition login-page col-sm-12 col-sx-12">
<div class="login-box login-custom">
  <div class="login-logo">
    <a href="/index2.php">Net<b>Alert</b><sup>x</sup></a>
  </div>
  <!-- /.login-logo -->
  <div class="login-box-body">
    <p class="login-box-msg"><?= lang('Login_Box');?></p>
      <form action="index.php<?php
      echo !empty($_GET['next'])
          ? '?next=' . htmlspecialchars($_GET['next'], ENT_QUOTES, 'UTF-8')
          : '';
      ?>" method="post">
      <?php if ($ldap_enabled): ?>
      <div class="form-group has-feedback">
        <input type="text" class="form-control"
               placeholder="<?= lang('Login_Username');?>"
               name="loginusername"
               autocomplete="username"
               required>
        <span class="glyphicon glyphicon-user form-control-feedback"></span>
      </div>
      <?php endif; ?>
      <div class="form-group has-feedback">
        <input type="hidden" name="url_hash" id="url_hash">
        <input type="hidden" name="csrf_token" value="<?= htmlspecialchars($_SESSION['csrf_token'], ENT_QUOTES, 'UTF-8') ?>">
        <input type="password" class="form-control" placeholder="<?= lang('Login_Psw-box');?>" name="loginpassword">
        <span class="glyphicon glyphicon-lock form-control-feedback"></span>
      </div>
      <div class="row">
        <div class="col-xs-12">
          <button type="submit" class="btn btn-primary btn-block btn-flat"><?= lang('Login_Submit');?></button>
        </div>
        <!-- /.col -->
      </div>
    </form>

    <div style="padding-top: 10px;">
      <button class="btn btn-xs btn-primary btn-block btn-flat" onclick="Passwordhinfo()"><?= lang('Login_Toggle_Info');?></button>
    </div>

  </div>
  <!-- /.login-box-body -->

  <div id="myDIV" class="box-body" style="margin-top: 50px; <?php echo $login_display_mode;?>">
      <div class="alert alert-<?php echo $login_mode;?> alert-dismissible">
          <button type="button" class="close" onclick="Passwordhinfo()" aria-hidden="true">X</button>
          <h4><i class="icon fa <?php echo $login_icon;?>"></i><?php echo $login_headline;?></h4>
          <p><?php echo $login_info;?></p>
      </div>
  </div>


</div>
<!-- /.login-box -->


<!-- jQuery 3 -->
<script src="lib/jquery/jquery.min.js"></script>

<!-- iCheck -->
<script src="lib/iCheck/icheck.min.js"></script>
<script>
  if (window.location.hash) {
      document.getElementById('url_hash').value = window.location.hash;
  }
  $(function () {
    $('input').iCheck({
      checkboxClass: 'icheckbox_square-blue',
      radioClass: 'iradio_square-blue',
      increaseArea: '20%' /* optional */
    });
  });

function Passwordhinfo() {
  var x = document.getElementById("myDIV");
  if (x.style.display === "none") {
    x.style.display = "block";
  } else {
    x.style.display = "none";
  }
}

</script>
</body>
</html>
